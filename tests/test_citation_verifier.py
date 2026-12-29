"""Offline unit tests for post-report citation provenance verification."""

import random
import time
from types import SimpleNamespace

import pytest

from gpt_researcher import GPTResearcher
from gpt_researcher.actions import (
    CitationAudit,
    add_references,
    annotate_unverified_citations,
    extract_cited_urls,
    verify_report_citations,
)
from gpt_researcher.actions.citation_verifier import normalize_citation_url

_SITE_A = "https://example.com"
_SITE_B = "https://example.org"


def test_extract_cited_urls_handles_inline_reference_autolink_and_bare():
    report = (
        "# Findings\n\n"
        f'See [Docs]({_SITE_A}/overview "Overview") and '
        f"[Guide]({_SITE_B}/wiki/Topic_(overview)).\n"
        f"Angle link: [Spec](<{_SITE_B}/spec/v1>).\n"
        f"Autolink: <{_SITE_B}/auto>.\n"
        f"Bare link in prose: {_SITE_B}/bare-page.\n"
        "Also referenced via [ref1].\n\n"
        f"[ref1]: {_SITE_B}/reference-style\n"
    )

    urls = extract_cited_urls(report)

    assert urls == [
        f"{_SITE_A}/overview",
        f"{_SITE_B}/wiki/Topic_(overview)",
        f"{_SITE_B}/spec/v1",
        f"{_SITE_B}/auto",
        f"{_SITE_B}/bare-page",
        f"{_SITE_B}/reference-style",
    ]


@pytest.mark.parametrize(
    "path, title",
    [("scan-12)", ' "Report"'), ("(scan-12", " 'Report'"), ("scan)(12", " (Report)")],
)
def test_parentheses_in_angle_destinations_are_part_of_the_url(path, title):
    url = f"{_SITE_A}/{path}"
    link = f"[Scan](<{url}>{title})"
    image = f"![Chart](<{_SITE_B}/{path}>)"
    report = f"{image} See {link}."

    assert extract_cited_urls(report) == [url]
    assert annotate_unverified_citations(report, set()) == f"{image} See {link} [unverified]."
    assert annotate_unverified_citations(report, {url}) == report


def test_escaped_label_leaves_the_image_and_citation_in_prose():
    url = f"{_SITE_A}/good"
    image = f"![Chart]({_SITE_B}/chart)"
    link = f"[Study]({_SITE_B}/study)"
    report = rf'\[A](<{url}> "See {image} {link}")'

    assert extract_cited_urls(report) == [url, f"{_SITE_B}/study"]
    assert annotate_unverified_citations(report, {url}) == report.replace(link, f"{link} [unverified]")


def test_overlong_title_does_not_turn_an_image_into_a_citation():
    url = f"{_SITE_A}/good"
    report = f'[A](<{url}> "{"x" * 1000} ![Chart]({_SITE_B}/chart)")'
    assert extract_cited_urls(report) == [url]


def test_extract_cited_urls_preserves_first_appearance_across_link_formats():
    first = f"{_SITE_B}/first"
    second = f"{_SITE_B}/second"
    report = (
        f"{first} then [B]({second}) and <{first}>.\n"
        f"[ref]: <{_SITE_B}/third>\n"
        f"<{_SITE_B}/fourth> and [A]({first})."
    )

    assert extract_cited_urls(report) == [
        first,
        second,
        f"{_SITE_B}/third",
        f"{_SITE_B}/fourth",
    ]


def test_generated_references_do_not_count_as_body_citations():
    invented = f"{_SITE_B}/invented"
    body = f"A claim [with a made-up source]({invented})."
    visited = {f"{_SITE_A}/a", f"{_SITE_A}/b", f"{_SITE_A}/c"}
    report = add_references(body, visited)

    audit = verify_report_citations(body, visited)
    assert audit.cited_urls == audit.unverified_urls == [invented]
    assert audit.verified_urls == []
    assert audit.verification_rate == 0.0
    assert audit.uncited_sources == sorted(visited)
    assert verify_report_citations(report, visited) == audit
    assert extract_cited_urls(report) == [invented]


