"""Keep publication requirements and selected evidence separate from generated prose."""

import re
from urllib.parse import urlsplit


PLAN_OUTPUT = """Return JSON with title, date (today), sections (a list of research topics),
and output (an object). Extract output constraints ONLY from the original request.
For ordinary reports use output: {}. For a strict format instead of the standard
report, set custom_layout: true. If explicitly requested, include these output keys:
headings (exact ordered level-two heading names), max_words (inclusive integer;
subtract one for strict upper bounds), bullets (exact integer count), final_prefix (verbatim start
of the final sentence). Copy a requested literal no-evidence response as no_data.
Research topics are for gathering evidence, not extra headings in the answer."""


def research_sections(plan: dict, max_sections: int | None) -> list[str]:
    """Limit distinct research tasks before the plan reaches reviewers and workers."""
    sections = plan.get("sections")
    if not isinstance(sections, list):
        raise ValueError("The research plan must contain a list of sections.")
    if max_sections is not None and (type(max_sections) is not int or max_sections < 0):
        raise ValueError("max_sections must be a non-negative integer.")
    topics = dict.fromkeys(
        section.strip() for section in sections if isinstance(section, str) and section.strip()
    )
    return list(topics)[:max_sections]


def output_constraints(plan: dict, query: str) -> dict:
    """Keep only typed limits and verbatim strings from the request."""
    raw = plan.get("output")
    if not isinstance(raw, dict):
        raw = {}
    result = {}
    for key in ("max_words", "bullets"):
        value = raw.get(key)
        if type(value) is int and value > 0:
            result[key] = value
    # The planner decides whether a limit covers the whole answer; the wording only fixes its bound. :-)
    for wording, words in re.findall(
        r"\b(under|fewer than|less than|at most|no more than)\s+([1-9]\d{0,6})\s+words\b", query, re.I
    ):
        if result.get("max_words") in (int(words), int(words) - 1):
            result["max_words"] = int(words) - int(wording.lower() in {"under", "fewer than", "less than"})
            break
    headings = raw.get("headings")
    if isinstance(headings, list) and headings and all(
        isinstance(h, str) and h.strip() and h in query for h in headings
    ):
        result["headings"] = headings
    prefix = raw.get("final_prefix")
    if isinstance(prefix, str) and prefix.strip() and prefix in query:
        result["final_prefix"] = prefix
    if result or raw.get("custom_layout") is True:
        result["custom_layout"] = True
    fallback = raw.get("no_data")
    if isinstance(fallback, str) and fallback.strip() and fallback in query:
        result["no_data"] = fallback.strip()
    elif re.search(r"\bNODATA\b", query):
        result["no_data"] = "NODATA"
    return result


def layout_errors(markdown: str, output: dict) -> list[str]:
    errors = []
    if "max_words" in output and len(markdown.split()) > output["max_words"]:
        errors.append(f"Use at most {output['max_words']} words.")
    if "headings" in output:
        headings = re.findall(r"^##[ \t]+(.+?)\s*$", markdown, re.MULTILINE)
        if headings != output["headings"]:
            errors.append(f"Use exactly these level-two headings: {output['headings']}.")
    if "bullets" in output:
        count = len(re.findall(r"^[ \t]*[-*+][ \t]+", markdown, re.MULTILINE))
        if count != output["bullets"]:
            errors.append(f"Use exactly {output['bullets']} bullets.")
    if "final_prefix" in output:
        last = re.split(r"(?<=[.!?])\s+|\n+", markdown.strip())[-1]
        if not last.startswith(output["final_prefix"]):
            errors.append(f"Start the last sentence with {output['final_prefix']!r}.")
    return errors


def _trim_identifier(value: str) -> str:
    """Drop the Markdown and punctuation that follow a link, keeping balanced parentheses."""
    depth = 0
    for index, char in enumerate(value):
        depth += (char == "(") - (char == ")")
        if depth < 0:
            value = value[:index]
            break
    return value.rstrip(".,;:!?'_")


def _page_key(url: str) -> str:
    """Spell one page one way: a citation may add an anchor or change http or www."""
    parts = urlsplit(url)
    query = f"?{parts.query}" if parts.query else ""
    return f"https://{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}{query}"


def identifiers(text: str) -> set[str]:
    """Compare URLs and DOIs, including a DOI printed next to an unrelated link."""
    ids = set()
    for url in re.findall(r'https?://[^\s<>"\[\]|`*]+', text):
        url = _trim_identifier(url)
        if not re.match(r"https?://(?:dx\.)?doi\.org/10\.", url, re.I):
            try:
                ids.add(_page_key(url))
            except ValueError:
                ids.add(url)
    for doi in re.findall(r'\b10\.\d{4,9}/[^\s<>"\[\]|`*]+', text, re.I):
        ids.add(_trim_identifier(doi).lower())
    return ids


def selected_evidence(context: str | list | None) -> dict:
    """Record what reached the researcher, not attempted URLs or model-written citations."""
    chunks = context if isinstance(context, list) else [context]
    text = "\n".join(str(c) for c in chunks if c and str(c).strip())
    return {"excerpt": text, "identifiers": sorted(identifiers(text))}


def relevant_evidence(evidence: list[dict], draft: str, limit: int = 100_000) -> str:
    """Return retrieved passages, those from sources the draft cites first, within a size limit."""
    cited = identifiers(draft)
    passages = dict.fromkeys(
        passage.strip()
        for item in evidence
        for passage in re.split(r"\n(?=Source: )", item["excerpt"])
        if passage.strip()
    )
    ranked = sorted(passages, key=lambda p: not identifiers(p.split("\n", 1)[0]) & cited)
    chosen, size, omitted = [], 0, 0
    for passage in ranked:
        room = limit - size
        if room <= 0:
            omitted += 1
            continue
        if len(passage) > room:
            passage = passage[:room] + " [cut off]"
        chosen.append(passage)
        size += len(passage)
    empty = [item["topic"] for item in evidence if item.get("topic") and not item["excerpt"].strip()]
    if empty:
        chosen.append(f"Nothing was retrieved for: {'; '.join(empty)}")
    if omitted:
        chosen.append(f"[{omitted} more retrieved passages are not shown]")
    return "\n\n".join(chosen) or "None"


def supported_references(references, evidence: list[dict]) -> list[str]:
    if isinstance(references, str):
        references = [references]
    if not isinstance(references, list):
        return []
    allowed = {source for item in evidence for source in item["identifiers"]}
    return [
        ref for ref in references if isinstance(ref, str)
        and (not evidence or identifiers(ref) <= allowed)
    ]


def publication_errors(state: dict) -> list[str]:
    """Check the final copy independently of the model's verdict."""
    if state.get("abstained"):
        return []
    custom = state.get("custom_report")
    errors = layout_errors(custom, state.get("output_constraints", {})) if custom else []
    evidence = state.get("evidence")
    if evidence:
        allowed = {source for item in evidence for source in item["identifiers"]}
        parts = [state.get(key) for key in ("introduction", "table_of_contents", "conclusion")]
        for section in state.get("research_data") or []:
            parts.extend(section.values() if isinstance(section, dict) else [section])
        parts.extend(state.get("sources") or [])
        text = custom or "\n".join(str(part) for part in parts if part)
        unknown = identifiers(text) - allowed
        if unknown:
            errors.append("Remove or correct identifiers absent from retrieved evidence: "
                          + ", ".join(sorted(unknown)[:10]))
    return errors
