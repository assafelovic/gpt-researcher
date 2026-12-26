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


def test_code_examples_and_unsupported_images_do_not_break_the_document(tmp_path, monkeypatch):
    from docx import Document

    from backend.utils import write_md_to_word

    monkeypatch.chdir(tmp_path)
    os.makedirs("outputs/images")
    with open("outputs/images/chart.png", "wb") as f:
        f.write(PNG)
    with open("outputs/images/photo.webp", "wb") as f:
        f.write(b"RIFF\x1a\x00\x00\x00WEBPVP8 ")

    example = "![chart](/outputs/images/chart.png)"
    text = f"```\n{example}\n```\n\n![photo](/outputs/images/photo.webp)\n\n{example}\n"
    assert asyncio.run(write_md_to_word(text, "report"))

    doc = Document(str(tmp_path / "outputs" / "report.docx"))
    body = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    assert example in body
    assert str(tmp_path) not in body
    assert "<image: photo.webp>" in body
    assert len(doc.inline_shapes) == 1
