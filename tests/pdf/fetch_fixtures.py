"""Download the public PDF fixtures into tests/pdf/fixtures/ (they are not committed).

    python tests/pdf/fetch_fixtures.py

Each file is fetched from arXiv at a fixed version and checked against the SHA-256
of the copy the tests' expectations were written against. A file whose checksum
differs is not saved: arXiv may re-render papers, and different bytes could change
page types. Pass --accept-different to save it anyway (with a warning).

The papers are downloaded, not redistributed: arXiv's default licence does not
allow republishing them in this repository.
"""

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures"

SOURCES = {
    "two-column-paper.pdf": (
        "https://arxiv.org/pdf/1810.04805v2",  # BERT
        "5692a5514787a8c6727b4ff3b726a3385798bc68e12138d1d4af83947e2acf6e",
    ),
    "borderless-table.pdf": (
        "https://arxiv.org/pdf/1907.11692v1",  # RoBERTa
        "76a3872d244793563a5b000b818cbaf0ca8972ab1145d32be474c05b2a8f3070",
    ),
}


def fetch(name: str, url: str, sha256: str, accept_different: bool) -> bool:
    target = FIXTURES_DIR / name
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == sha256:
        print(f"ok        {name} (already present)")
        return True

    request = urllib.request.Request(url, headers={"User-Agent": "gpt-researcher-test-fixtures"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
    except Exception as e:
        print(f"FAILED    {name}: could not download {url}: {e}")
        return False

    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256 and not accept_different:
        print(f"MISMATCH  {name}: {url} served different bytes (sha256 {digest[:12]}…, expected {sha256[:12]}…); not saved. "
              "Use --accept-different to save it anyway.")
        return False
    if digest != sha256:
        print(f"WARNING   {name}: saved, but differs from the expected version; exact page-type tests may fail.")

    target.write_bytes(data)
    print(f"saved     {name} ({len(data):,} bytes)")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--accept-different", action="store_true", help="save files whose checksum differs")
    args = parser.parse_args()
    FIXTURES_DIR.mkdir(exist_ok=True)
    results = [fetch(name, url, sha256, args.accept_different) for name, (url, sha256) in SOURCES.items()]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
