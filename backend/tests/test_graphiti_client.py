"""Unit tests for GraphitiClientFactory."""
import pytest
from unittest.mock import patch, MagicMock


class TestGraphitiClientFactory:
    def test_raises_on_missing_neo4j_password(self):
        """Factory raises RuntimeError if NEO4J_PASSWORD is not set."""
        from backend.app.services.graphiti_client import GraphitiClientFactory
        GraphitiClientFactory._instance = None  # reset singleton

        with patch("backend.app.services.graphiti_client.Config") as mock_cfg:
            mock_cfg.NEO4J_URI = "bolt://localhost:7687"
            mock_cfg.NEO4J_USER = "neo4j"
            mock_cfg.NEO4J_PASSWORD = None
            mock_cfg.GRAPHITI_EMBED_BASE_URL = "http://localhost:1234/v1"
            mock_cfg.GRAPHITI_EMBED_MODEL = "test-model"
            mock_cfg.GRAPHITI_EMBED_API_KEY = "lm-studio"
            mock_cfg.LLM_API_KEY = "sk-test"
            mock_cfg.LLM_BASE_URL = "http://localhost:1234/v1"
            mock_cfg.LLM_MODEL_NAME = "test-llm"

            with pytest.raises(RuntimeError, match="NEO4J_PASSWORD"):
                GraphitiClientFactory.get_client()

    def test_returns_graphiti_instance_on_valid_config(self):
        """Factory returns a Graphiti instance when config is valid."""
        from backend.app.services.graphiti_client import GraphitiClientFactory
        GraphitiClientFactory._instance = None  # reset singleton

        mock_graphiti = MagicMock()

        with patch("backend.app.services.graphiti_client.Config") as mock_cfg, \
             patch("backend.app.services.graphiti_client.Graphiti", return_value=mock_graphiti), \
             patch("backend.app.services.graphiti_client.asyncio.run"):
            mock_cfg.NEO4J_URI = "bolt://localhost:7687"
            mock_cfg.NEO4J_USER = "neo4j"
            mock_cfg.NEO4J_PASSWORD = "password"
            mock_cfg.GRAPHITI_EMBED_BASE_URL = "http://localhost:1234/v1"
            mock_cfg.GRAPHITI_EMBED_MODEL = "test-model"
            mock_cfg.GRAPHITI_EMBED_API_KEY = "lm-studio"
            mock_cfg.LLM_API_KEY = "sk-test"
            mock_cfg.LLM_BASE_URL = "http://localhost:1234/v1"
            mock_cfg.LLM_MODEL_NAME = "test-llm"
            mock_cfg.LLM_SMALL_MODEL_NAME = "test-llm"
            mock_cfg.GRAPHITI_INGEST_WINDOW = 4
            mock_cfg.GRAPHITI_MAX_COROUTINES = 8
            mock_cfg.GRAPHITI_LLM_MAX_TOKENS = 4096
            mock_cfg.GRAPHITI_LLM_TEMPERATURE = 0.7
            mock_cfg.GRAPHITI_LLM_MODEL = "test-llm"
            mock_cfg.GRAPHITI_THINKING_MODEL = ""
            mock_cfg.GRAPHITI_THINKING_EFFORT = ""
            mock_cfg.GRAPHITI_THINKING_PROMPTS = frozenset()
            mock_cfg.GRAPHITI_THINKING_MAX_TOKENS = 16384
            mock_cfg.GRAPHITI_STRUCTURED_OUTPUT = "json_schema"

            client = GraphitiClientFactory.get_client()
            assert client is mock_graphiti


