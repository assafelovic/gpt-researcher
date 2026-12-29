import asyncio


async def gather_sections(sections):
    """Return drafts in plan order, stopping unfinished sections if one fails."""
    tasks = [asyncio.create_task(section) for section in sections]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        # A failed review aborts the report, but gather leaves the other
        # sections running. Don't interrupt cleanup already started by a disconnect.
        for task in tasks:
            if not task.done() and not task.cancelling():
                task.cancel()
        cleanup = asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await cleanup
            raise
        raise