def test_generated_references_preserve_real_body_citations_and_are_not_annotated():
    cited = f"{_SITE_A}/wiki/Topic_(overview)"
    unused = f"{_SITE_B}/unused"
    body = f"See [Topic]({cited})."
    report = add_references(body, {cited, unused})

    audit = verify_report_citations(report, {cited, unused})
    assert audit.verified_urls == [cited]
    assert audit.uncited_sources == [unused]
    assert annotate_unverified_citations(report, set()) == add_references(
        f"See [Topic]({cited}) [unverified].", {cited, unused}
    )


def test_references_heading_alone_does_not_hide_authored_links():
    report = f"Notes\n\n\n## References\n\n- [Paper]({_SITE_B}/paper)\n"

    assert extract_cited_urls(report) == [f"{_SITE_B}/paper"]


def test_extract_cited_urls_ignores_code_blocks_inline_code_and_images():
    bt3 = "`" * 3
    tilde3 = "~" * 3
    bang = "!"
    report = (
        f"Real citation: [Paper]({_SITE_B}/paper/101).\n"
        f"Embedded chart: {bang}[Chart]({_SITE_A}/chart.png).\n"
        f"Inline code: `{_SITE_A}/inline-ignored` and ``[x]({_SITE_A}/span-ignored)``.\n\n"
        f"{bt3}python\n"
        f'url = "{_SITE_A}/fenced-ignored"\n'
        f"{bt3}\n\n"
        f"{tilde3}markdown\n"
        f"[Sample]({_SITE_A}/tilde-ignored)\n"
        f"{tilde3}\n"
    )

    assert extract_cited_urls(report) == [f"{_SITE_B}/paper/101"]


def test_normalize_citation_url_equivalence_and_distinction():
    trk1 = "utm_" + "source=search"
    trk2 = "gcl" + "id=123"
    a = normalize_citation_url(f"{_SITE_A.upper()}:443/Article/?b=2&{trk1}&a=1#sec")
    b = normalize_citation_url(f"{_SITE_A}/Article?a=1&b=2&{trk2}")
    c = normalize_citation_url(f"{_SITE_A}/Article?a=1&b=3")

    assert a == b
    assert a != c
    plain_http = _SITE_A.replace("https://", "http://")
    assert normalize_citation_url(f"{plain_http}:80/") == plain_http
    assert normalize_citation_url(f"{_SITE_A}.:443/path/") == f"{_SITE_A}/path"


def test_verify_report_citations_identifies_verified_unverified_and_uncited():
    trk = "utm_" + "campaign=q4"
    cited_doc = f"{_SITE_A.upper()}/docs/?{trk}#intro"
    report = (
        f"Confirmed claim ([Docs]({cited_doc})).\n"
        f"Unverified claim ([Other]({_SITE_B}/missing)).\n"
        f"Source-dict claim ([API]({_SITE_A}/v2)).\n"
    )
    visited = {
        f"{_SITE_A}/docs",
        f"{_SITE_A}/unused-report",
    }
    sources = [
        {"url": f"{_SITE_A}/v2/", "title": "API"},
        {"href": f"{_SITE_A}/unused-paper"},
    ]

    audit = verify_report_citations(report, visited, research_sources=sources)

    assert isinstance(audit, CitationAudit)
    assert audit.verified_urls == [cited_doc, f"{_SITE_A}/v2"]
    assert audit.unverified_urls == [f"{_SITE_B}/missing"]
    assert audit.uncited_sources == [
        f"{_SITE_A}/unused-paper",
        f"{_SITE_A}/unused-report",
    ]
    assert audit.verification_rate == pytest.approx(2 / 3)
    assert audit.to_dict()["unverified_urls"] == [f"{_SITE_B}/missing"]


def test_verify_report_citations_handles_empty_and_malformed_inputs():
    audit_empty = verify_report_citations("", None, None)
    assert audit_empty.cited_urls == []
    assert audit_empty.verified_urls == []
    assert audit_empty.unverified_urls == []
    assert audit_empty.uncited_sources == []
    assert audit_empty.verification_rate == 1.0

    audit_none = verify_report_citations(
        None, [None, "", f"{_SITE_A}/valid"], [123, {}]
    )
    assert audit_none.cited_urls == []
    assert audit_none.uncited_sources == [f"{_SITE_A}/valid"]
    assert audit_none.verification_rate == 1.0


