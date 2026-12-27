"""A store file that cannot be read is not an empty store: the next save must not erase it."""

import asyncio
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path

import pytest

from backend.server.report_store import ReportStore

OLD = {"old": {"id": "old", "answer": "Saved earlier"}}
NEW = {"id": "new", "answer": "Just finished"}


@pytest.fixture()
def path(tmp_path):
    path = tmp_path / "reports.json"
    path.write_text(json.dumps(OLD), encoding="utf-8")
    return path


def test_api_does_not_save_over_a_damaged_store(path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.server import app as app_module

    damaged = path.read_bytes()[:-5]
    path.write_bytes(damaged)
    monkeypatch.setattr(app_module, "report_store", ReportStore(path))
    client = TestClient(app_module.app, raise_server_exceptions=False)

    listed = client.get("/api/reports")
    saved = client.post("/api/reports", json=NEW)

    assert path.read_bytes() == damaged
    assert (listed.status_code, saved.status_code) == (500, 500)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b'{"old": {"id": "old", "answer": "Sav', id="truncated"),
        pytest.param(b'{"old": {"id": "old"},}', id="typo"),
        pytest.param(b'{"old": {"answer": "caf\xe9"}}', id="not-utf8"),
        pytest.param(b'[{"id": "old"}]', id="not-an-object"),
    ],
)
@pytest.mark.asyncio
async def test_damaged_store_is_reported_until_it_is_repaired(path, content):
    path.write_bytes(content)
    store = ReportStore(path)

    with pytest.raises(ValueError, match="reports.json"):
        await store.upsert_report("new", NEW)
    with pytest.raises(ValueError, match="reports.json"):
        await store.delete_report("old")
    with pytest.raises(ValueError, match="reports.json"):
        await store.get_report("old")
    with pytest.raises(ValueError, match="reports.json"):
        await store.list_reports()
    assert path.read_bytes() == content

    path.write_text(json.dumps(OLD), encoding="utf-8")
    await store.upsert_report("new", NEW)
    assert await store.list_reports() == [OLD["old"], NEW]


@pytest.mark.asyncio
async def test_store_without_read_permission_is_kept(path, monkeypatch):
    def denied(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_text", denied)
        with pytest.raises(PermissionError):
            await ReportStore(path).upsert_report("new", NEW)

    assert json.loads(path.read_text(encoding="utf-8")) == OLD


@pytest.mark.parametrize("empty_file", [False, True])
@pytest.mark.asyncio
async def test_first_save_creates_the_store(tmp_path, empty_file):
    path = tmp_path / "data" / "reports.json"
    if empty_file:
        path.parent.mkdir()
        path.touch()
    store = ReportStore(path)

    assert await store.list_reports() == []
    assert await store.get_report("new") is None
    assert await store.delete_report("new") is False
    await store.upsert_report("new", NEW)

    assert await ReportStore(path).list_reports() == [NEW]


@pytest.mark.parametrize("operation", ["upsert", "delete"])
def test_overlapping_writers_keep_each_others_changes(path, monkeypatch, operation):
    first_ready = threading.Event()
    release_first = threading.Event()
    real_replace = os.replace

    def pause_first_replace(src, dst):
        if not first_ready.is_set():
            first_ready.set()
            assert release_first.wait(10)
        return real_replace(src, dst)

    async def second_write():
        store = ReportStore(path)
        if operation == "upsert":
            await store.upsert_report("other", {"id": "other"})
        else:
            assert await store.delete_report("old")

    monkeypatch.setattr(os, "replace", pause_first_replace)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(asyncio.run, ReportStore(path).upsert_report("new", NEW))
        try:
            assert first_ready.wait(5)
            second = pool.submit(asyncio.run, second_write())
            try:
                # An unlocked writer completes here and is then overwritten. :-)
                second.result(timeout=1)
            except TimeoutError:
                pass
        finally:
            release_first.set()
        first.result(timeout=5)
        second.result(timeout=5)

    stored = json.loads(path.read_text(encoding="utf-8"))
    expected = {**OLD, "new": NEW, "other": {"id": "other"}}
    if operation == "delete":
        expected = {"new": NEW}
    assert stored == expected


@pytest.mark.asyncio
async def test_save_reaches_the_disk_before_it_replaces_the_store(path, monkeypatch):
    order = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (real_fsync(fd), order.append("fsync")))
    monkeypatch.setattr(os, "replace", lambda src, dst: (real_replace(src, dst), order.append("replace")))

    await ReportStore(path).upsert_report("new", NEW)

    assert order == ["fsync", "replace"]


@pytest.mark.asyncio
async def test_failed_save_leaves_nothing_behind(path, monkeypatch):
    def disk_error(src, dst):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "replace", disk_error)
    with pytest.raises(OSError):
        await ReportStore(path).upsert_report("new", NEW)

    assert json.loads(path.read_text(encoding="utf-8")) == OLD
    assert set(os.listdir(path.parent)) <= {"reports.json", "reports.json.lock"}
