import asyncio
import base64
import os

import pytest

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg=="
)


def test_write_md_to_word_embeds_generated_images(tmp_path, monkeypatch):
    pytest.importorskip("htmldocx")
    from docx import Document

    from backend.utils import write_md_to_word

    monkeypatch.chdir(tmp_path)
    os.makedirs("outputs/images")
    with open("outputs/images/chart.png", "wb") as f:
        f.write(PNG)

    text = "# Report\n\n![chart](/outputs/images/chart.png)\n"
    path = asyncio.run(write_md_to_word(text, "report"))

    assert path
    doc = Document(str(tmp_path / "outputs" / "report.docx"))
    assert len(doc.inline_shapes) == 1
