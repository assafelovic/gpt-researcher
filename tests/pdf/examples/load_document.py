"""Example: run PDFLoader on one PDF with a chosen set of backends, and compare.

Set DOCUMENT_PATH and BACKEND_SETS below (or pass a path as the first argument), then
run from the repo root:

    uv run python tests/pdf/examples/load_document.py

Each set in BACKEND_SETS is one run through the real PDFLoader, the same path every
PDF in gpt-researcher takes. ["text"] reproduces the extractor from before this
change; add backends to see what each one changes. A backend that cannot run here
(extra not installed, models not downloaded, vision switched off) is dropped, and the
run says so.

For each run it prints the backends in use, every page's parser and size with a
preview, and the timings; at the end, one line per run to compare them. With
SAVE_OUTPUT, the text PDFScraper would hand to the research loop is written to
tests/pdf/examples/output/ (gitignored), one Markdown file per run.

Under the hood this sets PDF_BACKENDS, the same setting the app reads.
"""

import os
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

# ---- set me -------------------------------------------------------------------
DOCUMENT_PATH = "tests/pdf/fixtures/two-column-paper.pdf"  # absolute, or relative to the repo root
BACKEND_SETS = [
    ["text"],                                         # before the change: the old extractor
    ["text", "table"],                                # + tables as Markdown
    ["text", "table", "ocr", "docling", "vision"],    # everything that can run here
]
WARM_RUNS = 2        # extra runs after the first, to time without model loading; 0 to skip
PREVIEW_CHARS = 160  # characters of each page to print; 0 for none
SAVE_OUTPUT = True
# --------------------------------------------------------------------------------

from gpt_researcher.document.pdf import get_engine  # noqa: E402
from gpt_researcher.document.pdf_loader import PDFLoader  # noqa: E402


def run(path: Path, backends: list[str]) -> dict:
    os.environ["PDF_BACKENDS"] = ",".join(backends)
    get_engine.cache_clear()  # the engine is built once per process; rebuild it for this set

    start = time.perf_counter()
    engine = get_engine()
    build_ms = (time.perf_counter() - start) * 1000
    in_use = engine.registry.in_use

    start = time.perf_counter()
    docs = PDFLoader(path).load()
    first_ms = (time.perf_counter() - start) * 1000
    warm = []
    for _ in range(WARM_RUNS):
        start = time.perf_counter()
        PDFLoader(path).load()
        warm.append((time.perf_counter() - start) * 1000)

    label = "+".join(backends)
    print(f"\n=== {label}")
    dropped = [b for b in backends if b not in in_use]
    print(f"in use: {', '.join(in_use)}" + (f"   (not available here: {', '.join(dropped)})" if dropped else ""))
    for d in docs:
        text = d.page_content.strip()
        line = f"  page {d.metadata['page'] + 1:>3}  {d.metadata['parser']:<8} {len(text):>6} chars"
        if PREVIEW_CHARS and text:
            line += "   " + text[:PREVIEW_CHARS].replace("\n", " ⏎ ")
        print(line)
    timing = f"engine built in {build_ms:.0f} ms; parse {first_ms:.0f} ms first run"
    if warm:
        timing += f", {min(warm):.0f} ms warm (best of {len(warm)})"
    print(timing)

    if SAVE_OUTPUT:
        out = Path(__file__).parent / "output" / f"{path.stem}.{label}.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text("\n".join(d.page_content for d in docs))  # joined as PDFScraper joins them
        print(f"output: {out.relative_to(REPO)}")

    return {
        "label": label,
        "pages_with_text": sum(1 for d in docs if d.page_content.strip()),
        "pages": len(docs),
        "chars": sum(len(d.page_content) for d in docs),
        "tables": sum(d.page_content.count("\n| --- ") + d.page_content.startswith("| --- ") for d in docs),
        "parsers": Counter(d.metadata["parser"] for d in docs),
        "ms": min(warm) if warm else first_ms,
    }


def main(path: Path) -> None:
    print(f"{path.name}")
    results = [run(path, backends) for backends in BACKEND_SETS]
    print(f"\n{'run':<40} {'pages with text':>15} {'chars':>8} {'tables':>6} {'ms':>8}  parsers")
    for r in results:
        parsers = ", ".join(f"{n} {p}" for p, n in r["parsers"].most_common())
        print(f"{r['label']:<40} {r['pages_with_text']:>8} of {r['pages']:<4} {r['chars']:>8} {r['tables']:>6} {r['ms']:>8.0f}  {parsers}")


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else DOCUMENT_PATH).expanduser()
    main(target if target.is_absolute() else REPO / target)
