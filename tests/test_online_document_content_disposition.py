"""Online document downloads can advertise the filename in HTTP headers."""

import asyncio
from functools import partial

import pytest
from aiohttp import web

from gpt_researcher.document import online_document
from gpt_researcher.document.online_document import OnlineDocumentLoader


@pytest.mark.parametrize(
    ("path", "disposition", "content_type", "supported"),
    [
        ("/download", 'attachment; filename="notes.txt"', "text/plain", True),
        (
            "/download.php",
            "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.TXT",
            "application/octet-stream",
            True,
        ),
        ("/download", 'attachment; filename="../../notes.txt"', "text/plain", True),
        ("/notes.txt", 'attachment; filename="wrong.pdf"', "text/plain", True),
        ("/download", 'attachment; filename="payload.exe"', "application/octet-stream", False),
    ],
)
def test_online_document_uses_attachment_extension_when_url_has_none(
    tmp_path, monkeypatch, path, disposition, content_type, supported
):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "true")
    monkeypatch.setattr(
        online_document.tempfile,
        "NamedTemporaryFile",
        partial(online_document.tempfile.NamedTemporaryFile, dir=tmp_path),
    )

    async def run():
        async def download(request):
            return web.Response(
                body=b"Research evidence",
                content_type=content_type,
                headers={"Content-Disposition": disposition},
            )

        app = web.Application()
        app.router.add_get(path, download)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            url = f"http://127.0.0.1:{runner.addresses[0][1]}{path}"
            loader = OnlineDocumentLoader([url])
            if supported:
                docs = await loader.load()
                assert docs == [{"raw_content": "Research evidence", "url": url}]
            else:
                with pytest.raises(ValueError, match="Failed to load any documents"):
                    await loader.load()
        finally:
            await runner.cleanup()

    asyncio.run(run())
    assert not list(tmp_path.iterdir())
