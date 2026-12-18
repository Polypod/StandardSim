"""
Graphiti client factory.
Thread-safe singleton — creates the Graphiti client once and caches it.

All async Graphiti calls must go through `run_async()` so they execute on the
single shared event loop that the Graphiti client (and its Neo4j driver) was
created on.  Mixing `asyncio.run()` across threads creates different event
loops, which causes "Future attached to a different loop" errors.

Model calls go through `GatewayLLMClient`: Graphiti's chat-completions client, so any
OpenAI-compatible provider works (local engines, LiteLLM gateways incl. their cloud models,
OpenAI, OpenRouter, DeepSeek with GRAPHITI_STRUCTURED_OUTPUT=json_object; Graphiti's default
OpenAIClient would require the Responses API). OpenAI reasoning models get
max_completion_tokens and no temperature. Three additions:
  * an output cap (`GRAPHITI_LLM_MAX_TOKENS`): Graphiti asks for up to 16k tokens,
    and a model stuck repeating inside a JSON answer runs to that limit (measured:
    8k-token answers took 73-135 s and were discarded as truncated JSON);
  * a truncated answer is retried at once (up to 2 times) instead of through
    Graphiti's rate-limit backoff (5-120 s waits);
  * per-prompt statistics (calls, seconds, tokens, truncations) in the log.
"""

import asyncio
import json
import os
import re
import threading
import time
import typing
from collections import defaultdict
from contextvars import ContextVar

# Graphiti sends anonymous usage telemetry (PostHog) unless this is off.
os.environ.setdefault('GRAPHITI_TELEMETRY_ENABLED', 'false')

import openai  # noqa: E402
from graphiti_core import Graphiti  # noqa: E402
from graphiti_core.cross_encoder.openai_reranker_client import OpenAIRerankerClient  # noqa: E402
from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig  # noqa: E402
from graphiti_core.ingestion.config import ConcurrentIngestionConfig  # noqa: E402
from graphiti_core.llm_client.config import LLMConfig, ModelSize  # noqa: E402
from graphiti_core.llm_client.errors import EmptyResponseError, RateLimitError  # noqa: E402
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient  # noqa: E402

from ..config import Config  # noqa: E402
from ._backends.graphiti.prompts import build_prompt_library  # noqa: E402
from ..utils.logger import get_logger  # noqa: E402

logger = get_logger('mirofish.graphiti_client')

# ---------------------------------------------------------------------------
# Shared persistent event loop
# ---------------------------------------------------------------------------
_event_loop: asyncio.AbstractEventLoop | None = None
_loop_thread: threading.Thread | None = None
_loop_lock = threading.Lock()


def _get_event_loop() -> asyncio.AbstractEventLoop:
    """Return the shared background event loop, starting it on first call."""
    global _event_loop, _loop_thread
    if _event_loop is not None and _event_loop.is_running():
        return _event_loop
    with _loop_lock:
        if _event_loop is not None and _event_loop.is_running():
            return _event_loop
        _event_loop = asyncio.new_event_loop()
        _loop_thread = threading.Thread(target=_event_loop.run_forever, daemon=True)
        _loop_thread.start()
        logger.debug("Graphiti background event loop started")
        return _event_loop


def run_async(coro):
    """
    Run *coro* on the shared Graphiti event loop and block until it completes.
    Safe to call from any thread (including the Flask request thread).
    """
    loop = _get_event_loop()
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    return future.result()


# ---------------------------------------------------------------------------
# LLM client
# ---------------------------------------------------------------------------
_prompt_name: ContextVar[str] = ContextVar('graphiti_prompt_name', default='unnamed')
# Simulation activity episodes (short action logs, many of them): no thinking, and the larger output cap for every
# prompt (entity summary batches of a busy episode outgrew the 4k cap). The graph build keeps its settings.
_activity_mode: ContextVar[bool] = ContextVar('graphiti_activity_mode', default=False)


def activity_mode():
    """Set inside the coroutine that adds a simulation activity episode (Graphiti's tasks inherit it)."""
    _activity_mode.set(True)


class TruncatedResponseError(Exception):
    """The model hit the output cap: the JSON answer is incomplete."""


class PromptStats:
    """Calls, seconds, tokens and truncations per Graphiti prompt; logged every `every` calls."""

    def __init__(self, every: int = 200):
        self.every = every
        self.calls = 0
        self.rows: dict[str, list[float]] = defaultdict(lambda: [0, 0.0, 0, 0, 0])

    def add(self, prompt: str, seconds: float, prompt_tokens: int, completion_tokens: int, truncated: bool):
        row = self.rows[prompt]
        row[0] += 1
        row[1] += seconds
        row[2] += prompt_tokens
        row[3] += completion_tokens
        row[4] += int(truncated)
        self.calls += 1
        if self.calls % self.every == 0:
            logger.info("Graphiti LLM calls by prompt:\n" + self.table())

    def table(self) -> str:
        lines = [f"{'prompt':42} {'calls':>6} {'avg s':>6} {'sum s':>8} {'in tok':>7} {'out tok':>7} {'trunc':>5}"]
        for name, (n, s, pt, ct, tr) in sorted(self.rows.items(), key=lambda kv: -kv[1][1]):
            lines.append(f"{name:42} {n:6d} {s / n:6.1f} {s:8.0f} {pt / n:7.0f} {ct / n:7.0f} {tr:5d}")
        return "\n".join(lines)


