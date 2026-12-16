"""Print how the classifier labels each page of a PDF, and a starter <name>.expected.json.

    python tests/pdf/show_page_types.py path/to/file.pdf

Check the labels against the PDF itself before saving the JSON: it records what the
classifier says today, which is only right if you have confirmed it.
"""

import hashlib
import json
import sys
from pathlib import Path

import pypdfium2 as pdfium

from gpt_researcher.document.pdf import PageClassifier, PageType


def main(path: Path) -> None:
    pdf = path.read_bytes()
    page_count = len(pdfium.PdfDocument(pdf))
    classifications = PageClassifier().classify(pdf, page_count)

    print(f"{path.name}: {page_count} pages\n")
    for index, c in enumerate(classifications):
        print(f"  page {index:>3}  {c.page_type.value:<8} {c.reason}")

    page_types: dict[str, list[int]] = {}
    for index, c in enumerate(classifications):
        if c.page_type is not PageType.TEXT:
            page_types.setdefault(c.page_type.value, []).append(index)
    expectations = {"sha256": hashlib.sha256(pdf).hexdigest(), "pages": page_count, "page_types": page_types}
    print(f"\nStarter {path.stem}.expected.json (check it first):\n")
    print(json.dumps(expectations, indent=2))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
