"""The Docling backend: availability (package and models), batching, and one real run.

Most tests use a fake Docling document, so they run anywhere. The last test runs
the real Docling on a fixture paper, only when Docling is installed, its models
are downloaded, and the paper is present.
"""

from dataclasses import dataclass, field

import pytest

from gpt_researcher.document.pdf import DoclingBackend, PageType
from gpt_researcher.document.pdf.backends import AVAILABLE
from gpt_researcher.document.pdf.backends import availability as availability_module
from gpt_researcher.document.pdf.backends import docling as docling_module
from gpt_researcher.document.pdf.backends.docling import _runs

from .cases import FIXTURES_DIR


@dataclass
class FakeDocument:
    """Stands in for a DoclingDocument: Markdown per page."""

    first: int
    last: int

    def export_to_markdown(self, page_no: int) -> str:
        assert self.first + 1 <= page_no <= self.last + 1
        return f"## Page {page_no}\n"


@dataclass
class FakeDocling(DoclingBackend):
    calls: list = field(default_factory=list)

    def __post_init__(self):
        super().__init__()

    def _convert(self, pdf, first, last):
        self.calls.append((first, last))
        return FakeDocument(first, last)


def test_runs_of_consecutive_pages():
    assert _runs([7, 2, 3, 4]) == [(2, 4), (7, 7)]
    assert _runs([5]) == [(5, 5)]


def test_one_conversion_per_run_and_markdown_per_page():
    backend = FakeDocling()
    results = backend.parse(b"%PDF", [2, 3, 7])
    assert backend.calls == [(2, 3), (7, 7)]
    assert [(r.index, r.content, r.backend) for r in results] == [
        (2, "## Page 3", "docling"),
        (3, "## Page 4", "docling"),
        (7, "## Page 8", "docling"),
    ]


def test_a_failed_conversion_raises_so_the_engine_escalates():
    class Failing(DoclingBackend):
        def _convert(self, pdf, first, last):
            raise RuntimeError("Docling could not convert")

    with pytest.raises(RuntimeError):
        Failing().parse(b"%PDF", [0])


def test_models_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", str(tmp_path))
    assert docling_module._models_folder() == str(tmp_path)
    monkeypatch.delenv("DOCLING_ARTIFACTS_PATH")
    monkeypatch.setattr(docling_module.Path, "home", lambda: tmp_path)
    assert docling_module._models_folder() is None  # nothing downloaded: Docling fetches them itself
    (tmp_path / ".cache" / "docling" / "models").mkdir(parents=True)
    assert docling_module._models_folder() == str(tmp_path / ".cache" / "docling" / "models")


def test_unavailable_when_not_installed(monkeypatch):
    monkeypatch.setattr(availability_module.importlib.util, "find_spec", lambda name: None)
    status = DoclingBackend().is_available()
    assert not status and "uv sync --extra pdf-docling" in status.reason


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """Docling counted as installed; no models folder unless a test makes one."""
    monkeypatch.setattr(docling_module, "require_packages", lambda *a, **k: AVAILABLE)
    monkeypatch.delenv("DOCLING_ARTIFACTS_PATH", raising=False)
    monkeypatch.setattr(docling_module.Path, "home", lambda: tmp_path)
    return tmp_path


def download_models(folder, names):
    for name in names:
        (folder / name).mkdir(parents=True)
        (folder / name / "model.safetensors").write_bytes(b"weights")


def test_unavailable_until_the_models_are_downloaded(installed):
    status = DoclingBackend().is_available()
    assert not status and "docling-tools models download" in status.reason


def test_available_with_the_models_in_the_default_folder(installed):
    download_models(installed / ".cache" / "docling" / "models", docling_module._LAYOUT_AND_TABLE_MODELS + (docling_module._FORMULA_MODEL,))
    assert DoclingBackend().is_available()


def test_names_the_missing_models(installed):
    folder = installed / ".cache" / "docling" / "models"
    download_models(folder, docling_module._LAYOUT_AND_TABLE_MODELS)  # no formula model
    status = DoclingBackend().is_available()
    assert not status and docling_module._FORMULA_MODEL in status.reason
    assert DoclingBackend(formulas=False).is_available()  # does not need it


def test_used_directly_without_models_it_raises_instead_of_downloading(installed):
    with pytest.raises(RuntimeError, match="docling-tools models download"):
        DoclingBackend()._get_converter()


def test_models_from_the_env_variable(installed, monkeypatch, tmp_path):
    elsewhere = tmp_path / "models-elsewhere"
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", str(elsewhere))
    status = DoclingBackend().is_available()
    assert not status and "is not a folder" in status.reason
    download_models(elsewhere, docling_module._LAYOUT_AND_TABLE_MODELS + (docling_module._FORMULA_MODEL,))
    assert DoclingBackend().is_available()


def test_handles_the_types_text_gets_wrong_but_not_scans():
    handles = DoclingBackend.handles
    assert PageType.TABLE in handles and PageType.MATH in handles
    assert PageType.SCANNED not in handles and PageType.TEXT not in handles


@pytest.mark.timeout(600)  # first run downloads and loads the models: slow, but never hang the suite
def test_real_docling_on_a_table_page():
    pytest.importorskip("docling")
    status = DoclingBackend(formulas=False).is_available()
    if not status:
        pytest.skip(f"Docling is not ready: {status.reason}")
    path = FIXTURES_DIR / "two-column-paper.pdf"
    if not path.exists():
        pytest.skip("two-column-paper.pdf not found: run python tests/pdf/fetch_fixtures.py")
    [result] = DoclingBackend(formulas=False).parse(path.read_bytes(), [5])
    row = next(line for line in result.content.splitlines() if "BERT" in line and "82.1" in line)
    assert row.startswith("|") and "86.7/85.9" in row
