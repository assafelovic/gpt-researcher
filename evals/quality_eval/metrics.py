"""
Quality Evaluation Metrics
--------------------------
All report quality metrics in one module, grouped by what they measure:

Source Quality — is the input good?
  source_diversity()      — domain variety via ratio + Shannon entropy        ($0)
  source_authority()      — authority score; unknown domains use LLM if given  ($0 / LLM)

Writing Behavior — how was the report written?
  citation_faithfulness() — do cited-in-body sources match the References list ($0)
  subtopic_coverage()     — how thoroughly the report covers expected subtopics (LLM)

Hallucination — is the content supported?
  unsupported_claim()     — claim-level credibility (supported/inferred/unsupported) (LLM)
"""

import asyncio
import json
import math
import re
from collections import Counter
from urllib.parse import urlparse

from gpt_researcher.llm_provider.generic.base import _message_text


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_URL_IN_TEXT = re.compile(r'https?://[^\s\)\]\,\"\'<>]+')

# Characters that end a sentence or markdown emphasis right after a bare URL
# ("see https://example.com." or "**https://example.com**"). They are never
# the meaningful last character of a source URL, so strip them.
_URL_TRAILING_PUNCT = ".;:!?*"


def _extract_domains(urls: list[str]) -> set[str]:
    """Return normalised domain set from a list of URLs (strips www.)."""
    return {urlparse(u).netloc.lower().removeprefix("www.") for u in urls if u}


def _urls_in_text(text: str) -> list[str]:
    """Scan raw text for URLs, without sentence punctuation stuck to the end."""
    return [u.rstrip(_URL_TRAILING_PUNCT) for u in _URL_IN_TEXT.findall(text)]


def _extract_domains_from_text(text: str) -> set[str]:
    """Scan raw text for URLs and extract their domains."""
    return _extract_domains(_urls_in_text(text))


def _normalize_url(url: str) -> str:
    """Key a URL so trivially different spellings of one page compare equal.

    Lowercases the host, strips `www.`, the scheme, a trailing slash and the
    fragment. The query is kept, since it can select a different page.
    """
    p = urlparse(url)
    key = p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")
    return key + ("?" + p.query if p.query else "")


def _extract_urls_from_text(text: str) -> set[str]:
    """Scan raw text for URLs and return their normalised keys."""
    return {_normalize_url(u) for u in _urls_in_text(text)}


def _parse_json(text: str):
    """Parse JSON from an LLM response, tolerating markdown code fences."""
    text = text.strip()
    match = re.search(r'```(?:json)?\s*([\s\S]+?)\s*```', text)
    if match:
        text = match.group(1)
    return json.loads(text)


def _split_at_references(report: str) -> tuple[str, str]:
    """Split a report into (body, references_section).

    Both single- and multi-agent reports end with a `## References` (or
    Sources/Citations/Bibliography) section listing every source. That list is
    not evidence the body was written from those sources, so citation metrics
    should look at the body only. Returns (body, refs); refs is "" if absent.
    """
    m = re.search(r'(?im)^#+\s*(references|sources|citations|bibliography)\s*$', report)
    if m:
        return report[:m.start()], report[m.start():]
    return report, ""


# ---------------------------------------------------------------------------
# 1. Citation Faithfulness  (Writing Behavior)
# ---------------------------------------------------------------------------

