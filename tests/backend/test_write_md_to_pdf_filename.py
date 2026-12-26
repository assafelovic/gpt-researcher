"""Filename/directory hygiene for report PDF export (#1718)."""

from pathlib import Path
from urllib.parse import unquote

import pytest

from backend import utils as backend_utils


@pytest.fixture(autouse=True)
def fake_renderer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        backend_utils,
        "render_pdf",
        lambda text, file_path, css_path: Path(file_path).write_text("pdf", encoding="utf-8"),
    )


@pytest.mark.asyncio
async def test_empty_filename_does_not_write_dot_pdf():
    path = unquote(await backend_utils.write_md_to_pdf("# hi", filename=""))

    assert path.startswith("outputs/")
    assert not path.endswith("/.pdf")
    assert Path(path).exists()


@pytest.mark.asyncio
async def test_explicit_filename_preserved():
    path = await backend_utils.write_md_to_pdf("# hi", filename="my-report")

    assert path == "outputs/my-report.pdf"
    assert Path(path).exists()
