"""Smoke test for the company's Azure OpenAI deployment.

1. Direct call with the openai SDK      -> proves endpoint / key / version / deployment work
2. Call through GPT Researcher's stack  -> proves the .env config is wired correctly
3. Embedding call                       -> GPT Researcher needs embeddings too
"""
import asyncio
import os

from dotenv import load_dotenv

load_dotenv()

ENDPOINT = os.environ["AZURE_OPENAI_ENDPOINT"]
API_KEY = os.environ["AZURE_OPENAI_API_KEY"]
API_VERSION = os.environ["OPENAI_API_VERSION"]
# deployment name = the part after "azure_openai:" in SMART_LLM
DEPLOYMENT = os.getenv("SMART_LLM", "azure_openai:gpt-4o").split(":", 1)[1]
EMBED_DEPLOYMENT = os.getenv("EMBEDDING", "azure_openai:text-embedding-3-large").split(":", 1)[1]


def test_raw():
    from openai import AzureOpenAI

    client = AzureOpenAI(azure_endpoint=ENDPOINT, api_key=API_KEY, api_version=API_VERSION)
    resp = client.chat.completions.create(
        model=DEPLOYMENT,
        messages=[{"role": "user", "content": "Reply with exactly: pong"}],
    )
    print(f"[1] raw SDK ({DEPLOYMENT}) ->", resp.choices[0].message.content)


async def test_gptr():
    from gpt_researcher.config.config import Config
    from gpt_researcher.utils.llm import create_chat_completion

    cfg = Config()
    out = await create_chat_completion(
        model=cfg.smart_llm_model,
        messages=[{"role": "user", "content": "Reply with exactly: pong"}],
        llm_provider=cfg.smart_llm_provider,
        max_tokens=cfg.smart_token_limit,
        llm_kwargs=cfg.llm_kwargs,
    )
    print(f"[2] gpt-researcher ({cfg.smart_llm_provider}:{cfg.smart_llm_model}) ->", out)


def test_embeddings():
    from openai import AzureOpenAI

    client = AzureOpenAI(azure_endpoint=ENDPOINT, api_key=API_KEY, api_version=API_VERSION)
    vec = client.embeddings.create(model=EMBED_DEPLOYMENT, input="hello").data[0].embedding
    print(f"[3] embeddings ({EMBED_DEPLOYMENT}) -> vector of length {len(vec)}")


if __name__ == "__main__":
    for name, fn in [("raw", test_raw), ("gptr", lambda: asyncio.run(test_gptr())), ("embed", test_embeddings)]:
        try:
            fn()
        except Exception as e:
            print(f"[{name}] FAILED: {type(e).__name__}: {e}")
