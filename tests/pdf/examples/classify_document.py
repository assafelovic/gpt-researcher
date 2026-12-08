"""Example: classify every page of one PDF, and time each page.

Set DOCUMENT_PATH below (or pass a path as the first argument), then run from the repo root:

    uv run python tests/pdf/examples/classify_document.py
    uv run python tests/pdf/examples/classify_document.py ~/Downloads/report.pdf

Prints each page's type, the reason the classifier gave, and how long measuring and
classifying that page took. Nothing is parsed: this is the cheap step that decides
which backend each page goes to.
"""

import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

# ---- set me -------------------------------------------------------------------
DOCUMENT_PATH = "tests/pdf/fixtures/two-column-paper.pdf"  # absolute, or relative to the repo root
# --------------------------------------------------------------------------------

import pypdfium2 as pdfium  # noqa: E402

from gpt_researcher.document.pdf import PageClassifier  # noqa: E402
from gpt_researcher.document.pdf.page_features import measure_page  # noqa: E402
from gpt_researcher.document.pdf.pdfium_utils import PDFIUM_LOCK  # noqa: E402


def main(path: Path) -> None:
    pdf = path.read_bytes()
    classifier = PageClassifier()

    rows = []
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(pdf)
        try:
            for index in range(len(document)):
                start = time.perf_counter()
                try:
                    features = measure_page(document, index)
                except Exception:  # as in the engine: a page that cannot be measured is text
                    features = None
                verdict = classifier.decide(features)
                rows.append((index, verdict, (time.perf_counter() - start) * 1000))
        finally:
            document.close()

    # The engine classifies the whole document in one call; time that too.
    start = time.perf_counter()
    classifier.classify(pdf, len(rows))
    whole_ms = (time.perf_counter() - start) * 1000

    print(f"\n{path.name}: {len(rows)} pages\n")
    print(f"{'page':>4}  {'type':<8}  {'ms':>7}  reason")
    for index, verdict, ms in rows:
        print(f"{index + 1:>4}  {verdict.page_type.value:<8}  {ms:>7.1f}  {verdict.reason}")

    times = [ms for _, _, ms in rows]
    counts = Counter(v.page_type.value for _, v, _ in rows)
    print(f"\nper page: {sum(times) / len(times):.1f} ms on average, {max(times):.1f} ms at most")
    print(f"whole document in one classify() call: {whole_ms:.1f} ms")
    print("types: " + ", ".join(f"{n} {t}" for t, n in counts.most_common()))


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else DOCUMENT_PATH).expanduser()
    main(target if target.is_absolute() else REPO / target)
