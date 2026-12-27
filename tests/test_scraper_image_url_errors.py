"""A malformed image URL must not discard the page's usable images."""

import importlib.util
from pathlib import Path

import pytest
from bs4 import BeautifulSoup


@pytest.fixture
def images_module():
    path = Path(__file__).resolve().parents[1] / "gpt_researcher/scraper/utils.py"
    spec = importlib.util.spec_from_file_location("image_url_helpers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "bad", ["http://[broken/image.png", "https://example.com\uff0fimage.png"]
)
@pytest.mark.parametrize("position", [0, 1, 2])
def test_bad_url_does_not_discard_valid_siblings(images_module, bad, position):
    tags = [
        '<img src="/low.png" width="800" height="500">',
        '<img src="/high.png" class="hero">',
    ]
    tags.insert(position, f'<img src="{bad}">')
    soup = BeautifulSoup("".join(tags), "html.parser")
    assert images_module.get_relevant_images(soup, "https://example.com/page") == [
        {"url": "https://example.com/high.png", "score": 4},
        {"url": "https://example.com/low.png", "score": 1},
    ]


def test_valid_images_still_obey_the_limit(images_module):
    soup = BeautifulSoup(
        "".join(f'<img src="/{i}.png">' for i in range(12)), "html.parser"
    )
    assert len(images_module.get_relevant_images(soup, "https://example.com")) == 10


def test_only_malformed_images_return_empty(images_module):
    soup = BeautifulSoup('<img src="http://[broken">', "html.parser")
    assert images_module.get_relevant_images(soup, "https://example.com") == []
