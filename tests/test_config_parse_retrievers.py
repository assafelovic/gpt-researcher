"""Unit tests for Config.parse_retrievers and RETRIEVER config parsing."""

import json

import pytest

from gpt_researcher.config.config import Config
from gpt_researcher.config.variables.default import DEFAULT_CONFIG


@pytest.fixture(autouse=True)
def clear_config_environment(monkeypatch):
    for key in DEFAULT_CONFIG:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("CONFIG_PATH", raising=False)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("exa", ["exa"]),
        ("exa,", ["exa"]),
        (",exa", ["exa"]),
        (" , exa , ", ["exa"]),
        ("exa, , duckduckgo", ["exa", "duckduckgo"]),
        ("exa,,duckduckgo,", ["exa", "duckduckgo"]),
        ("  tavily , , exa , ", ["tavily", "exa"]),
    ],
)
def test_parse_retrievers_strips_and_drops_empty_segments(raw, expected):
    assert Config().parse_retrievers(raw) == expected


@pytest.mark.parametrize("raw", ["exa,", ",exa", "exa, , duckduckgo"])
def test_config_env_retriever_drops_empty_segments_without_fallback(
    monkeypatch, capsys, raw
):
    monkeypatch.setenv("RETRIEVER", raw)
    cfg = Config()
    captured = capsys.readouterr()

    expected = [part.strip() for part in raw.split(",") if part.strip()]
    assert cfg.retrievers == expected
    assert "Defaulting to 'tavily' retriever" not in captured.out


def test_config_file_retriever_trailing_comma(tmp_path):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"RETRIEVER": "exa,"}), encoding="utf-8")

    cfg = Config(str(config_file))
    assert cfg.retrievers == ["exa"]


@pytest.mark.parametrize("raw", ["", "   ", ",", " , "])
def test_parse_retrievers_rejects_empty_or_whitespace_only(raw):
    with pytest.raises(ValueError, match="No valid retriever"):
        Config().parse_retrievers(raw)


@pytest.mark.parametrize("raw", ["", "   ", ",", " , "])
def test_config_env_empty_or_whitespace_falls_back_to_tavily_with_warning(
    monkeypatch, capsys, raw
):
    monkeypatch.setenv("RETRIEVER", raw)
    cfg = Config()
    captured = capsys.readouterr()

    assert cfg.retrievers == ["tavily"]
    assert "Warning:" in captured.out
    assert "Defaulting to 'tavily' retriever." in captured.out


@pytest.mark.parametrize(
    "raw",
    [
        "nonexistent",
        "nonexistent,",
        "exa, nonexistent",
        "exa, , nonexistent,",
    ],
)
def test_parse_retrievers_rejects_invalid_retrievers(raw):
    with pytest.raises(
        ValueError, match=r"Invalid retriever\(s\) found: nonexistent\."
    ):
        Config().parse_retrievers(raw)


def test_config_env_invalid_retriever_falls_back_to_tavily_with_warning(
    monkeypatch, capsys
):
    monkeypatch.setenv("RETRIEVER", "exa, nonexistent")
    cfg = Config()
    captured = capsys.readouterr()

    assert cfg.retrievers == ["tavily"]
    assert "Invalid retriever(s) found: nonexistent." in captured.out
    assert "Defaulting to 'tavily' retriever." in captured.out