class GatewayLLMClient(OpenAIGenericClient):
    """Graphiti's chat-completions client with an output cap, quick truncation retries and statistics."""

    TRUNCATION_RETRIES = 2

    def __init__(self, config: LLMConfig, max_tokens: int, structured_output_mode: str = 'json_schema',
                 send_temperature: bool = True, thinking_model: str = '', thinking_effort: str = '',
                 thinking_prompts: frozenset = frozenset(), thinking_max_tokens: int = 16384):
        super().__init__(config=config, max_tokens=max_tokens, structured_output_mode=structured_output_mode)
        self.send_temperature = send_temperature
        self.thinking_model = thinking_model
        self.thinking_effort = thinking_effort
        self.thinking_prompts = thinking_prompts
        self.thinking_max_tokens = thinking_max_tokens
        self.stats = PromptStats()

    @staticmethod
    def _is_reasoning_model(model: str) -> bool:
        """OpenAI reasoning models (o1/o3/o4, gpt-5+) take max_completion_tokens and no temperature."""
        name = model.rsplit('/', 1)[-1]
        if name.startswith(('o1', 'o3', 'o4')):
            return True
        version = re.match(r'gpt-(\d+)', name)
        return version is not None and int(version.group(1)) >= 5

    async def generate_response(self, messages, response_model=None, max_tokens=None,
                                model_size: ModelSize = ModelSize.medium, group_id=None,
                                prompt_name=None, **kwargs):
        token = _prompt_name.set(prompt_name or (response_model.__name__ if response_model else 'unnamed'))
        try:
            return await super().generate_response(messages, response_model, max_tokens, model_size,
                                                   group_id, prompt_name, **kwargs)
        finally:
            _prompt_name.reset(token)

    async def _generate_response(self, messages, response_model=None, max_tokens=None,
                                 model_size: ModelSize = ModelSize.medium, *, model=None) -> dict[str, typing.Any]:
        prompt = _prompt_name.get()
        activity = _activity_mode.get()
        thinking = bool(self.thinking_model) and prompt in self.thinking_prompts and not activity
        # Graphiti passes its own limits (up to 16k): the cap applies to all of them.
        cap = self.thinking_max_tokens if thinking or activity else self.max_tokens
        max_tokens = min(max_tokens or cap, cap)
        openai_messages = []
        for m in messages:
            m.content = self._clean_input(m.content)
            if m.role in ('user', 'system'):
                openai_messages.append({'role': m.role, 'content': m.content})
        stats_name = f"{prompt} (thinking)" if thinking else f"{prompt} (activity)" if activity else prompt
        for attempt in range(self.TRUNCATION_RETRIES + 1):
            start = time.monotonic()
            name = self.thinking_model if thinking else (model or self.model)
            request: dict[str, typing.Any] = {
                'model': name,
                'messages': openai_messages,
                'response_format': self._build_response_format(response_model),
            }
            if thinking and self.thinking_effort:
                request['reasoning_effort'] = self.thinking_effort
            if self._is_reasoning_model(name):
                request['max_completion_tokens'] = max_tokens
            else:
                request['max_tokens'] = max_tokens
                if self.send_temperature:
                    request['temperature'] = self.temperature
            try:
                response = await self.client.chat.completions.create(**request)
            except openai.RateLimitError as e:
                raise RateLimitError from e
            choice = response.choices[0]
            usage = response.usage
            truncated = choice.finish_reason == 'length'
            self.stats.add(stats_name, time.monotonic() - start,
                           getattr(usage, 'prompt_tokens', 0) or 0,
                           getattr(usage, 'completion_tokens', 0) or 0, truncated)
            if truncated:
                logger.warning(f"Graphiti prompt {prompt}: answer cut at {max_tokens} tokens "
                               f"(attempt {attempt + 1}/{self.TRUNCATION_RETRIES + 1})")
                continue
            result = choice.message.content or ''
            if not result:
                raise EmptyResponseError('LLM returned an empty response')
            return json.loads(self._strip_code_fences(result))
        raise TruncatedResponseError(f"Graphiti prompt {prompt}: every answer was cut at {max_tokens} tokens")


# ---------------------------------------------------------------------------
# Client factory
# ---------------------------------------------------------------------------
_client_lock = threading.Lock()


