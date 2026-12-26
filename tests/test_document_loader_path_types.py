import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
import pytest

from gpt_researcher.context.select import select_context
from gpt_researcher.document.document import DocumentLoader, _disambiguate_sources


def test_document_loader_single_file_str(tmp_path):
    doc_path = tmp_path / "sample.txt"
    doc_path.write_text("Hello from single file string", encoding="utf-8")

    docs = asyncio.run(DocumentLoader(str(doc_path)).load())
    assert len(docs) == 1
    assert docs[0]["raw_content"] == "Hello from single file string"
    assert docs[0]["url"] == "sample.txt"


def test_document_loader_single_file_path(tmp_path):
    doc_path = tmp_path / "research.txt"
    doc_path.write_text("Autonomous AI agent research", encoding="utf-8")

    docs = asyncio.run(DocumentLoader(doc_path).load())
    assert len(docs) == 1
    assert docs[0]["raw_content"] == "Autonomous AI agent research"
    assert docs[0]["url"] == "research.txt"


def test_document_loader_directory_str_and_path(tmp_path):
    (tmp_path / "a.txt").write_text("content a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("content b", encoding="utf-8")

    docs_str = asyncio.run(DocumentLoader(str(tmp_path)).load())
    assert len(docs_str) == 2
    assert {d["url"]: d["raw_content"] for d in docs_str} == {
        "a.txt": "content a",
        "b.txt": "content b",
    }

    docs_path = asyncio.run(DocumentLoader(tmp_path).load())
    assert len(docs_path) == 2
    assert {d["url"]: d["raw_content"] for d in docs_path} == {
        "a.txt": "content a",
        "b.txt": "content b",
    }


@pytest.mark.asyncio
async def test_blank_local_file_is_not_evidence_on_the_shortcut(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPRESSION_THRESHOLD", "8000")
    blank = tmp_path / "blank.txt"
    blank.write_text(" \t\n", encoding="utf-8")
    study = tmp_path / "study.txt"
    study.write_text("  cost: 17 USD", encoding="utf-8")
    cfg = SimpleNamespace(context_filter="keyword")

    assert await select_context("cost", await DocumentLoader(blank).load(), cfg) == ""
    pages = await DocumentLoader([blank, study]).load()
    context = await select_context("cost", pages, cfg)
    assert "blank.txt" not in context
    assert "Source: study.txt" in context and "  cost: 17 USD" in context


def test_document_loader_list_of_mixed_paths(tmp_path):
    f1 = tmp_path / "file1.txt"
    f2 = tmp_path / "file2.txt"
    f1.write_text("content 1", encoding="utf-8")
    f2.write_text("content 2", encoding="utf-8")

    docs = asyncio.run(DocumentLoader([str(f1), f2]).load())
    assert len(docs) == 2
    assert {d["url"]: d["raw_content"] for d in docs} == {
        "file1.txt": "content 1",
        "file2.txt": "content 2",
    }


@pytest.mark.parametrize("inputs", ["directory", "files", "roots", "mixed"])
def test_document_loader_distinguishes_sources_with_the_same_basename(tmp_path, inputs):
    for region in ("north", "south"):
        directory = tmp_path / region
        directory.mkdir()
        (directory / "notes.txt").write_text(f"Notes for {region}", encoding="utf-8")

    north, south = tmp_path / "north", tmp_path / "south"
    paths = {
        "directory": tmp_path,
        "files": [os.fsencode(north / "notes.txt"), south / "notes.txt"],
        "roots": [str(north), south],
        "mixed": [north, south / "notes.txt"],
    }
    docs = asyncio.run(DocumentLoader(paths[inputs]).load())
    assert {doc["url"]: doc["raw_content"] for doc in docs} == {
        "north/notes.txt": "Notes for north",
        "south/notes.txt": "Notes for south",
    }
    context = asyncio.run(select_context("notes", docs, SimpleNamespace(context_filter="none")))
    assert "Source: north/notes.txt" in context
    assert "Source: south/notes.txt" in context
    assert str(tmp_path) not in context


def test_matching_nested_paths_across_same_named_roots(tmp_path):
    roots = [tmp_path / region / "reports" for region in ("north", "south")]
    for root in roots:
        (root / "archive").mkdir(parents=True)
        (root / "archive" / "notes.txt").write_text(root.parent.name, encoding="utf-8")
    (roots[0] / "archive" / "other.txt").write_text("unique", encoding="utf-8")

    docs = asyncio.run(DocumentLoader(roots).load())
    assert {doc["url"]: doc["raw_content"] for doc in docs} == {
        "north/reports/archive/notes.txt": "north",
        "south/reports/archive/notes.txt": "south",
        "archive/other.txt": "unique",
    }


def test_expanded_file_labels_do_not_shadow_directory_labels(tmp_path):
    folder = tmp_path / "reports"
    paths = [tmp_path / "north" / "notes.txt", tmp_path / "south" / "notes.txt"]
    for path in [folder / "north" / "notes.txt", *paths]:
        path.parent.mkdir(parents=True)
        path.write_text("notes", encoding="utf-8")

    docs = asyncio.run(DocumentLoader([*paths, folder]).load())
    assert docs[-1]["url"] == "north/notes.txt"
    assert len({doc["url"] for doc in docs}) == 3
    assert all(not Path(doc["url"]).is_absolute() for doc in docs)


def test_colliding_files_share_one_label_per_file_even_without_metadata(tmp_path, monkeypatch):
    paths = [tmp_path / "report.pdf", tmp_path / "archive" / "report.pdf"]
    paths[1].parent.mkdir()
    for path in paths:
        path.touch()

    async def load_pages(path, extension):
        return [SimpleNamespace(page_content=text, metadata={}) for text in ("one", "two")]

    loader = DocumentLoader(paths)
    monkeypatch.setattr(loader, "_load_document", load_pages)
    docs = asyncio.run(loader.load())
    assert [doc["url"] for doc in docs] == ["report.pdf"] * 2 + ["archive/report.pdf"] * 2


def test_unrelated_paths_do_not_expose_private_directories():
    root = Path.cwd().anchor
    files = [
        (os.path.join(root, folder, "notes.txt"), "notes.txt", [{"url": "notes.txt"}])
        for folder in ("private-a", "private-b")
    ]
    _disambiguate_sources(files)
    assert [docs[0]["url"] for _, _, docs in files] == ["source-1/notes.txt", "source-2/notes.txt"]


def test_document_loader_invalid_type():
    with pytest.raises(ValueError, match="Invalid type for path"):
        asyncio.run(DocumentLoader(12345).load())


def test_document_loader_empty_or_missing_raises(tmp_path):
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="Failed to load any documents"):
        asyncio.run(DocumentLoader(str(empty_dir)).load())


@pytest.mark.parametrize("target", ["file", "directory"])
def test_document_loader_scandir_entry_with_bytes_path(tmp_path, target):
    if target == "file":
        path = tmp_path / "note.txt"
        path.write_text("hello", encoding="utf-8")
        scan_root = tmp_path
    else:
        path = tmp_path / "documents"
        path.mkdir()
        (path / "note.txt").write_text("hello", encoding="utf-8")
        scan_root = tmp_path

    entry = next(e for e in os.scandir(os.fsencode(scan_root)) if e.name == os.fsencode(path.name))
    assert isinstance(entry.path, bytes)

    docs = asyncio.run(DocumentLoader(entry).load())
    assert [doc["raw_content"] for doc in docs] == ["hello"]
    assert [doc["url"] for doc in docs] == ["note.txt"]


def test_document_loader_list_with_scandir_bytes_entry(tmp_path):
    (tmp_path / "a.txt").write_text("content a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("content b", encoding="utf-8")
    entry = next(e for e in os.scandir(os.fsencode(tmp_path)) if e.name == b"a.txt")

    docs = asyncio.run(DocumentLoader([entry, tmp_path / "b.txt"]).load())
    assert {doc["url"]: doc["raw_content"] for doc in docs} == {
        "a.txt": "content a",
        "b.txt": "content b",
    }
