"""
Configuration management.
Load configuration uniformly from the .env file at the project root.
"""

import os
from dotenv import load_dotenv

# Load env file from project root — prefer .env.local (local overrides), fall back to .env
_root = os.path.join(os.path.dirname(__file__), '../..')
_env_local = os.path.join(_root, '.env.local')
_env = os.path.join(_root, '.env')

if os.path.exists(_env_local):
    load_dotenv(_env_local, override=True)
elif os.path.exists(_env):
    load_dotenv(_env, override=True)
else:
    load_dotenv(override=True)


def _thinks(model: str, effort: str) -> bool:
    """Does a request think: an explicit level other than off/none, or a *reasoning*/*thinking* model name."""
    if effort:
        return effort.lower() not in ('off', 'none')
    return any(word in model.lower() for word in ('reasoning', 'thinking'))


class Config:
    """Flask configuration class."""
    
    # Flask config
    SECRET_KEY = os.environ.get('SECRET_KEY')
    DEBUG = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    API_KEY = os.environ.get('API_KEY')
    
    # JSON config - disable ASCII escaping so non-ASCII characters display directly
    JSON_AS_ASCII = False
    
    # LLM config (uniformly uses OpenAI format)
    LLM_API_KEY = os.environ.get('LLM_API_KEY')
    LLM_BASE_URL = os.environ.get('LLM_BASE_URL', 'https://api.openai.com/v1')
    LLM_MODEL_NAME = os.environ.get('LLM_MODEL_NAME', 'gpt-4o-mini')
    # Set to 'false' for local models (e.g. LM Studio) that don't support response_format
    # Graphiti's small model and reranker (defaults to the main model)
    LLM_SMALL_MODEL_NAME = os.environ.get('LLM_SMALL_MODEL_NAME') or os.environ.get('LLM_MODEL_NAME', 'gpt-4o-mini')
    LLM_JSON_MODE = os.environ.get('LLM_JSON_MODE', 'true').lower() == 'true'
    # provider: send no temperature, the provider's defaults apply (on the Spark, Alzeo applies the model
    # card's sampling for the request's thinking mode, only when a request sets none); app: the call sites' values
    LLM_SAMPLING = os.environ.get('LLM_SAMPLING', 'provider').strip().lower()
    # reasoning_effort sent with every request when set (e.g. low/high/xhigh; empty = the model's default).
    # On the Spark the spark-* aliases have a fixed level (spark-general: off, spark-reasoning: high); a chosen
    # level needs the served model name (e.g. qwen4-35b-a3b).
    LLM_REASONING_EFFORT = os.environ.get('LLM_REASONING_EFFORT', '').strip()
    LLM_THINKING = _thinks(LLM_MODEL_NAME, LLM_REASONING_EFFORT)
    # Output room of a thinking request: its reasoning counts against max_tokens
    LLM_REASONING_MAX_TOKENS = int(os.environ.get('LLM_REASONING_MAX_TOKENS', '16384'))
    
    # Graphiti / Neo4j config
    NEO4J_URI = os.environ.get('NEO4J_URI', 'bolt://localhost:7687')
    NEO4J_USER = os.environ.get('NEO4J_USER', 'neo4j')
    NEO4J_PASSWORD = os.environ.get('NEO4J_PASSWORD')
    GRAPHITI_EMBED_BASE_URL = os.environ.get('GRAPHITI_EMBED_BASE_URL', 'http://localhost:1234/v1')
    GRAPHITI_EMBED_MODEL = os.environ.get('GRAPHITI_EMBED_MODEL', 'mlx-community/Qwen3-Embedding-4B-mxfp8')
    GRAPHITI_EMBED_API_KEY = os.environ.get('GRAPHITI_EMBED_API_KEY', 'lm-studio')
    # Graph build speed: chunks of one graph extracted/resolved at the same time (1 = one by one), and
    # model calls at the same time per Graphiti step.
    GRAPHITI_INGEST_WINDOW = int(os.environ.get('GRAPHITI_INGEST_WINDOW', '10'))
    GRAPHITI_MAX_COROUTINES = int(os.environ.get('GRAPHITI_MAX_COROUTINES', '10'))
    # Graphiti's model (default: the app's) and thinking per prompt: the prompts in GRAPHITI_THINKING_PROMPTS
    # (default: entity and relation extraction, where reasoning finds more) go to GRAPHITI_THINKING_MODEL with
    # GRAPHITI_THINKING_EFFORT; all others (dedupe, attributes: short answers) to GRAPHITI_LLM_MODEL.
    # Empty GRAPHITI_THINKING_MODEL = no thinking. On the Spark: spark-reasoning (thinks at high, follows lane
    # switches) or the served name with a level (e.g. qwen4-35b-a3b + low: aliases ignore a client's level).
    GRAPHITI_LLM_MODEL = os.environ.get('GRAPHITI_LLM_MODEL', '').strip() or LLM_MODEL_NAME
    GRAPHITI_THINKING_MODEL = os.environ.get('GRAPHITI_THINKING_MODEL', '').strip()
    GRAPHITI_THINKING_EFFORT = os.environ.get('GRAPHITI_THINKING_EFFORT', '').strip()
    GRAPHITI_THINKING_PROMPTS = frozenset(
        p.strip() for p in os.environ.get(
            'GRAPHITI_THINKING_PROMPTS', 'extract_nodes.extract_text,extract_edges.edge').split(',') if p.strip())
    # Output cap per call: an answer that repeats itself stops here and is retried at once. A thinking call's
    # reasoning counts against its cap, hence a separate, larger one.
    GRAPHITI_LLM_MAX_TOKENS = int(os.environ.get('GRAPHITI_LLM_MAX_TOKENS', '4096'))
    GRAPHITI_THINKING_MAX_TOKENS = int(os.environ.get('GRAPHITI_THINKING_MAX_TOKENS', '16384'))
    # Empty = not sent: the provider's defaults apply (on the Spark Alzeo's per-mode recipe of the model
    # card; OpenAI reasoning models accept only their default).
    _graphiti_temperature = os.environ.get('GRAPHITI_LLM_TEMPERATURE', '').strip()
    GRAPHITI_LLM_TEMPERATURE = float(_graphiti_temperature) if _graphiti_temperature else None
    # json_schema (constrained output: OpenAI, LiteLLM, vLLM/SGLang, llama.cpp) or json_object
    # (providers without json_schema support, e.g. DeepSeek: the schema then goes into the prompt)
    GRAPHITI_STRUCTURED_OUTPUT = os.environ.get('GRAPHITI_STRUCTURED_OUTPUT', 'json_schema')

    # Memory backend selection
    MEMORY_BACKEND = os.environ.get('MEMORY_BACKEND', 'graphiti')  # 'graphiti' or 'zep'
    ZEP_API_KEY = os.environ.get('ZEP_API_KEY')

    # File upload config
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB
    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), '../uploads')
    ALLOWED_EXTENSIONS = {'pdf', 'md', 'txt', 'markdown'}
    
    # Text processing config
    DEFAULT_CHUNK_SIZE = 4000  # Default chunk size
    DEFAULT_CHUNK_OVERLAP = 200  # Default overlap size
    
    # OASIS simulation config
    OASIS_DEFAULT_MAX_ROUNDS = int(os.environ.get('OASIS_DEFAULT_MAX_ROUNDS', '10'))
    # command-wait mode (agents kept for interviews) closes after this long without a command (0: never);
    # read by scripts/run_parallel_simulation.py from the inherited environment
    SIMULATION_IDLE_TIMEOUT_HOURS = float(os.environ.get('SIMULATION_IDLE_TIMEOUT_HOURS', '2'))
    OASIS_SIMULATION_DATA_DIR = os.path.join(os.path.dirname(__file__), '../uploads/simulations')
    
    # OASIS platform available actions config
    OASIS_TWITTER_ACTIONS = [
        'CREATE_POST', 'LIKE_POST', 'REPOST', 'FOLLOW', 'DO_NOTHING', 'QUOTE_POST'
    ]
    OASIS_REDDIT_ACTIONS = [
        'LIKE_POST', 'DISLIKE_POST', 'CREATE_POST', 'CREATE_COMMENT',
        'LIKE_COMMENT', 'DISLIKE_COMMENT', 'SEARCH_POSTS', 'SEARCH_USER',
        'TREND', 'REFRESH', 'DO_NOTHING', 'FOLLOW', 'MUTE'
    ]
    
    # Report Agent config
    REPORT_AGENT_MAX_TOOL_CALLS = int(os.environ.get('REPORT_AGENT_MAX_TOOL_CALLS', '5'))
    REPORT_AGENT_MAX_REFLECTION_ROUNDS = int(os.environ.get('REPORT_AGENT_MAX_REFLECTION_ROUNDS', '2'))
    REPORT_AGENT_TEMPERATURE = float(os.environ.get('REPORT_AGENT_TEMPERATURE', '0.5'))
    
    @classmethod
    def validate(cls):
        """Validate required configuration, basically check if critical API keys are set or not."""
        errors = []
        if not cls.LLM_API_KEY:
            errors.append("LLM_API_KEY is not configured")
        if cls.MEMORY_BACKEND not in ('graphiti', 'zep'):
            errors.append(f"MEMORY_BACKEND must be 'graphiti' or 'zep', got: {cls.MEMORY_BACKEND!r}")
            return errors
        if cls.MEMORY_BACKEND == 'zep':
            if not cls.ZEP_API_KEY:
                errors.append("ZEP_API_KEY is not configured (required when MEMORY_BACKEND=zep)")
        else:
            if not cls.NEO4J_PASSWORD:
                errors.append("NEO4J_PASSWORD is not configured")
        return errors