def test_annotate_unverified_citations_marks_only_unverified_prose_links_idempotently():
    bt3 = "`" * 3
    bang = "!"
    good = f"{_SITE_A}/good"
    other = f"{_SITE_B}/other"
    report = (
        f"Verified [Good]({good}) and unverified [Other]({other}). "
        f"Image {bang}[Img]({other}.png). "
        f"Code `[Other]({other})`.\n"
        f"{bt3}\n[Other]({other})\n{bt3}\n"
    )
    visited = {f"{good}/"}

    annotated = annotate_unverified_citations(report, visited)
    assert f"[Good]({good}) and" in annotated
    assert f"[Other]({other}) [unverified]." in annotated
    assert f"{bang}[Img]({other}.png)." in annotated
    assert f"`[Other]({other})`." in annotated
    assert f"{bt3}\n[Other]({other})\n{bt3}" in annotated

    # Applying a second time must not double-annotate.
    assert annotate_unverified_citations(annotated, visited) == annotated


_FAKE = f"{_SITE_B}/invented"


@pytest.mark.parametrize(
    "url",
    [
        "http://[bad",
        "http://[::1",
        "https://example.com:99999999/x",
        "https://example.com:port/x",
        "https://example.com/?q=\ud800",
        "http://a\u2100b.example/",
    ],
)
def test_malformed_urls_are_unverified_and_never_raise(url):
    for report in (f"See [x]({url}).", f"See {url}", f"See <{url}>", f"[x]: {url}"):
        audit = verify_report_citations(report, {f"{_SITE_A}/x"})
        assert audit.verified_urls == []
        assert audit.unverified_urls == [url]
    assert annotate_unverified_citations(f"[x]({url})", {f"{_SITE_A}/x"}) == f"[x]({url}) [unverified]"
    # The same text among the sources is still an exact match. :-)
    assert verify_report_citations(f"[x]({url})", {url}).verified_urls == [url]


_LINK = f"[a]({_SITE_A}/x"


