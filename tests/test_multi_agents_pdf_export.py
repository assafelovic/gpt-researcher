"""The multi-agent write_md_to_pdf must call md2pdf with its 2.x keyword names."""

import asyncio
import importlib.util
import pathlib
import sys
import types
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[1]
UTILS = ROOT / "multi_agents" / "agents" / "utils"

spec = importlib.util.spec_from_file_location(
    "multi_agents_file_formats", UTILS / "file_formats.py"
)
file_formats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(file_formats)


def test_write_md_to_pdf_uses_md2pdf_2_keywords(tmp_path, monkeypatch):
    calls = []

    # First parameters of md2pdf.core.md2pdf in md2pdf 2.0.0 through 5.0.0.
    def fake_md2pdf(pdf, raw=None, md=None, css=None, base_url=None):
        calls.append({"raw": raw, "css": css})
        pathlib.Path(pdf).write_bytes(b"%PDF-")

    core = types.ModuleType("md2pdf.core")
    core.md2pdf = fake_md2pdf
    package = types.ModuleType("md2pdf")
    package.core = core
    monkeypatch.setitem(sys.modules, "md2pdf", package)
    monkeypatch.setitem(sys.modules, "md2pdf.core", core)

    text = "# Report\n\nBody."
    path = asyncio.run(file_formats.write_md_to_pdf(text, str(tmp_path)))

    assert path
    assert pathlib.Path(urllib.parse.unquote(path)).is_file()
    assert calls == [{"raw": text, "css": str(UTILS / "pdf_styles.css")}]