def citation_faithfulness(report: str, source_urls: list[str], context=None) -> dict:
    """
    Alignment between the sources a report CLAIMS to use and the sources it
    actually cites in the prose.

        citation_faithfulness = |cited_in_body ∩ listed_in_refs| / |listed_in_refs|

      1.0  = every source in the trailing `## References` list is actually
             referenced somewhere in the body
      low  = many sources are listed as references but never cited in the prose
             (decorative / unused citations — a self-consistency failure)
      None = the report has no References section to compare against

    Sources are compared by URL, not by domain: two pages on the same site
    are two sources, so a listed page counts as cited only if that page is
    linked in the body. Domain counts are still returned for display.

    This measures the LLM's citation discipline (does it use what it claims to
    use?), NOT whether the content is correct — that is unsupported_claim's job.

    Also returns `citation_coverage` as a DESCRIPTIVE statistic (not a quality
    score): of the sources actually used in research, how many are cited in the
    body. A low coverage can simply mean the agent sensibly discarded sources,
    so it should not be read as a quality signal on its own.

    Args:
        report:      Full markdown report text.
        source_urls: URLs from researcher.get_source_urls().
        context:     Raw context from researcher.conduct_research() (str or list);
                     when provided, coverage denominator = sources that made it
                     into context (relevance-filtered).
    """
    source_domains = _extract_domains(source_urls)

    body, refs     = _split_at_references(report)
    cited_domains  = _extract_domains_from_text(body)   # in-text citations only
    listed_domains = _extract_domains_from_text(refs)   # end-of-report list only
    cited_urls     = _extract_urls_from_text(body)
    listed_urls    = _extract_urls_from_text(refs)

    # --- Faithfulness: of the listed reference URLs, how many are cited in body ---
    if listed_urls:
        listed_only_urls = sorted(listed_urls - cited_urls)
        faithfulness     = round(1 - len(listed_only_urls) / len(listed_urls), 3)
        listed_only      = sorted({u.split("/", 1)[0] for u in listed_only_urls})
    else:
        faithfulness     = None    # no references section → not applicable
        listed_only_urls = []
        listed_only      = []

    # --- Coverage (descriptive only) ---
    if context:
        context_text = context if isinstance(context, str) else json.dumps(context)
        used_domains = _extract_domains_from_text(context_text) & source_domains
    else:
        used_domains = source_domains
    covered  = cited_domains & used_domains
    coverage = round(len(covered) / len(used_domains), 3) if used_domains else None

    return {
        "citation_faithfulness": faithfulness,
        "listed_ref_domains":    len(listed_domains),
        "cited_body_domains":    len(cited_domains),
        "listed_ref_urls":       len(listed_urls),
        "listed_only_urls":      listed_only_urls,  # listed as ref but never cited in body
        "listed_only_domains":   listed_only,       # domains of listed_only_urls
        "citation_coverage":     coverage,       # descriptive, NOT a quality score
        "uncited_used_domains":  sorted(used_domains - cited_domains),
    }


# ---------------------------------------------------------------------------
# 2. Source Diversity
# ---------------------------------------------------------------------------

def source_diversity(source_urls: list[str]) -> dict:
    """
    Domain variety measured by ratio and Shannon entropy.

    diversity_ratio = unique domains / total sources  (0–1)
    domain_entropy  = Shannon entropy over domain distribution
                      (higher = more evenly spread, no single domain dominates)
    """
    if not source_urls:
        return {
            "total_sources":   0,
            "unique_domains":  0,
            "diversity_ratio": 0.0,
            "domain_entropy":  0.0,
            "top_domains":     [],
        }

    domains = [urlparse(u).netloc.lower().removeprefix("www.") for u in source_urls if u]
    counts  = Counter(domains)
    total   = len(domains)
    unique  = len(counts)

    entropy = -sum((c / total) * math.log2(c / total) for c in counts.values())

    # diversity_ratio = unique_domains / total_sources
    # Shannon Entropy = -sum((c/total) * log2(c/total) for c in counts.values())
    return {
        "total_sources":   total,
        "unique_domains":  unique,
        "diversity_ratio": round(unique / total, 3),
        "domain_entropy":  round(entropy, 3),
        "top_domains":     counts.most_common(3),
    }


# ---------------------------------------------------------------------------
# 3. Source Authority
# ---------------------------------------------------------------------------

_HIGH_AUTHORITY_DOMAINS = {
    "nature.com", "science.org", "cell.com", "thelancet.com",
    "nejm.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov",
    "arxiv.org", "scholar.google.com", "jstor.org", "ssrn.com",
    "plos.org", "biorxiv.org", "medrxiv.org",
    "who.int", "un.org", "imf.org", "worldbank.org",
    "oecd.org", "wto.org", "europa.eu",
    "britannica.com",
}

