"""Loading one format must not initialize unrelated document loaders."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import gpt_researcher.document.document as document_module

LOADER_NAMES = (
    "PDFLoader",
    "UnstructuredEPubLoader",
    "TextLoader",
    "UnstructuredWordDocumentLoader",
    "UnstructuredPowerPointLoader",
    "UnstructuredCSVLoader",
    "UnstructuredExcelLoader",
    "UnstructuredMarkdownLoader",
    "BSHTMLLoader",
)


@pytest.fixture
def loader_factories(monkeypatch):
    factories = {}
    for name in LOADER_NAMES:
        factory = Mock(name=name)
        monkeypatch.setattr(document_module, name, factory)
        factories[name] = factory
    return factories


def test_text_file_only_constructs_text_loader(tmp_path, loader_factories):
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    loader_factories["TextLoader"].return_value.load.return_value = [
        SimpleNamespace(page_content="hello", metadata={"source": str(path)})
    ]

    docs = asyncio.run(document_module.DocumentLoader(path).load())

    assert docs == [{"raw_content": "hello", "url": "notes.txt"}]
    loader_factories["TextLoader"].assert_called_once_with(
        str(path), encoding="utf-8-sig"
    )
    for name, factory in loader_factories.items():
        if name != "TextLoader":
            factory.assert_not_called()


def test_unavailable_unselected_loader_does_not_block_text(
    tmp_path, loader_factories
):
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    loader_factories["TextLoader"].return_value.load.return_value = [
        SimpleNamespace(page_content="hello", metadata={"source": str(path)})
    ]
    loader_factories["UnstructuredEPubLoader"].side_effect = ImportError(
        "optional EPUB dependency is unavailable"
    )

    docs = asyncio.run(document_module.DocumentLoader(path).load())

    assert docs == [{"raw_content": "hello", "url": "notes.txt"}]
    loader_factories["UnstructuredEPubLoader"].assert_not_called()


def test_unknown_extension_does_not_construct_a_loader(tmp_path, loader_factories):
    path = tmp_path / "notes.unsupported"
    path.write_text("hello", encoding="utf-8")

    pages = asyncio.run(
        document_module.DocumentLoader(path)._load_document(str(path), "unsupported")
    )

    assert pages == []
    for factory in loader_factories.values():
        factory.assert_not_called()


@pytest.mark.parametrize(
    "extension,loader_name,content,expected_kwargs",
    [
        ("txt", "TextLoader", b"hello", {"encoding": "utf-8-sig"}),
        ("txt", "TextLoader", b"caf\xe9", {"encoding": None}),
        ("html", "BSHTMLLoader", b"<p>hello</p>", {"open_encoding": "utf-8-sig"}),
        ("htm", "BSHTMLLoader", b"<p>caf\xe9</p>", {"open_encoding": None}),
        ("csv", "UnstructuredCSVLoader", b"name,value", {"mode": "elements"}),
        ("xls", "UnstructuredExcelLoader", b"placeholder", {"mode": "elements"}),
        ("xlsx", "UnstructuredExcelLoader", b"placeholder", {"mode": "elements"}),
        ("doc", "UnstructuredWordDocumentLoader", b"placeholder", {}),
        ("docx", "UnstructuredWordDocumentLoader", b"placeholder", {}),
        ("pdf", "PDFLoader", b"placeholder", {}),
        ("epub", "UnstructuredEPubLoader", b"placeholder", {}),
        ("pptx", "UnstructuredPowerPointLoader", b"placeholder", {}),
        ("md", "UnstructuredMarkdownLoader", b"placeholder", {}),
    ],
)
def test_selected_loader_preserves_constructor_arguments(
    tmp_path, loader_factories, extension, loader_name, content, expected_kwargs
):
    path = tmp_path / f"notes.{extension}"
    path.write_bytes(content)
    expected_pages = [object()]
    loader_factories[loader_name].return_value.load.return_value = expected_pages

    pages = asyncio.run(
        document_module.DocumentLoader(path)._load_document(str(path), extension)
    )

    assert pages is expected_pages
    loader_factories[loader_name].assert_called_once_with(str(path), **expected_kwargs)
    loader_factories[loader_name].return_value.load.assert_called_once_with()
    for name, factory in loader_factories.items():
        if name != loader_name:
            factory.assert_not_called()


@pytest.mark.parametrize("failure_phase", ["construction", "load"])
def test_selected_loader_failure_keeps_existing_error_behavior(
    tmp_path, loader_factories, capsys, failure_phase
):
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    factory = loader_factories["TextLoader"]
    if failure_phase == "construction":
        factory.side_effect = RuntimeError("selected loader failed")
    else:
        factory.return_value.load.side_effect = RuntimeError("selected loader failed")
    loader = document_module.DocumentLoader(path)

    assert asyncio.run(loader._load_document(str(path), "txt")) == []
    output = capsys.readouterr().out
    assert "selected loader failed" in output
    assert str(path) in output
    if failure_phase == "load":
        assert "Failed to load txt document" in output

    with pytest.raises(ValueError, match="Failed to load any documents"):
        asyncio.run(loader.load())
