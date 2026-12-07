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
    
    # Graphiti / Neo4j config
    NEO4J_URI = os.environ.get('NEO4J_URI', 'bolt://localhost:7687')
    NEO4J_USER = os.environ.get('NEO4J_USER', 'neo4j')
    NEO4J_PASSWORD = os.environ.get('NEO4J_PASSWORD')
    GRAPHITI_EMBED_BASE_URL = os.environ.get('GRAPHITI_EMBED_BASE_URL', 'http://localhost:1234/v1')
    GRAPHITI_EMBED_MODEL = os.environ.get('GRAPHITI_EMBED_MODEL', 'mlx-community/Qwen3-Embedding-4B-mxfp8')
    GRAPHITI_EMBED_API_KEY = os.environ.get('GRAPHITI_EMBED_API_KEY', 'lm-studio')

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

