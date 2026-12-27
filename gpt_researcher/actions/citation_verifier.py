"""Deterministic, offline citation provenance verification for Markdown reports.

Extracts cited HTTP(S) URLs from a generated Markdown report (ignoring fenced
code blocks, inline code spans, and embedded images) and compares them against
the sources actually visited or retrieved during research.

Report text is untrusted: every scan below makes a single pass over it, and a
URL that cannot be parsed is reported as unverified instead of raising. :-)
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .markdown_processing import _reference_destination

# Common analytics/tracking query parameters that do not identify a distinct source.
_TRACKING_QUERY_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "gbraid",
        "wbraid",
        "mc_cid",
        "mc_eid",
        "msclkid",
        "igshid",
    }
)

# Indentation before the first token of each nonblank line, including block quotes.
_LINE_PREFIX_RE = re.compile(r"^[ \t>]*(?=[^ \t>\r\n])", re.MULTILINE)
# A list marker can introduce a fence but cannot close one from inside code.
_FENCE_LINE_RE = re.compile(
    r"(?:([-+*]|[0-9]{1,9}[.)])[ \t][ \t>]*)*"
    r"(?P<fence>`{3,}|~{3,})([^\n]*)"
)
# Backtick runs and link delimiters, plus the blank lines that no span or link can cross. :-)
_BACKTICKS_OR_BREAK_RE = re.compile(r"`+|\n[ \t\r]*(?=\n)")
_DELIMITER_OR_BREAK_RE = re.compile(r"\\.|[\[\]()]|\n[ \t\r]*(?=\n)")
_LINK_DESTINATION_RE = re.compile(
    r"\s*(?:<(?P<angle>https?://[^<>\n]*)>|(?P<plain>https?://\S*))\s*", re.IGNORECASE
)
_TITLE_QUOTES = {'"': '"', "'": "'", "(": ")"}
_MAX_TITLE_LENGTH = 1000

# URLs in the text between inline links and images.
_PROSE_URL_RE = re.compile(
    r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*<?(?P<definition>https?://[^\s>]+)>?"
    r"|<(?P<autolink>https?://[^\s<>]+)>"
    r"|(?P<bare>https?://[^\s<>\"']+)",
    re.MULTILINE | re.IGNORECASE,
)

# Emphasis can close right after a bare URL; GitHub's autolinks drop its markers too.
_TRAILING_PUNCT = ".,;:!?'\"`>]*_~"


@dataclass(frozen=True)
class CitationAudit:
    """Structured result of verifying a report's citations against known sources."""

    cited_urls: list[str]
    verified_urls: list[str]
    unverified_urls: list[str]
    uncited_sources: list[str]
    verification_rate: float

    def to_dict(self) -> dict[str, Any]:
        """Serialize the audit result to a plain JSON-compatible dictionary."""
        return {
            "cited_urls": list(self.cited_urls),
            "verified_urls": list(self.verified_urls),
            "unverified_urls": list(self.unverified_urls),
            "uncited_sources": list(self.uncited_sources),
            "verification_rate": self.verification_rate,
        }


def normalize_citation_url(url: str) -> str:
    """Return a canonical comparison key for an HTTP(S) URL.

    Normalizes scheme/hostname case, trailing DNS root dot, default ports
    (:80/:443), fragments, trailing slashes, analytics tracking parameters, and
    query parameter ordering without modifying meaningful path or query values.
    A malformed URL is its own key, so it only matches an identical string.
    """
    if not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw:
        return ""

    try:
        return _canonical_url(raw)
    except ValueError:
        # Bad IPv6 host, invalid port, or text that cannot be encoded. :-)
        return raw


def _canonical_url(raw: str) -> str:
    """Canonicalize ``raw``; raises ValueError when it is not a valid URL."""
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return raw

    host = parsed.hostname.lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"

    port = parsed.port
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = host
    else:
        netloc = f"{host}:{port}"

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    filtered_query.sort()

    return urlunsplit((scheme, netloc, parsed.path.rstrip("/"), urlencode(filtered_query), ""))


def _trim_bare_url(url: str) -> str:
    """Strip trailing sentence punctuation while preserving balanced parentheses."""
    end = len(url)
    unopened = url.count(")") - url.count("(")
    while end:
        if url[end - 1] == ")" and unopened > 0:
            unopened -= 1
        elif url[end - 1] not in _TRAILING_PUNCT:
            break
        end -= 1
    return url[:end]


