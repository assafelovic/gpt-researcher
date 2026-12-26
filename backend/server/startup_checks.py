"""Name missing API keys when the server starts.

Reads environment variable names only: no request is sent, no key value is
logged, and a problem here never stops the server. :-)
"""
import logging
import os

from gpt_researcher.config.config import Config

logger = logging.getLogger(__name__)

# Any one of the listed variables is enough. Providers that can sign in another way
# (local models, cloud credentials) are left out, to avoid false warnings. :-)
LLM_KEYS = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "azure_openai": ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_AD_TOKEN"),
    "google_genai": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "groq": ("GROQ_API_KEY",),
    "mistralai": ("MISTRAL_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "dashscope": ("DASHSCOPE_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "aimlapi": ("AIMLAPI_API_KEY",),
    "atlascloud": ("ATLASCLOUD_API_KEY",),
    "avian": ("AVIAN_API_KEY",),
    "forge": ("FORGE_API_KEY",),
    "minimax": ("MINIMAX_API_KEY",),
    "minimax_anthropic": ("MINIMAX_API_KEY",),
    "nebius": ("NEBIUS_API_KEY",),
}
RETRIEVER_KEYS = {
    "tavily": ("TAVILY_API_KEY",),
    "serper": ("SERPER_API_KEY",),
    "serpapi": ("SERPAPI_API_KEY",),
    "searchapi": ("SEARCHAPI_API_KEY",),
    "google": ("GOOGLE_API_KEY",),
    "bing": ("BING_API_KEY",),
    "brave": ("BRAVE_API_KEY",),
    "bocha": ("BOCHA_API_KEY",),
    "exa": ("EXA_API_KEY",),
    "groundroute": ("GROUNDROUTE_API_KEY",),
    "xquik": ("XQUIK_API_KEY",),
    "getxapi": ("GETXAPI_API_KEY",),
}


def missing_api_keys(cfg: Config) -> dict[str, list[str]]:
    """Map each missing variable to the settings that need it."""
    needed = [("RETRIEVER", RETRIEVER_KEYS.get(name)) for name in cfg.retrievers]
    # A key can also be passed to the model through LLM_KWARGS. :-)
    if not any("api_key" in name for name in cfg.llm_kwargs or {}):
        needed = [
            (f"{kind}_LLM", LLM_KEYS.get(getattr(cfg, f"{kind.lower()}_llm_provider")))
            for kind in ("FAST", "SMART", "STRATEGIC")
        ] + needed

    missing: dict[str, list[str]] = {}
    for setting, names in needed:
        if names and not any(os.environ.get(name, "").strip() for name in names):
            settings = missing.setdefault(" or ".join(names), [])
            if setting not in settings:
                settings.append(setting)
    return missing


def warn_about_missing_api_keys() -> None:
    try:
        missing = missing_api_keys(Config())
    except Exception as error:
        # Only the type: the message can quote a setting's value. :-)
        logger.warning("Could not check the API keys at startup (%s)", type(error).__name__)
        return
    if missing:
        logger.warning(
            "Missing API keys: %s. Research that uses these settings will fail until they are set.",
            "; ".join(f"{name} (used by {', '.join(settings)})" for name, settings in missing.items()),
        )
