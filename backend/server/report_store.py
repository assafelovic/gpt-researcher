import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List

from filelock import AsyncFileLock


class ReportStore:
    def __init__(self, path: Path):
        self._path = path
        self._lock = asyncio.Lock()
        self._file_lock = AsyncFileLock(f"{path}.lock")

    async def _ensure_parent_dir(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)

    async def _read_all_unlocked(self) -> Dict[str, Dict[str, Any]]:
        try:
            # An empty file has nothing to lose, so it counts as a new store.
            data = json.loads(self._path.read_text(encoding="utf-8").strip() or "{}")
            if isinstance(data, dict):
                return data  # type: ignore[return-value]
            reason = "not a JSON object"
        except FileNotFoundError:
            return {}
        except ValueError as e:
            reason = str(e)
        # Returning {} here would let the next save erase every report.
        raise ValueError(f"Report store {self._path} is damaged, repair or move the file: {reason}")

    async def _write_all_unlocked(self, data: Dict[str, Dict[str, Any]]) -> None:
        await self._ensure_parent_dir()
        content = json.dumps(data, ensure_ascii=False)
        # The lock does not cover other worker processes, so each save needs its own temporary file.
        tmp_path = self._path.with_name(f"{self._path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp_path.open("x", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            tmp_path.replace(self._path)
        finally:
            tmp_path.unlink(missing_ok=True)

    async def list_reports(self, report_ids: List[str] | None = None) -> List[Dict[str, Any]]:
        async with self._lock:
            data = await self._read_all_unlocked()
            if report_ids is None:
                return list(data.values())
            return [data[report_id] for report_id in report_ids if report_id in data]

    async def get_report(self, report_id: str) -> Dict[str, Any] | None:
        async with self._lock:
            data = await self._read_all_unlocked()
            return data.get(report_id)

    async def upsert_report(self, report_id: str, report: Dict[str, Any]) -> None:
        await self._ensure_parent_dir()
        async with self._lock, self._file_lock:
            data = await self._read_all_unlocked()
            data[report_id] = report
            await self._write_all_unlocked(data)

    async def delete_report(self, report_id: str) -> bool:
        await self._ensure_parent_dir()
        async with self._lock, self._file_lock:
            data = await self._read_all_unlocked()
            existed = report_id in data
            if existed:
                del data[report_id]
                await self._write_all_unlocked(data)
            return existed
