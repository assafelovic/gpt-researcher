"""Every PDF test gets a time limit, so a stuck parse fails the test instead of hanging the run."""

import pytest

TIME_LIMIT_SECONDS = 60


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/pdf/" in item.nodeid.replace("\\", "/") and item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(TIME_LIMIT_SECONDS))
