"""Discover which deployments exist on the Azure OpenAI resource in .env."""
import os

import httpx
from dotenv import load_dotenv

load_dotenv()
EP = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
H = {"api-key": os.environ["AZURE_OPENAI_API_KEY"]}
VER = os.environ["OPENAI_API_VERSION"]

# 1. Try the (legacy) list-deployments endpoint
r = httpx.get(f"{EP}/openai/deployments", params={"api-version": "2022-12-01"}, headers=H, timeout=20)
if r.status_code == 200 and r.json().get("data"):
    print("Deployments found via list API:")
    for d in r.json()["data"]:
        print(f"  name={d['id']:<30} model={d.get('model')}")
    raise SystemExit
print(f"List API unavailable ({r.status_code}); probing common names...\n")

# 2. Probe common deployment names (404 = doesn't exist; anything else = exists)
CHAT = ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-5", "gpt-5-mini",
        "gpt-5-nano", "gpt-5.1", "gpt-5.2", "gpt-5.4", "gpt-5.4-mini", "o3", "o3-mini", "o4-mini",
        "gpt-4", "gpt-35-turbo", "gpt-4-turbo"]
EMB = ["text-embedding-3-large", "text-embedding-3-small", "text-embedding-ada-002"]

def probe(name, kind):
    url = f"{EP}/openai/deployments/{name}/{kind}"
    body = {"messages": [{"role": "user", "content": "hi"}]} if kind == "chat/completions" else {"input": "hi"}
    s = httpx.post(url, params={"api-version": VER}, headers=H, json=body, timeout=30)
    if s.status_code == 404:
        return
    note = "" if s.status_code == 200 else f"  (HTTP {s.status_code}: {s.text[:120]})"
    print(f"  FOUND {kind.split('/')[0]:<10} {name}{note}")

for n in CHAT: probe(n, "chat/completions")
for n in EMB:  probe(n, "embeddings")
print("\nDone. Anything not listed returned 404 (doesn't exist).")
