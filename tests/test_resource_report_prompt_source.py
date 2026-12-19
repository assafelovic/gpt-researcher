from gpt_researcher.prompts import PromptFamily


def test_local_resource_report_prompt_asks_for_document_names_not_urls():
    prompt = PromptFamily.generate_resource_report_prompt(
        "q", "Source: notes.txt\nTitle: \nContent: Local finding.\n", "local"
    )
    assert "source document names" in prompt
    assert "source urls" not in prompt
    assert "hyperlinked" not in prompt


def test_web_resource_report_prompt_still_asks_for_urls():
    prompt = PromptFamily.generate_resource_report_prompt(
        "q", "Source: https://example.com\nContent: Web finding.\n", "web"
    )
    assert "source urls" in prompt
    assert "hyperlinked" in prompt
