from typing import TypedDict, List, Annotated
import operator


class ResearchState(TypedDict):
    task: dict
    initial_research: str
    output_constraints: dict
    evidence: List[dict]
    custom_report: str
    abstained: bool
    sections: List[str]
    research_data: List[dict]
    human_feedback: str
    plan_revision_count: int
    # Report layout
    title: str
    headers: dict
    date: str
    table_of_contents: str
    introduction: str
    conclusion: str
    sources: List[str]
    report: str
    fact_check_notes: str
    diagrams: List[str]
    fact_check_revision_count: int