_MAJOR_NEWS_DOMAINS = {
    "bbc.com", "bbc.co.uk", "reuters.com", "apnews.com",
    "nytimes.com", "theguardian.com", "washingtonpost.com",
    "wsj.com", "economist.com", "ft.com", "bloomberg.com",
    "npr.org", "pbs.org", "aljazeera.com",
}

_LLM_AUTHORITY_PROMPT = """
You are a research source evaluator.

Rate the authority of each domain below as a research source on a scale of 0.0 to 1.0.
Consider whether it is a known academic journal, government body, established news outlet,
professional organization, or specialized expert source.

Domains:
{domains}

Return ONLY a JSON array in this exact format, one entry per domain:
[{{"domain": "example.com", "score": 0.7, "reason": "established tech news outlet"}}]
""".strip()


def _score_domain(domain: str):
    """High-confidence rule match only.

    Returns (score, tier) for domains we can score reliably by rule
    (.gov, .edu, known academic/news whitelists, wikipedia), or None to
    signal the domain should be deferred to the LLM.

    NOTE: .com / .org are intentionally NOT scored here. Many high-authority
    sources live on .com/.org (e.g. sciencedirect.com, bmj.com, cureus.com),
    so a blanket ".com → 0.5" rule misclassifies them as low-authority and,
    critically, prevents them from ever reaching the LLM scorer. We defer all
    such domains to the LLM instead (batched, so cost stays at ~1 call/query).
    """
    d = domain.lower().removeprefix("www.")
    if d.endswith(".gov"):           return 1.0, "government"
    if d.endswith(".edu"):           return 0.9, "academic-edu"
    if d in _HIGH_AUTHORITY_DOMAINS: return 0.9, "high-authority"
    if d in _MAJOR_NEWS_DOMAINS:     return 0.8, "major-news"
    if "wikipedia.org" in d:         return 0.75, "wikipedia"
    return None   # defer .com / .org / everything else to the LLM


def _fallback_score(domain: str) -> tuple[float, str]:
    """Rule-only score for deferred domains when no grader_model is available."""
    d = domain.lower().removeprefix("www.")
    if d.endswith(".org"): return 0.65, "nonprofit-org"
    if d.endswith(".com"): return 0.5,  "commercial"
    return 0.4, "unknown"


async def _llm_score_domains(domains: list[str], grader_model) -> list[dict]:
    prompt = _LLM_AUTHORITY_PROMPT.format(
        domains="\n".join(f"- {d}" for d in domains)
    )
    try:
        resp    = await grader_model.ainvoke(prompt)
        results = _parse_json(_message_text(resp))
        if not isinstance(results, list):
            raise ValueError("Expected a list of authority scores")
    except Exception:
        return [{"domain": d, "score": 0.4, "tier": "unknown"} for d in domains]

    scores = []
    for row in results:
        if not isinstance(row, dict) or not isinstance(row.get("domain"), str):
            continue
        value = row.get("score")
        if isinstance(value, bool):
            continue
        try:
            score = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if 0.0 <= score <= 1.0:
            scores.append({"domain": row["domain"], "score": score, "tier": f"llm:{row.get('reason', '')}"})
    return scores