def _is_generated_reference(line: str) -> bool:
    """Whether ``line`` is exactly what add_references() writes for some URL."""
    # The URL appears twice, plus "- [](" and ")", and "<>" around some destinations. :-)
    for extra in (len("- []()"), len("- [](<>)")):
        url = line[3 : 3 + (len(line) - extra) // 2]
        if url and line == f"- [{url}]({_reference_destination(url)})":
            return True
    return False


def _split_generated_references(report: str) -> tuple[str, str]:
    """Separate the trailing self-link list emitted by add_references()."""
    body, heading, entries = report.rpartition("\n\n\n## References\n\n")
    if heading and all(_is_generated_reference(line) for line in entries.splitlines()):
        return body, heading + entries
    return report, ""


def _blank_code(text: str) -> str:
    """Replace code blocks and code spans with spaces, keeping every offset."""
    spans: list[tuple[int, int]] = []
    fence, fence_start, list_prefix = "", 0, ""
    for prefix in _LINE_PREFIX_RE.finditer(text):
        # An unclosed fence in a list item ends with the item, before the
        # next paragraph or sibling item. Leave the newline in place.
        if list_prefix and not prefix[0].expandtabs(4).startswith(list_prefix):
            spans.append((fence_start, prefix.start() - 1))
            fence, list_prefix = "", ""
        line = _FENCE_LINE_RE.match(text, prefix.end())
        if line is None:
            continue
        list_marker, marker, rest = line.groups()
        if not fence:
            # Backticks after a backtick fence make the line a code span instead. :-)
            if marker[0] == "~" or "`" not in rest:
                fence, fence_start = marker, prefix.start()
                if list_marker:
                    # Continuation lines keep the quote markers and indent
                    # past the bullets or numbers that opened the item.
                    opening = text[fence_start : line.start("fence")].expandtabs(4)
                    list_prefix = re.sub(r"[^ >]", " ", opening)
        elif (
            not list_marker
            and marker[0] == fence[0]
            and len(marker) >= len(fence)
            and not rest.strip()
        ):
            spans.append((fence_start, line.end()))
            fence, list_prefix = "", ""
    if fence:
        spans.append((fence_start, len(text)))
    text = _blank_spans(text, spans)

    # Pair each run of backticks with the next one of the same length in its paragraph.
    runs = list(_BACKTICKS_OR_BREAK_RE.finditer(text))
    closing: list[int | None] = [None] * len(runs)
    next_run: dict[int, int] = {}
    for index in range(len(runs) - 1, -1, -1):
        if runs[index][0][0] != "`":
            next_run.clear()
            continue
        length = len(runs[index][0])
        closing[index] = next_run.get(length)
        next_run[length] = index

    spans = []
    index = 0
    while index < len(runs):
        close = closing[index]
        if close is not None:
            spans.append((runs[index].start(), runs[close].end()))
            index = close
        index += 1
    return _blank_spans(text, spans)


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    parts: list[str] = []
    cursor = 0
    for start, end in spans:
        parts += (text[cursor:start], " " * (end - start))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _match_brackets(text: str) -> dict[int, int]:
    """Map the offset of each closed ``[`` or ``(`` to that of its partner."""
    partners: dict[int, int] = {}
    brackets: list[int] = []
    parens: list[int] = []
    for match in _DELIMITER_OR_BREAK_RE.finditer(text):
        char, at = match[0][0], match.start()
        if char in "[(":
            (brackets if char == "[" else parens).append(at)
        elif char in "])":
            opened = brackets if char == "]" else parens
            if opened:
                partners[opened.pop()] = at
        elif char == "\n":
            brackets.clear()
            parens.clear()
    return partners


def _iter_inline_links(text: str) -> list[tuple[int, int, str, bool]]:
    """Find inline Markdown links/images as ``(start, end, url, is_image)``.

    ``text`` must already have its code blanked. Handles balanced parentheses
    inside URLs (e.g. Wikipedia links), optional angle-bracket destinations,
    and optional link titles.
    """
    matches: list[tuple[int, int, str, bool]] = []
    partners = _match_brackets(text)
    position = 0
    for bracket in sorted(at for at in partners if text[at] == "["):
        if bracket < position:
            continue
        paren = partners[bracket] + 1
        close = partners.get(paren)
        if close is None or text[paren] != "(":
            continue
        destination = _LINK_DESTINATION_RE.match(text, paren + 1, close)
        if destination is None:
            continue
        title = destination.end()
        if title < close and not _is_title(text, title, close):
            # Not a link: leave its URL to the prose scan and look for links after it. :-)
            position = title
            continue
        is_image = text[bracket - 1 : bracket] == "!"
        url = (destination["angle"] or destination["plain"]).strip()
        matches.append((bracket - is_image, close + 1, url, is_image))
        position = close + 1
    return matches


def _is_title(text: str, start: int, end: int) -> bool:
    """Whether ``text[start:end]`` is a quoted link title."""
    if end - start > _MAX_TITLE_LENGTH:
        return False
    title = text[start:end].rstrip()
    return len(title) > 1 and _TITLE_QUOTES.get(title[0]) == title[-1]


def extract_cited_urls(report_markdown: str) -> list[str]:
    """Extract unique HTTP(S) URLs cited in a Markdown report in order of appearance.

    Ignore fenced code blocks, inline code spans, Markdown images
    (``![alt](url)``) and the appendix generated by ``add_references()``.
    """
    if not isinstance(report_markdown, str) or not report_markdown.strip():
        return []

    found: list[str] = []
    seen: set[str] = set()

    def _add(url: str) -> None:
        cleaned = url.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    body, _ = _split_generated_references(report_markdown)
    text = _blank_code(body)

    def _add_prose_urls(start: int, end: int) -> None:
        for match in _PROSE_URL_RE.finditer(text, start, end):
            _add(match["definition"] or match["autolink"] or _trim_bare_url(match["bare"]))

    cursor = 0
    for start, end, url, is_image in _iter_inline_links(text):
        _add_prose_urls(cursor, start)
        if not is_image:
            _add(url)
        cursor = end
    _add_prose_urls(cursor, len(text))

    return found


def _collect_known_sources(
    visited_urls: Iterable[str] | None,
    research_sources: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, str]:
    """Build a mapping of ``normalized_url -> representative_original_url``."""
    known: dict[str, str] = {}

    def _register(url: Any) -> None:
        if not isinstance(url, str) or not url.strip():
            return
        norm = normalize_citation_url(url)
        if norm and norm not in known:
            known[norm] = url.strip()

    if visited_urls is not None:
        for url in visited_urls:
            _register(url)

    if research_sources is not None:
        for source in research_sources:
            if isinstance(source, Mapping):
                _register(source.get("url") or source.get("href"))

    return known


def verify_report_citations(
    report_markdown: str,
    visited_urls: Iterable[str] | None,
    research_sources: Iterable[Mapping[str, Any]] | None = None,
) -> CitationAudit:
    """Verify URLs cited in the report body against retrieved research sources.

    Args:
        report_markdown: Generated Markdown report text.
        visited_urls: Iterable of URLs visited during research.
        research_sources: Optional iterable of source metadata dicts (supporting
            ``url`` and ``href`` keys).

    Returns:
        A :class:`CitationAudit` containing verified citations, unverified
        (potentially hallucinated) citations, uncited sources, and the
        verification rate.
    """
    cited_urls = extract_cited_urls(report_markdown)
    known = _collect_known_sources(visited_urls, research_sources)

    verified_urls: list[str] = []
    unverified_urls: list[str] = []
    matched_known_keys: set[str] = set()

    for url in cited_urls:
        norm = normalize_citation_url(url)
        if norm in known:
            verified_urls.append(url)
            matched_known_keys.add(norm)
        else:
            unverified_urls.append(url)

    uncited_sources = sorted(
        original for norm, original in known.items() if norm not in matched_known_keys
    )
    verification_rate = (
        len(verified_urls) / len(cited_urls) if cited_urls else 1.0
    )

    return CitationAudit(
        cited_urls=cited_urls,
        verified_urls=verified_urls,
        unverified_urls=unverified_urls,
        uncited_sources=uncited_sources,
        verification_rate=verification_rate,
    )


def annotate_unverified_citations(
    report_markdown: str,
    visited_urls: Iterable[str] | None,
    research_sources: Iterable[Mapping[str, Any]] | None = None,
    label: str = "unverified",
) -> str:
    """Mark unverified inline links in the report body.

    Preserve code, images and the appendix generated by ``add_references()``.

    Args:
        report_markdown: Generated Markdown report text.
        visited_urls: Iterable of URLs visited during research.
        research_sources: Optional iterable of source metadata dicts.
        label: Marker text appended as `` [<label>]`` after unverified links.

    Returns:
        The annotated Markdown report string.
    """
    if not isinstance(report_markdown, str) or not report_markdown:
        return "" if report_markdown is None else str(report_markdown)

    known = _collect_known_sources(visited_urls, research_sources)
    marker = f" [{label}]"
    output_parts: list[str] = []

    body, references = _split_generated_references(report_markdown)
    cursor = 0
    for _, end, url, is_image in _iter_inline_links(_blank_code(body)):
        if is_image or normalize_citation_url(url) in known or body.startswith(marker, end):
            continue
        output_parts += (body[cursor:end], marker)
        cursor = end

    output_parts += (body[cursor:], references)
    return "".join(output_parts)