@pytest.mark.parametrize(
    "unit,tail",
    [
        ("[", ""), ("![", ""), ("[a](", ""), (f"{_LINK} ", ""), (f"{_LINK}) ", ""), (f'{_LINK} "', '")' * 9),
        (f"[a](<{_SITE_A}", ""), ("`", ""), ("``` ~~~\n", ""), (")", ""), ("\\", ""), ("\n", ""), ("\n\t", ""),
        (f"[a](<{_SITE_A}> (", ""),
        ("[", "]" * 100_000), (_LINK, " junk" + ")" * 10_000), ("\n\n\n## References\n\n- [", "]("),
    ],
    ids=repr,
)
def test_hostile_report_is_scanned_in_linear_time(unit, tail):
    # Quadratic scanning takes minutes at this size; a single pass takes milliseconds. :-)
    report = f"{_SITE_A}/" + unit * (200_000 // len(unit)) + tail
    started = time.perf_counter()
    verify_report_citations(report, {_SITE_A})
    annotate_unverified_citations(report, set())
    assert time.perf_counter() - started < 5


def test_random_markup_never_raises_or_changes_the_report():
    pieces = [
        "[", "]", "(", ")", "![", "](", "`", "```", "~~~", "\n", "\n\n", " ", "\\", "<", ">", '"', "text",
        "http://[", _FAKE, f"[a]({_FAKE})", f"[b]({_SITE_A}/good)", "[r]: ", "\n\n\n## References\n\n", "\u2028", "\r\n",
    ]
    rng = random.Random(2375)
    for _ in range(3000):
        report = "".join(rng.choices(pieces, k=rng.randint(1, 30)))
        audit = verify_report_citations(report, {f"{_SITE_A}/good"})
        assert sorted(audit.verified_urls + audit.unverified_urls) == sorted(audit.cited_urls)
        annotated = annotate_unverified_citations(report, {f"{_SITE_A}/good"})
        assert annotated.replace(" [unverified]", "") == report
        assert annotate_unverified_citations(annotated, {f"{_SITE_A}/good"}) == annotated


@pytest.mark.parametrize(
    "report",
    [
        f"A stray ` here.\n\nClaim [x]({_FAKE}).\n\nAnother ` there.",
        f"[a]({_SITE_A}/good and then [x]({_FAKE}) in the same sentence)",
        f"[a](<{_SITE_A}/good) and then [x]({_FAKE})",
        f"[a](<{_SITE_A}/good) and then [x]({_FAKE}) > 3",
        f"[a](<{_SITE_A}/good) and then [x]({_FAKE}) > (other text)",
        f"[a]({_SITE_A}/good\n\nClaim [x]({_FAKE}).\n\nClosing )",
        f"An open [ bracket.\n\nClaim [x]({_FAKE}).\n\n](https://example.com/good)",
        f"[`run()`]({_FAKE})",
        f"[![chart]({_SITE_A}/chart.png)]({_FAKE})",
    ],
)
def test_broken_or_nested_markup_does_not_hide_a_citation(report):
    known = {f"{_SITE_A}/good"}
    assert verify_report_citations(report, known).unverified_urls == [_FAKE]
    assert f"({_FAKE}) [unverified]" in annotate_unverified_citations(report, known)


def test_fenced_code_in_a_list_item_is_ignored():
    fence = "`" * 3
    report = f"1. Run it:\n\n    {fence}\n    curl {_FAKE}\n\n    curl {_FAKE}\n    {fence}\n\nDone."
    assert extract_cited_urls(report) == []


def test_generated_references_with_unusual_urls_are_still_recognised():
    unusual = {f"{_SITE_A}/wiki/A_(b", f"{_SITE_A}/a)b", f"{_SITE_A}/a b", f"{_SITE_A}/x](y", f"{_SITE_A}/ok"}
    report = add_references(f"Claim [x]({_FAKE}).", unusual)
    audit = verify_report_citations(report, unusual)
    assert audit.cited_urls == [_FAKE]
    assert audit.uncited_sources == sorted(unusual)


def test_delimited_urls_keep_their_final_punctuation():
    url = f"{_SITE_A}/wiki/Yahoo!"
    assert extract_cited_urls(f"<{url}>") == [url]
    assert extract_cited_urls(f"Read {_SITE_A}/page!") == [f"{_SITE_A}/page"]


@pytest.mark.parametrize(
    "line",
    [
        "*Source: {url}*",
        "*Source: Annual review ({url})*",
        "**{url}**.",
        "_{url}_",
        "~~{url}~~",
    ],
)
def test_emphasis_around_a_bare_url_is_not_part_of_it(line):
    url = f"{_SITE_A}/wiki/Topic_(overview)"

    audit = verify_report_citations(line.format(url=url), [url])

    assert audit.verified_urls == [url]
    assert audit.unverified_urls == []


async def test_reports_are_not_audited_or_annotated_unless_asked(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("citations were checked without being asked")

    monkeypatch.setattr("gpt_researcher.agent.verify_report_citations", unexpected)
    monkeypatch.setattr("gpt_researcher.actions.citation_verifier.extract_cited_urls", unexpected)
    monkeypatch.setattr("gpt_researcher.actions.citation_verifier._iter_inline_links", unexpected)
    report = f"Claim [x]({_FAKE})."

    async def write(**kwargs):
        return report

    researcher = GPTResearcher("query", verbose=False)
    researcher.report_generator = SimpleNamespace(write_report=write)
    assert await researcher.write_report() == report
    assert researcher.get_costs() == 0


def test_researcher_verify_citations_uses_visited_urls_and_research_sources():
    researcher = GPTResearcher.__new__(GPTResearcher)
    researcher.visited_urls = {f"{_SITE_A}/visited"}
    researcher.research_sources = [{"url": f"{_SITE_A}/from-source"}]

    report = (
        f"Point A [A]({_SITE_A}/visited#top), "
        f"Point B [B]({_SITE_A}/from-source), "
        f"Point C [C]({_SITE_A}/not-visited)."
    )

    audit = researcher.verify_citations(report)

    assert audit.verified_urls == [
        f"{_SITE_A}/visited#top",
        f"{_SITE_A}/from-source",
    ]
    assert audit.unverified_urls == [f"{_SITE_A}/not-visited"]
    assert audit.uncited_sources == []
    assert audit.verification_rate == pytest.approx(2 / 3)
