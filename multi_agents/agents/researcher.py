from gpt_researcher import GPTResearcher
from colorama import Fore, Style
from .report_policy import selected_evidence
from .utils.views import print_agent_output


class ResearchAgent:
    def __init__(self, websocket=None, stream_output=None, tone=None, headers=None,
                 mcp_configs=None, mcp_strategy=None):
        self.websocket = websocket
        self.stream_output = stream_output
        self.headers = headers or {}
        self.tone = tone
        self.mcp_configs = mcp_configs
        self.mcp_strategy = mcp_strategy

    async def research(self, query: str, research_report: str = "research_report",
                       parent_query: str = "", verbose=True, source="web", tone=None, headers=None,
                       existing_headers=None, evidence=None, task=None):
        task = task or {}
        # Initialize the researcher
        researcher = GPTResearcher(query=query, report_type=research_report, parent_query=parent_query,
                                   verbose=verbose, report_source=source, tone=tone, websocket=self.websocket, headers=self.headers,
                                   mcp_configs=self.mcp_configs, mcp_strategy=self.mcp_strategy,
                                   source_urls=task.get("source_urls"), document_urls=task.get("document_urls"),
                                   query_domains=task.get("query_domains"))
        if task.get("max_search_results") is not None:
            researcher.cfg.max_search_results_per_query = int(task["max_search_results"])
        # Conduct research on the given query
        context = await researcher.conduct_research()
        if evidence is not None:
            evidence.append({"topic": query, **selected_evidence(context)})
        # Write the report
        report = await researcher.write_report(existing_headers=existing_headers or [])

        return report

    async def run_subtopic_research(self, parent_query: str, subtopic: str, verbose: bool = True, source="web",
                                    headers=None, sibling_sections=None, evidence=None, task=None):
        existing_headers = [
            {"subtopic task": section, "note": "covered by another section of this report"}
            for section in (sibling_sections or [])
        ]
        try:
            report = await self.research(parent_query=parent_query, query=subtopic,
                                         research_report="subtopic_report", verbose=verbose, source=source, tone=self.tone, headers=None,
                                         existing_headers=existing_headers, evidence=evidence, task=task)
        except Exception as e:
            print(f"{Fore.RED}Error in researching topic {subtopic}: {e}{Style.RESET_ALL}")
            report = None
        return {subtopic: report}

    async def run_initial_research(self, research_state: dict):
        task = research_state.get("task")
        query = task.get("query")
        source = task.get("source", "web")

        if self.websocket and self.stream_output:
            await self.stream_output("logs", "initial_research", f"Running initial research on the following query: {query}", self.websocket)
        else:
            print_agent_output(f"Running initial research on the following query: {query}", agent="RESEARCHER")
        evidence = []
        report = await self.research(query=query, verbose=task.get("verbose"), source=source,
                                     tone=self.tone, headers=self.headers, evidence=evidence, task=task)
        return {"task": task, "initial_research": report, "evidence": evidence}

    async def run_depth_research(self, draft_state: dict):
        task = draft_state.get("task")
        topic = draft_state.get("topic")
        parent_query = task.get("query")
        source = task.get("source", "web")
        verbose = task.get("verbose")
        if self.websocket and self.stream_output:
            await self.stream_output("logs", "depth_research", f"Running in depth research on the following report topic: {topic}", self.websocket)
        else:
            print_agent_output(f"Running in depth research on the following report topic: {topic}", agent="RESEARCHER")
        evidence = []
        research_draft = await self.run_subtopic_research(parent_query=parent_query, subtopic=topic,
                                                          verbose=verbose, source=source, headers=self.headers,
                                                          evidence=evidence, task=task,
                                                          sibling_sections=draft_state.get("sibling_sections"))
        return {"draft": research_draft, "evidence": evidence}