class GraphitiClientFactory:
    """Thread-safe singleton factory for the Graphiti client."""

    _instance: Graphiti | None = None

    @classmethod
    def get_client(cls) -> Graphiti:
        """Return the shared Graphiti client, initializing it on first call."""
        if cls._instance is not None:
            return cls._instance

        with _client_lock:
            if cls._instance is not None:
                return cls._instance

            cls._instance = cls._create_client()
            return cls._instance

    @classmethod
    def _create_client(cls) -> Graphiti:
        """Instantiate and initialize the Graphiti client on the shared loop."""
        if not Config.NEO4J_PASSWORD:
            raise RuntimeError("Graphiti client cannot initialize — NEO4J_PASSWORD is not set")

        llm_client = GatewayLLMClient(
            config=LLMConfig(
                api_key=Config.LLM_API_KEY,
                model=Config.GRAPHITI_LLM_MODEL,
                # Graphiti's small model defaults to an OpenAI model name: never valid on a gateway.
                small_model=Config.LLM_SMALL_MODEL_NAME,
                base_url=Config.LLM_BASE_URL,
                **({'temperature': Config.GRAPHITI_LLM_TEMPERATURE}
                   if Config.GRAPHITI_LLM_TEMPERATURE is not None else {}),
            ),
            max_tokens=Config.GRAPHITI_LLM_MAX_TOKENS,
            structured_output_mode=Config.GRAPHITI_STRUCTURED_OUTPUT,
            send_temperature=Config.GRAPHITI_LLM_TEMPERATURE is not None,
            thinking_model=Config.GRAPHITI_THINKING_MODEL,
            thinking_effort=Config.GRAPHITI_THINKING_EFFORT,
            thinking_prompts=Config.GRAPHITI_THINKING_PROMPTS,
            thinking_max_tokens=Config.GRAPHITI_THINKING_MAX_TOKENS,
        )

        embedder = OpenAIEmbedder(
            config=OpenAIEmbedderConfig(
                api_key=Config.GRAPHITI_EMBED_API_KEY,
                embedding_model=Config.GRAPHITI_EMBED_MODEL,
                base_url=Config.GRAPHITI_EMBED_BASE_URL,
            )
        )

        # Graphiti can call create_batch([]) when a chunk produces no entities; some
        # servers answer an empty input with no data, which the OpenAI SDK raises as an error.
        _original_create_batch = embedder.create_batch

        async def _safe_create_batch(input_data_list):
            if not input_data_list:
                return []
            return await _original_create_batch(input_data_list)

        embedder.create_batch = _safe_create_batch

        cross_encoder = OpenAIRerankerClient(
            config=LLMConfig(
                api_key=Config.LLM_API_KEY,
                model=Config.LLM_SMALL_MODEL_NAME,  # its default is an OpenAI model name too
                base_url=Config.LLM_BASE_URL,
            )
        )

        # Build the Graphiti instance *inside* the shared loop so the Neo4j
        # async driver is bound to it from the start.
        loop = _get_event_loop()
        future = asyncio.run_coroutine_threadsafe(
            cls._init_graphiti(llm_client, embedder, cross_encoder), loop
        )
        return future.result()

    @staticmethod
    async def _init_graphiti(llm_client, embedder, cross_encoder) -> Graphiti:
        # Concurrent ingestion: up to GRAPHITI_INGEST_WINDOW chunks of one graph are extracted and
        # resolved at the same time; Graphiti commits them in call order and repairs what a chunk
        # resolved against a graph state that an earlier chunk changed (no duplicate entities).
        concurrent = (
            ConcurrentIngestionConfig(window=Config.GRAPHITI_INGEST_WINDOW)
            if Config.GRAPHITI_INGEST_WINDOW > 1 else None
        )
        graphiti = Graphiti(
            uri=Config.NEO4J_URI,
            user=Config.NEO4J_USER,
            password=Config.NEO4J_PASSWORD,
            llm_client=llm_client,
            embedder=embedder,
            cross_encoder=cross_encoder,
            max_coroutines=Config.GRAPHITI_MAX_COROUTINES,
            concurrent_ingestion=concurrent,
            # Entity extraction for documents (keeps domain concepts; see prompts.py)
            prompt_library=build_prompt_library(),
        )
        try:
            await graphiti.build_indices_and_constraints()
            logger.info(
                f"Graphiti client initialized, Neo4j indexes verified "
                f"(ingest window {Config.GRAPHITI_INGEST_WINDOW}, max coroutines {Config.GRAPHITI_MAX_COROUTINES}, "
                f"output cap {Config.GRAPHITI_LLM_MAX_TOKENS} tokens, model {Config.GRAPHITI_LLM_MODEL}, thinking "
                + (f"{Config.GRAPHITI_THINKING_MODEL} {Config.GRAPHITI_THINKING_EFFORT or '(model level)'} for "
                   f"{', '.join(sorted(Config.GRAPHITI_THINKING_PROMPTS))})" if Config.GRAPHITI_THINKING_MODEL else "off)")
            )
        except Exception as e:
            logger.warning(f"Could not build Neo4j indexes (may already exist): {e}")
        return graphiti
