"""Regression tests: OpenAlex must honor query_domains."""

from unittest.mock import Mock, patch

from gpt_researcher.retrievers.openalex.openalex import OpenAlexSearch


def _work(title, pdf=None, landing=None, oa_landing=None, primary_pdf=None):
    return {
        "id": f"https://openalex.org/{title}",
        "title": title,
        "abstract_inverted_index": {"Abstract": [0], title: [1]},
        "best_oa_location": {"pdf_url": pdf, "landing_page_url": oa_landing},
        "primary_location": {
            "landing_page_url": landing,
            "pdf_url": primary_pdf,
        },
    }


def _payload():
    return {
        "results": [
            _work("W1", pdf="https://www.nature.com/articles/w1.pdf"),
            _work("W2", pdf="https://example.com/w2.pdf"),
            _work(
                "W3",
                pdf="https://mirror.example.org/w3.pdf",
                landing="https://www.nature.com/articles/w3",
            ),
            _work("W4", pdf="https://nature.com.evil.com/w4.pdf"),
            _work("W5", pdf="https://evilnature.com/w5.pdf"),
            _work("W6", pdf="https://media.nature.com/w6.pdf"),
        ]
    }


def _search(query_domains, max_results=10):
    response = Mock()
    response.json.return_value = _payload()
    response.raise_for_status.return_value = None
    retriever = OpenAlexSearch("query", query_domains=query_domains)
    with patch(
        "gpt_researcher.retrievers.openalex.openalex.requests.get",
        return_value=response,
    ) as mock_get:
        results = retriever.search(max_results=max_results)
    return results, mock_get


def test_query_domains_filter_results_and_widen_page():
    results, mock_get = _search(["nature.com"])
    assert [result["href"] for result in results] == [
        "https://www.nature.com/articles/w1.pdf",
        "https://www.nature.com/articles/w3",
        "https://media.nature.com/w6.pdf",
    ]
    assert mock_get.call_args.kwargs["params"]["per_page"] == 25


def test_clean_domains_normalizes_hostnames():
    assert OpenAlexSearch._clean_domains(
        [
            "https://www.Nature.com:443/articles",
            "*.example.com/path",
            "EXAMPLE.com.",
            "",
            None,
            123,
        ]
    ) == ["nature.com", "example.com"]
    assert OpenAlexSearch._clean_domains(None) == []


def test_empty_query_domains_keeps_previous_behavior():
    results, mock_get = _search([], max_results=2)
    assert [result["href"] for result in results] == [
        "https://www.nature.com/articles/w1.pdf",
        "https://example.com/w2.pdf",
    ]
    assert mock_get.call_args.kwargs["params"]["per_page"] == 2
