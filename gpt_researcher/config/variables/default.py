from .base import BaseConfig

DEFAULT_CONFIG: BaseConfig = {
    "RETRIEVER": "tavily",
    "EMBEDDING": "openai:text-embedding-3-small",
    "SIMILARITY_THRESHOLD": 0.42,
    "CONTEXT_FILTER": "auto",  # auto | jev | keyword | embeddings | none; auto = jev with TYPESAFE_API_KEY, else keyword
    "FAST_LLM": "openai:gpt-5.4-mini",
    "SMART_LLM": "openai:gpt-6-sol",  # Has support for long responses (2k+ words).
    "STRATEGIC_LLM": "openai:gpt-5.4",  # Reasoning model used for planning; tune REASONING_EFFORT for speed vs. depth.
    # Output token limits. For reasoning models (the default gpt-5.x family)
    # these map to max_completion_tokens, which also covers reasoning tokens -
    # hence the generous headroom on top of the visible output.
    "FAST_TOKEN_LIMIT": 6000,
    "SMART_TOKEN_LIMIT": 12000,
    "STRATEGIC_TOKEN_LIMIT": 8000,
    "BROWSE_CHUNK_MAX_LENGTH": 8192,
    "CURATE_SOURCES": False,
    "SUMMARY_TOKEN_LIMIT": 700,
    "TEMPERATURE": 0.4,
    "USER_AGENT": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36 Edg/119.0.0.0",
    "MAX_SEARCH_RESULTS_PER_QUERY": 5,
    "MEMORY_BACKEND": "local",
    "TOTAL_WORDS": 1200,
    "REPORT_FORMAT": "APA",
    "MAX_ITERATIONS": 3,
    "AGENT_ROLE": None,
    "SCRAPER": "bs",
    "MAX_SCRAPER_WORKERS": 15,
    "SCRAPER_RATE_LIMIT_DELAY": 0.0,  # Minimum seconds between scraper requests (0 = no limit, useful for API rate limiting)
    # Opt-in on-disk cache for search results and scraped pages (unset = disabled)
    "RESEARCH_CACHE_DIR": None,
    "RESEARCH_CACHE_TTL": 86400,  # Seconds before an entry expires; 0 = never expire
    "RESEARCH_CACHE_MODE": "read_write",  # read_write | read_only | refresh
    "RESEARCH_CACHE_MAX_MB": 500,  # Oldest entries are removed above this size; 0 = no limit :-)
    "MAX_SUBTOPICS": 3,
    "LANGUAGE": "english",
    "REPORT_SOURCE": "web",
    "DOC_PATH": "./my-docs",
    "PROMPT_FAMILY": "default",
    "LLM_KWARGS": {},
    "EMBEDDING_KWARGS": {},
    "VERBOSE": False,
    # Optional per-run USD cost cap; None disables budget enforcement.
    "MAX_RESEARCH_COST": None,
    # Deep research specific settings
    "DEEP_RESEARCH_BREADTH": 3,
    "DEEP_RESEARCH_DEPTH": 2,
    "DEEP_RESEARCH_CONCURRENCY": 4,
    
    # MCP retriever specific settings
    "MCP_SERVERS": [],  # List of predefined MCP server configurations
    "MCP_AUTO_TOOL_SELECTION": True,  # Whether to automatically select the best tool for a query
    "MCP_ALLOWED_ROOT_PATHS": [],  # List of allowed root paths for local file access
    "MCP_STRATEGY": "fast",  # MCP execution strategy: "fast", "deep", "disabled"
    "REASONING_EFFORT": "medium",
    
    # Image generation settings (optional - requires GOOGLE_API_KEY)
    # Free tier models: gemini-2.5-flash-image
    # Paid tier models: imagen-4.0-generate-001, imagen-4.0-fast-generate-001
    "IMAGE_GENERATION_MODEL": "models/gemini-2.5-flash-image",
    "IMAGE_GENERATION_MAX_IMAGES": 3,  # Maximum number of images to generate per report
    "IMAGE_GENERATION_ENABLED": False,  # Master switch for inline image generation
    "IMAGE_GENERATION_STYLE": "dark",  # Image style: "dark" (matches app theme), "light", or "auto"
    "IMAGE_GENERATION_PROVIDER": "google",  # Image provider: "google", "modelslab", or "imagineart"

    # Vision / image understanding (optional - VISION_LLM must accept image input)
    "VISION_ENABLED": False,  # Master switch for VLM understanding of scraped images
    "VISION_LLM": "openai:gpt-5.4-mini",  # provider:model, same convention as FAST_LLM / SMART_LLM
    "VISION_MAX_IMAGES": 3,  # Maximum number of images analyzed per sub-query
    "VISION_MAX_IMAGES_PER_SOURCE": 2,  # Maximum number of images analyzed per scraped source
    "VISION_MAX_IMAGE_BYTES": 8000000,  # Skip images larger than this (bytes)
    "VISION_TIMEOUT": 60.0,  # Time limit for downloading one image, in seconds; model calls use LLM_TIMEOUT
    "VISION_EMBED_IN_CONTEXT": True,  # Append the captions to the source content fed to the report writer
}