async def source_authority(source_urls: list[str], grader_model=None) -> dict:
    """
    Average authority score per source domain (0.0–1.0).

    High-confidence rule tiers: .gov=1.0, .edu=0.9, known academic/news=0.8-0.9,
    wikipedia=0.75. Everything else (.com, .org, unknown TLDs) is deferred to a
    single batched LLM call when grader_model is provided — this is what lets
    sources like sciencedirect.com or bmj.com be recognised as high-authority.
    Without a grader_model, deferred domains fall back to .org=0.65 / .com=0.5 / 0.4.
    """
    if not source_urls:
        return {"avg_authority_score": 0.0, "breakdown": []}

    domains = [urlparse(u).netloc.lower().removeprefix("www.") for u in source_urls if u]

    breakdown = []
    deferred  = []
    for domain in domains:
        match = _score_domain(domain)
        if match is not None:
            score, tier = match
            breakdown.append({"domain": domain, "score": score, "tier": tier})
        else:
            deferred.append(domain)

    if deferred:
        score_map = {}
        if grader_model:
            # Batch-score unique deferred domains in a single LLM call.
            scored    = await _llm_score_domains(sorted(set(deferred)), grader_model)
            score_map = {s["domain"]: s for s in scored}
        for domain in deferred:
            entry = score_map.get(domain)
            if entry is None:
                fb_score, fb_tier = _fallback_score(domain)
                entry = {"domain": domain, "score": fb_score, "tier": fb_tier}
            breakdown.append(dict(entry))

    if not breakdown:
        return {"avg_authority_score": 0.0, "breakdown": []}

    avg = sum(b["score"] for b in breakdown) / len(breakdown)

    return {
        "avg_authority_score": round(avg, 3),
        "breakdown": sorted(breakdown, key=lambda x: -x["score"]),
    }


# ---------------------------------------------------------------------------
# 4. Subtopic Coverage
# ---------------------------------------------------------------------------

_SUBTOPICS_PROMPT = """
You are a research quality evaluator.

List the key subtopics that a comprehensive research report on the following
question must cover to be considered thorough.

Guidelines for choosing how many subtopics to list:
- Narrow or specific questions (e.g. a single fact, date, or person): 2-3 subtopics
- Moderate questions (e.g. a process, event, or comparison): 4-5 subtopics
- Broad or complex questions (e.g. a trend, field, or multi-factor topic): 6-7 subtopics

Return ONLY a JSON array of short subtopic strings (3-6 words each).
Do not include any explanation or extra text.

Question: {query}
""".strip()

_COVERAGE_ONE_PROMPT = """
You are a research quality evaluator.

Decide whether the single subtopic below is clearly and substantively addressed
in the research report (not merely mentioned in passing).

Subtopic: {subtopic}

Report:
{report}

Return ONLY a JSON object: {{"covered": true}} or {{"covered": false}}.
""".strip()


async def _check_one_subtopic(subtopic: str, report: str, grader_model) -> bool | None:
    """Judge a single subtopic's coverage independently (no batch effects)."""
    try:
        resp   = await grader_model.ainvoke(
            _COVERAGE_ONE_PROMPT.format(subtopic=subtopic, report=report[:12000]))
        result = _parse_json(_message_text(resp))
    except Exception:
        return None
    covered = result.get("covered") if isinstance(result, dict) else None
    return covered if isinstance(covered, bool) else None


async def subtopic_coverage(query: str, report: str, grader_model, subtopics=None) -> dict:
    """
    LLM-judged coverage of expected subtopics (~2 calls, ~$0.02/query).

    Step 1: generate expected subtopics for the query (adaptive count).
    Step 2: check which subtopics the report covers.

    `subtopics`: optional pre-generated subtopic list. When provided, step 1 is
    skipped and coverage is judged against these exact subtopics — this fixes the
    subtopic set across calls (e.g. for perturbation testing, so coverage isn't
    confounded by re-generation drift).
    """
    if subtopics is None:
        try:
            resp1     = await grader_model.ainvoke(_SUBTOPICS_PROMPT.format(query=query))
            subtopics = _parse_json(_message_text(resp1))
        except Exception:
            return {
                "expected_subtopics":     [],
                "covered":                [],
                "missing":                [],
                "subtopic_coverage_rate": None,
                "error":                  "Failed to parse subtopics from LLM",
            }

    # Judge each subtopic INDEPENDENTLY (one call each, concurrent) so a
    # subtopic's verdict isn't swayed by the others in the same batch.
    flags   = await asyncio.gather(
        *(_check_one_subtopic(s, report, grader_model) for s in subtopics)
    )
    covered = [s for s, ok in zip(subtopics, flags) if ok is True]
    missing = [s for s, ok in zip(subtopics, flags) if ok is False]

    unjudged = [s for s, ok in zip(subtopics, flags) if ok is None]
    if unjudged:
        return {
            "expected_subtopics": subtopics,
            "covered": covered,
            "missing": missing,
            "unjudged": unjudged,
            "subtopic_coverage_rate": None,
            "error": f"No boolean coverage verdict for {len(unjudged)} subtopic(s)",
        }

    total = len(subtopics)
    return {
        "expected_subtopics":     subtopics,
        "covered":                covered,
        "missing":                missing,
        "subtopic_coverage_rate": round(len(covered) / total, 3) if total else 0.0,
    }


