from datetime import datetime
import asyncio
from typing import Dict, List, Optional

from langgraph.graph import StateGraph, END

from .utils.views import print_agent_output
from .utils.llms import call_model
from .report_policy import PLAN_OUTPUT, output_constraints, research_sections
from ..memory.draft import DraftState
from . import ResearchAgent, ReviewerAgent, ReviserAgent
from .draft_review import (
    DEFAULT_MAX_DRAFT_REVISIONS,
    MaxDraftRevisionsExceededError,
    route_draft_review,
)


class EditorAgent:
    """Agent responsible for editing and managing code."""

    def __init__(self, websocket=None, stream_output=None, tone=None, headers=None,
                 mcp_configs=None, mcp_strategy=None):
        self.websocket = websocket
        self.stream_output = stream_output
        self.tone = tone
        self.headers = headers or {}
        self.mcp_configs = mcp_configs
        self.mcp_strategy = mcp_strategy

    async def plan_research(self, research_state: Dict[str, any]) -> Dict[str, any]:
        """
        Plan the research outline based on initial research and task parameters.

        :param research_state: Dictionary containing research state information
        :return: Dictionary with title, date, and planned sections
        """
        initial_research = research_state.get("initial_research")
        task = research_state.get("task")
        include_human_feedback = task.get("include_human_feedback")
        human_feedback = research_state.get("human_feedback")
        max_sections = task.get("max_sections")

        prompt = self._create_planning_prompt(
            task.get("query", ""), initial_research, include_human_feedback,
            human_feedback, max_sections)

        print_agent_output(
            "Planning an outline layout based on initial research...", agent="EDITOR")
        plan = await call_model(
            prompt=prompt,
            model=task.get("model"),
            llm_provider=task.get("llm_provider"),
            response_format="json",
        )

        return {
            "output_constraints": output_constraints(plan, task.get("query") or ""),
            "title": plan.get("title"),
            "date": plan.get("date") or datetime.now().strftime('%d/%m/%Y'),
            "sections": research_sections(plan, max_sections),
        }

    async def run_parallel_research(self, research_state: dict) -> dict:
        """
        Execute parallel research tasks for each section.

        :param research_state: Dictionary containing research state information
        :return: Dictionary with research results
        """
        workflow = self._create_workflow()
        chain = workflow.compile()

        queries = research_state.get("sections")
        title = research_state.get("title")

        self._log_parallel_research(queries)

        final_drafts = [
            chain.ainvoke(self._create_task_input(
                research_state, query, title, queries), config={"tags": ["gpt-researcher"]})
            for query in queries
        ]
        tasks = [asyncio.create_task(draft) for draft in final_drafts]
        try:
            results = await asyncio.gather(*tasks)
        except BaseException:
            # A failed review aborts the report, but gather leaves the other
            # sections running. Don't interrupt cleanup already started by a disconnect.
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            cleanup = asyncio.gather(*tasks, return_exceptions=True)
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await cleanup
                raise
            raise
        evidence = list(research_state.get("evidence", []))
        for result in results:
            evidence.extend(result.get("evidence", []))
        return {"research_data": [r["draft"] for r in results], "evidence": evidence}

    def _create_planning_prompt(self, query: str, initial_research: str, include_human_feedback: bool,
                                human_feedback: Optional[str], max_sections: int) -> List[Dict[str, str]]:
        """Create the prompt for research planning."""
        return [
            {
                "role": "system",
                "content": "You are a research editor. Your goal is to oversee the research project "
                           "from inception to completion. Your main task is to plan the article section "
                           "layout based on an initial research summary.\n ",
            },
            {
                "role": "user",
                "content": self._format_planning_instructions(query, initial_research, include_human_feedback,
                                                              human_feedback, max_sections),
            },
        ]

    def _format_planning_instructions(self, query: str, initial_research: str, include_human_feedback: bool,
                                      human_feedback: Optional[str], max_sections: int) -> str:
        """Format the instructions for research planning."""
        today = datetime.now().strftime('%d/%m/%Y')
        feedback_instruction = (
            f"Human feedback: {human_feedback}. You must plan the sections based on the human feedback."
            if include_human_feedback and human_feedback and human_feedback != 'no'
            else ''
        )

        return f"""Today's date is {today}
                   Original request: {query}
                   Research summary report: '{initial_research}'
                   {feedback_instruction}
                   \nYour task is to generate an outline of sections headers for the research project
                   based on the original request and research summary above.
                   Keep explicitly requested topics in the outline even if the initial research
                   found no evidence about them, so later research can look for that evidence.
                   You must generate a maximum of {max_sections} section headers.
                   You must focus ONLY on related research topics for subheaders and do NOT include introduction, conclusion and references.
                   {PLAN_OUTPUT}"""

    def _initialize_agents(self) -> Dict[str, any]:
        """Initialize the research, reviewer, and reviser skills."""
        return {
            "research": ResearchAgent(self.websocket, self.stream_output, self.tone, self.headers,
                                      mcp_configs=self.mcp_configs, mcp_strategy=self.mcp_strategy),
            "reviewer": ReviewerAgent(self.websocket, self.stream_output, self.headers),
            "reviser": ReviserAgent(self.websocket, self.stream_output, self.headers),
        }

    def _create_workflow(self) -> StateGraph:
        """Create the workflow for the research process."""
        agents = self._initialize_agents()
        workflow = StateGraph(DraftState)

        workflow.add_node("researcher", agents["research"].run_depth_research)
        workflow.add_node("reviewer", agents["reviewer"].run)
        workflow.add_node("reviser", agents["reviser"].run)

        workflow.set_entry_point("researcher")
        workflow.add_edge("researcher", "reviewer")
        workflow.add_edge("reviser", "reviewer")
        workflow.add_conditional_edges(
            "reviewer",
            self._route_draft_review,
            {"accept": END, "revise": "reviser"},
        )

        return workflow

    def _route_draft_review(self, draft: Dict[str, any]) -> str:
        """Route reviewer output; force-accept once the ceiling is passed.

        ``route_draft_review`` raises when max_draft_revisions is exceeded.
        Its own docstring says the edge should force-accept gracefully rather
        than hit LangGraph's recursion_limit, which is what this does.
        """
        task = draft.get("task") or {}
        max_draft_revisions = task.get(
            "max_draft_revisions", DEFAULT_MAX_DRAFT_REVISIONS)
        try:
            return route_draft_review(draft, max_draft_revisions)
        except MaxDraftRevisionsExceededError:
            return "accept"

    def _log_parallel_research(self, queries: List[str]) -> None:
        """Log the start of parallel research tasks."""
        if self.websocket and self.stream_output:
            asyncio.create_task(self.stream_output(
                "logs",
                "parallel_research",
                f"Running parallel research for the following queries: {queries}",
                self.websocket,
            ))
        else:
            print_agent_output(
                f"Running the following research tasks in parallel: {queries}...",
                agent="EDITOR",
            )

    def _create_task_input(self, research_state: Dict[str, any], query: str, title: str,
                           sections: Optional[List[str]] = None) -> Dict[str, any]:
        """Create the input for a single research task."""
        return {
            "task": research_state.get("task"),
            "topic": query,
            "title": title,
            "headers": self.headers,
            # Sections are researched in parallel, so none can see what the others
            # wrote. Naming them lets each writer leave their ground alone (#1495).
            "sibling_sections": [s for s in (sections or []) if s != query],
        }
