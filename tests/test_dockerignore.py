"""Private files from local runs must stay out of the Docker images.

The Dockerfiles copy their whole build context, so .dockerignore decides what gets in.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GLOBS = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}


def _is_ignored(context, path):
    """Match like Docker: patterns start at the context root, a match on a parent
    directory covers its content, and the last matching pattern wins."""
    dockerignore = ROOT / context / ".dockerignore"
    lines = dockerignore.read_text(encoding="utf-8").splitlines() if dockerignore.exists() else []
    parts = path.split("/")
    candidates = ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]

    ignored = False
    for line in lines:
        pattern = line.strip()
        if not pattern or line.startswith("#"):
            continue
        tokens = re.split(r"(\*\*/|\*\*|\*|\?)", pattern.removeprefix("!").strip("/"))
        regex = "".join(GLOBS.get(token) or re.escape(token) for token in tokens)
        if any(re.fullmatch(regex, candidate) for candidate in candidates):
            ignored = not pattern.startswith("!")
    return ignored


@pytest.mark.parametrize(
    ("context", "path"),
    [
        # Reports, documents, saved chats, logs and traces, wherever the run was started
        (".", "outputs/task_1_3252895e8b.pdf"),
        (".", "outputs/images/research_1/img_0.png"),
        (".", "multi_agents/outputs/run_1_topic/report.md"),
        (".", "deep_agents/outputs/run_1/report.md"),
        (".", "my-docs/contract.pdf"),
        (".", "backend/my-docs/contract.pdf"),
        (".", "data/reports.json"),
        (".", "backend/data/reports.json"),
        (".", "logs/app.log"),
        (".", "backend/logs/research_1.log"),
        (".", "multi_agents/.monocle/monocle_trace_1.json"),
        # Secrets
        (".", ".env"),
        (".", ".env.local"),
        (".", ".envrc"),
        (".", "multi_agents/.env"),
        (".", "docs/discord-bot/.env"),
        (".", "frontend/nextjs/.env.local"),
        ("docs/discord-bot", ".env"),
        ("frontend/nextjs", ".env"),
        ("frontend/nextjs", ".env.local"),
    ],
)
def test_private_files_are_not_copied(context, path):
    assert _is_ignored(context, path)


@pytest.mark.parametrize(
    ("context", "path"),
    [
        (".", "main.py"),
        (".", "multi_agents/requirements.txt"),
        (".", "backend/server/report_store.py"),
        # Source folders that share a name with the private ones
        (".", "frontend/nextjs/app/outputs/[...path]/route.ts"),
        (".", "evals/simple_evals/logs/.gitkeep"),
        ("frontend/nextjs", "app/outputs/[...path]/route.ts"),
        # Non-secret NEXT_PUBLIC_* values that `next build` compiles in
        (".", "frontend/nextjs/.env.production"),
        ("frontend/nextjs", ".env.production"),
    ],
)
def test_files_the_images_need_are_still_copied(context, path):
    assert not _is_ignored(context, path)