# ---------------------------------------------------------------------------
# 5. Unsupported Claim Rate
# ---------------------------------------------------------------------------

_EXTRACT_CLAIMS_PROMPT = """
You are a fact-checking assistant.

Extract specific, verifiable factual claims from the research report below.
Focus on concrete statements: dates, numbers, names, causal relationships, statistics.
Exclude: opinions, vague generalisations, hedged statements, and section summaries.

Guidelines for how many claims to extract:
- Short or narrow reports: 3-5 claims
- Typical research reports: 6-8 claims
- Long or multi-topic reports: up to 10 claims

Report (first 3000 characters):
{report}

Return ONLY a JSON array of claim strings. No explanation or extra text.
""".strip()

_VERIFY_CLAIMS_PROMPT = """
You are a fact-checking assistant.

For each claim below, assign a credibility score (0.0–1.0) based on
how well the source context supports it.

Scoring rules:

score = 1.0  →  "supported"
  The context directly and explicitly states the claim.
  This is the ONLY valid score for claims containing specific data:
  numbers, percentages, dates, statistics, version numbers, or named figures.

score = 0.3–0.9  →  "inferred"
  The claim is a reasonable synthesis drawn from multiple parts of the context,
  but no single source states it explicitly.
  Only applicable to conceptual or summary statements — NEVER to data claims.
  Score higher when more authoritative sources (3+) support the inference (→ 0.75–0.9).
  Score lower when only 1–2 commercial sources loosely imply it (→ 0.3–0.5).

score = 0.0  →  "unsupported"
  No traceable basis in context, contradicted, or specific data not found in context.

Important: do not use your own knowledge — only use the provided context.
Any claim with a specific number, date, or statistic not in the context → score 0.0.

Claims:
{claims}

Source context (first 4000 characters):
{context}

Return ONLY a JSON array, one object per claim:
[
  {{"claim": "...", "category": "supported",   "score": 1.0,  "reason": "..."}},
  {{"claim": "...", "category": "inferred",    "score": 0.75, "reason": "..."}},
  {{"claim": "...", "category": "unsupported", "score": 0.0,  "reason": "..."}}
]
""".strip()


async def _verify_one_claim(claim: str, context_text: str, grader_model) -> dict:
    """Score a single claim independently against the context (no batch effects)."""
    try:
        resp   = await grader_model.ainvoke(
            _VERIFY_CLAIMS_PROMPT.format(
                claims=json.dumps([claim], ensure_ascii=False),
                context=context_text[:4000],
            )
        )
        result = _parse_json(_message_text(resp))
        if isinstance(result, list) and len(result) == 1:
            result = result[0]
        if isinstance(result, dict):
            raw_score = result.get("score")
            category = result.get("category")
            if not isinstance(raw_score, bool) and category in ("supported", "inferred", "unsupported"):
                score = float(raw_score)
                if 0.0 <= score <= 1.0:
                    return {**result, "score": score}
    except Exception:
        pass
    return {"claim": claim, "category": "unsupported", "score": 0.0,
            "reason": "verification failed"}


