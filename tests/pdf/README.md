# Testing PDF page classification

Before parsing a PDF, we label each page with a **page type** (text, table, scanned…).
These tests check that the labels are right. They run offline.

Run every command from the repo root.

## Run the tests

```bash
uv run pytest tests/pdf
```

## Get the test PDFs

The tests use two kinds of PDF, and only these:

- **Generated, nothing to do:** each test run builds a small PDF with one page of every type, including a scanned page with real words for OCR.
- **BERT and RoBERTa papers:** `uv run python tests/pdf/fetch_fixtures.py` downloads them into `tests/pdf/fixtures/` (not in git). Tests that need them are skipped, with that command, until they are there.

Any other PDF in `tests/pdf/fixtures/` is ignored.

## Check your own PDF

The tests don't pick up your own PDFs. To see how one is handled, use the scripts below,
or print each page's type:

```bash
uv run python tests/pdf/show_page_types.py ~/Downloads/report.pdf
```

The expectations files next to the two papers (`*.expected.json`) record each page's
type, a checksum and known phrases; `tests/pdf/fixtures/expected.example.json` shows
the format.

## Try a document by hand

Two scripts in `examples/`, each with a path to set at the top (or pass a path as the first argument):

- **Classify a document, timing each page:**
  ```bash
  uv run python tests/pdf/examples/classify_document.py ~/Downloads/report.pdf
  ```
  Prints every page's type, the classifier's reason and the milliseconds it took.

- **Run PDFLoader with chosen backends, and compare:**
  ```bash
  uv run python tests/pdf/examples/load_document.py ~/Downloads/report.pdf
  ```
  Runs the real `PDFLoader` once per entry in `BACKEND_SETS`. `["text"]` is the
  extractor from before the page router; add `table`, `ocr`, `docling` or `vision`
  to see what each one changes. Prints each page's parser and a preview, the
  timings, and a one-line comparison per run; the full text of each run is saved
  in `tests/pdf/examples/output/` (not committed).

## The page types

A page gets the first type in this list that fits it.

| Type | The page is… |
|---|---|
| `blank` | empty |
| `scanned` | a picture of a page, with no text in it |
| `form` | a form with fields to fill in |
| `slide` | a presentation slide |
| `figure` | mostly a chart, diagram or picture |
| `table` | holding a table of numbers |
| `math` | full of equations |
| `code` | mostly code |
| `text` | anything else |

The exact rules and their limits are in `Thresholds`, in
`gpt_researcher/document/pdf/page_classifier.py`.

## Add a new page type

Say you want a `chart` type.

1. Add `CHART = "chart"` to `PageType` in `gpt_researcher/document/pdf/models.py`.
2. If you need a new measurement, add it to `PageFeatures` (same file) and compute it in
   `gpt_researcher/document/pdf/page_features.py`.
3. Add the rule to `PageClassifier.decide()` in `page_classifier.py`, at the right place in the list.
4. Add an example page to `ALL_TYPES_PAGES` in `tests/pdf/synthetic_pdf.py`.
5. Add test cases to `tests/pdf/test_page_classifier.py`.
6. Run `uv run pytest tests/pdf`.