class TestGatewayLLMClientRequests:
    """Request shape per provider type: local/gateway, OpenAI reasoning models, json_object providers."""

    @staticmethod
    def _client(model, **kw):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from graphiti_core.llm_client.config import LLMConfig
        from backend.app.services.graphiti_client import GatewayLLMClient
        c = GatewayLLMClient(LLMConfig(api_key="k", model=model, base_url="http://x/v1", temperature=0.7),
                             max_tokens=4096, **kw)
        reply = SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",
                                                         message=SimpleNamespace(content='{"a": 1}'))],
                                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))
        c.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=reply))))
        return c

    @staticmethod
    def _run(c):
        import asyncio
        from pydantic import BaseModel
        from graphiti_core.prompts.models import Message

        class Out(BaseModel):
            a: int
        asyncio.run(c.generate_response([Message(role="system", content="s"), Message(role="user", content="u")],
                                        Out, max_tokens=16384, prompt_name="t"))
        return c.client.chat.completions.create.call_args.kwargs

    def test_local_model_gets_capped_max_tokens_temperature_and_schema(self):
        kw = self._run(self._client("spark-general"))
        assert kw["max_tokens"] == 4096 and kw["temperature"] == 0.7
        assert kw["response_format"]["type"] == "json_schema"

    def test_openai_reasoning_model_gets_max_completion_tokens_without_temperature(self):
        kw = self._run(self._client("gpt-5-mini"))
        assert kw["max_completion_tokens"] == 4096
        assert "max_tokens" not in kw and "temperature" not in kw

    def test_temperature_can_be_left_out(self):
        kw = self._run(self._client("claude-sonnet", send_temperature=False))
        assert "temperature" not in kw

    def test_json_object_mode_puts_schema_in_prompt(self):
        kw = self._run(self._client("deepseek-chat", structured_output_mode="json_object"))
        assert kw["response_format"] == {"type": "json_object"}
        assert '"a"' in kw["messages"][-1]["content"]

    def test_thinking_prompts_go_to_the_thinking_model_with_its_level_and_cap(self):
        c = self._client("spark-general", thinking_model="qwen4-35b-a3b", thinking_effort="low",
                         thinking_prompts=frozenset({"t"}), thinking_max_tokens=16384)
        kw = self._run(c)  # _run uses prompt_name="t"
        assert kw["model"] == "qwen4-35b-a3b" and kw["reasoning_effort"] == "low" and kw["max_tokens"] == 16384

    def test_other_prompts_stay_on_the_main_model_without_reasoning(self):
        c = self._client("spark-general", thinking_model="qwen4-35b-a3b", thinking_effort="low",
                         thinking_prompts=frozenset({"other"}))
        kw = self._run(c)
        assert kw["model"] == "spark-general" and "reasoning_effort" not in kw and kw["max_tokens"] == 4096


class TestRequestOptions:
    def test_provider_sampling_sends_no_temperature(self, monkeypatch):
        from backend.app.utils import llm_client
        monkeypatch.setattr(llm_client.Config, "LLM_SAMPLING", "provider")
        monkeypatch.setattr(llm_client.Config, "LLM_REASONING_EFFORT", "")
        monkeypatch.setattr(llm_client.Config, "LLM_THINKING", False)
        assert llm_client.request_options(0.3, 4096) == {"max_tokens": 4096}

    def test_app_sampling_and_thinking_room(self, monkeypatch):
        from backend.app.utils import llm_client
        monkeypatch.setattr(llm_client.Config, "LLM_SAMPLING", "app")
        monkeypatch.setattr(llm_client.Config, "LLM_REASONING_EFFORT", "high")
        monkeypatch.setattr(llm_client.Config, "LLM_THINKING", True)
        monkeypatch.setattr(llm_client.Config, "LLM_REASONING_MAX_TOKENS", 16384)
        assert llm_client.request_options(0.3, 4096) == {"temperature": 0.3, "reasoning_effort": "high", "max_tokens": 16384}
        assert llm_client.request_options(0.3, None)["max_tokens"] == 16384


def test_activity_mode_turns_thinking_off_and_raises_the_cap(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from graphiti_core.llm_client.config import LLMConfig
    from graphiti_core.prompts.models import Message
    from backend.app.services import graphiti_client as gc

    sent = []

    class _Completions:
        async def create(self, **request):
            sent.append(request)
            return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{}'))],
                                   usage=None)

    client = gc.GatewayLLMClient(LLMConfig(api_key='x', model='m', base_url='http://x'), max_tokens=4096,
                                 thinking_model='t', thinking_effort='high',
                                 thinking_prompts=frozenset({'extract_edges.edge'}), thinking_max_tokens=16384)
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))

    async def call(activity):
        if activity:
            gc.activity_mode()
        gc._prompt_name.set('extract_edges.edge')
        await client._generate_response([Message(role='user', content='hi')])

    asyncio.run(call(False))  # the build: thinking model, its cap
    asyncio.run(call(True))   # a simulation activity episode
    assert (sent[0]['model'], sent[0].get('reasoning_effort'), sent[0]['max_tokens']) == ('t', 'high', 16384)
    assert (sent[1]['model'], sent[1].get('reasoning_effort'), sent[1]['max_tokens']) == ('m', None, 16384)
    asyncio.run(call(False))  # the mode does not leak out of its coroutine
    assert sent[2]['model'] == 't'