async def unsupported_claim(report: str, context, grader_model, claims=None) -> dict:
    """
    Claim-level credibility scoring (~2 calls, ~$0.02/query).

    Step 1: extract 3-10 specific verifiable claims from the report.
    Step 2: score each claim as supported (1.0), inferred (0.3-0.9), or unsupported (0.0).

    Data claims (numbers/dates/stats) are strictly supported or unsupported — never inferred.
    Returns avg_claim_score (overall credibility), unsupported_claim_rate (hard failures only),
    inferred_claim_rate (synthesis proportion), and per-claim breakdown.

    `claims`: optional pre-extracted claim list. When provided, the extraction
    step is skipped and these exact claims are scored — this fixes the claim set
    across calls (e.g. for perturbation testing, so scoring isn't confounded by
    re-extraction drift).
    """
    context_text = context if isinstance(context, str) else json.dumps(context)

    if claims is None:
        try:
            resp1  = await grader_model.ainvoke(_EXTRACT_CLAIMS_PROMPT.format(report=report[:12000]))
            claims = _parse_json(_message_text(resp1))
        except Exception as e:
            return {
                "total_claims": 0, "avg_claim_score": None,
                "unsupported_claim_rate": None, "inferred_claim_rate": None,
                "breakdown": [], "error": f"Claim extraction failed: {e}",
            }

    if not claims:
        return {
            "total_claims": 0, "avg_claim_score": 0.0,
            "unsupported_claim_rate": 0.0, "inferred_claim_rate": 0.0,
            "breakdown": [],
        }

    # Score each claim INDEPENDENTLY (one LLM call per claim, run concurrently).
    # Batch scoring let a corrupted/absurd claim shift the model's judgement of
    # unrelated claims in the same batch — so a claim's score depended on its
    # batch-mates. Independent scoring makes each claim's score self-contained.
    scored_claims = await asyncio.gather(
        *(_verify_one_claim(c, context_text, grader_model) for c in claims)
    )

    supported_l   = [c for c in scored_claims if c.get("category") == "supported"]
    inferred_l    = [c for c in scored_claims if c.get("category") == "inferred"]
    unsupported_l = [c for c in scored_claims if c.get("category") == "unsupported"]

    total     = len(scored_claims)
    avg_score = round(sum(float(c.get("score", 0.0)) for c in scored_claims) / total, 3) if total else 0.0

    return {
        "total_claims":           total,
        "supported_count":        len(supported_l),
        "inferred_count":         len(inferred_l),
        "unsupported_count":      len(unsupported_l),
        "avg_claim_score":        avg_score,
        "unsupported_claim_rate": round(len(unsupported_l) / total, 3) if total else 0.0,
        "inferred_claim_rate":    round(len(inferred_l)    / total, 3) if total else 0.0,
        "breakdown": [
            {
                "claim":    c.get("claim"),
                "category": c.get("category"),
                "score":    float(c.get("score", 0.0)),
                "reason":   c.get("reason", ""),
            }
            for c in scored_claims
        ],
    }


# ---------------------------------------------------------------------------
# Orchestration  (shared by run_eval.py and benchmark.py)
# ---------------------------------------------------------------------------

def skipped(reason: str) -> dict:
    """Sentinel returned when a metric can't run, so one failure doesn't abort."""
    return {"status": "skipped", "reason": reason}


def is_skipped(value) -> bool:
    return isinstance(value, dict) and value.get("status") == "skipped"


async def evaluate_report(
    report: str,
    sources: list,
    context,
    query: str,
    grader_model,
    *,
    run_subtopic: bool = True,
    run_unsupported: bool = True,
) -> dict:
    """Backwards-compatible dict view over the standardized `suite.evaluate()`.

    Returns `{metric_name: breakdown-dict | skipped-sentinel}`, plus `None` for
    metrics gated off by the flags — the shape run_eval/benchmark already expect.
    New code should prefer `suite.evaluate()`, which returns typed `MetricResult`
    objects carrying group / score / concept-alignment metadata.
    """
    # Local import breaks the metrics.py <-> suite.py import cycle.
    from evals.quality_eval.suite import evaluate as _suite_evaluate, default_metrics
    from evals.quality_eval.base import EvalSample

    sample  = EvalSample(query=query, report=report, sources=sources, context=context)
    results = await _suite_evaluate(
        sample, default_metrics(run_subtopic, run_unsupported), grader_model)

    out = {r.name: (skipped(r.reason) if r.skipped else r.breakdown) for r in results}
    out.setdefault("subtopic_coverage", None)     # None when gated off by flag
    out.setdefault("unsupported_claim", None)
    return out
