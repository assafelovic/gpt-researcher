import asyncio
import hashlib
import time
from typing import List, Dict, Set, Optional, Any
from fastapi import WebSocket

from gpt_researcher import GPTResearcher
from gpt_researcher.context.compression import WrittenSectionCache
from gpt_researcher.skills.deep_research import MAX_CONTEXT_WORDS, trim_context_to_word_limit


class DetailedReport:
    def __init__(
        self,
        query: str,
        report_type: str,
        report_source: str,
        source_urls: Optional[List[str]] = None,
        document_urls: Optional[List[str]] = None,
        query_domains: Optional[List[str]] = None,
        config_path: str = None,
        tone: Any = "",
        websocket: WebSocket = None,
        subtopics: Optional[List[Dict]] = None,
        headers: Optional[Dict] = None,
        complement_source_urls: bool = False,
        mcp_configs=None,
        mcp_strategy=None,
        max_search_results=None,
        max_cost: Optional[float] = None,
    ):
        self.query = query
        self.report_type = report_type
        self.report_source = report_source
        self.source_urls = source_urls if source_urls is not None else []
        self.document_urls = document_urls if document_urls is not None else []
        self.query_domains = query_domains if query_domains is not None else []
        self.config_path = config_path
        self.tone = tone
        self.websocket = websocket
        self.subtopics = subtopics if subtopics is not None else []
        self.headers = headers or {}
        self.complement_source_urls = complement_source_urls
        self.max_search_results = max_search_results
        
        # Generate a unique research ID for this report
        self.research_id = self._generate_research_id(query)
        
        # Initialize researcher with optional MCP parameters
        gpt_researcher_params = {
            "query": self.query,
            "query_domains": self.query_domains,
            "report_type": "research_report",
            "report_source": self.report_source,
            "source_urls": self.source_urls,
            "document_urls": self.document_urls,
            "config_path": self.config_path,
            "tone": self.tone,
            "websocket": self.websocket,
            "headers": self.headers,
            "complement_source_urls": self.complement_source_urls,
            "subtopics": self.subtopics,
        }

        # Add MCP and budget parameters if provided
        if mcp_configs is not None:
            gpt_researcher_params["mcp_configs"] = mcp_configs
        if mcp_strategy is not None:
            gpt_researcher_params["mcp_strategy"] = mcp_strategy
        if max_cost is not None:
            gpt_researcher_params["max_cost"] = max_cost

        self.gpt_researcher = GPTResearcher(**gpt_researcher_params)

        # Override max_search_results_per_query if provided by user
        if max_search_results is not None:
            self.gpt_researcher.cfg.max_search_results_per_query = int(max_search_results)
        self.existing_headers: List[Dict] = []
        self.global_written_sections: List[str] = []
        self.global_urls: Set[str] = set(
            self.source_urls) if self.source_urls else set()
        # URLs whose content was actually retrieved, for the References
        # section. visited_urls also holds failed fetch attempts (it is the
        # deduplication set), so it must not double as the bibliography.
        self.retrieved_source_urls: Set[str] = set()

    def _generate_research_id(self, query: str) -> str:
        """Generate a unique research ID from query and timestamp."""
        timestamp = str(int(time.time()))
        query_hash = hashlib.md5(query.encode()).hexdigest()[:8]
        return f"detailed_{timestamp}_{query_hash}"

    async def run(self) -> str:
        await self._initial_research()
        if self._is_budget_exceeded():
            return await self.gpt_researcher.write_report()
        subtopics = await self._get_all_subtopics()
        if self._is_budget_exceeded():
            return await self.gpt_researcher.write_report()
        report_introduction = await self.gpt_researcher.write_introduction()
        _, report_body = await self._generate_subtopic_reports(subtopics)
        self.gpt_researcher.visited_urls.update(self.global_urls)
        if not report_body and self._is_budget_exceeded():
            return await self.gpt_researcher.write_report()
        report = await self._construct_detailed_report(report_introduction, report_body)
        return report

    async def _initial_research(self) -> None:
        await self.gpt_researcher.conduct_research()
        self.global_urls = self.gpt_researcher.visited_urls
        self._collect_retrieved_source_urls(self.gpt_researcher)

    def _collect_retrieved_source_urls(self, researcher: GPTResearcher) -> None:
        # research_sources only gains an entry once content is in hand:
        # scraped pages that returned content, and prefetched retriever
        # results (stored as a bare {"url": ...} dict). A URL that was
        # merely attempted and failed never lands here.
        get_sources = getattr(researcher, "get_research_sources", None)
        if not callable(get_sources):
            return
        retrieved = getattr(self, "retrieved_source_urls", None)
        if retrieved is None:
            retrieved = self.retrieved_source_urls = set()
        for page in get_sources() or []:
            if not isinstance(page, dict):
                continue
            url = page.get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                retrieved.add(url)

    async def _get_all_subtopics(self) -> List[Dict]:
        subtopics_data = await self.gpt_researcher.get_subtopics()

        all_subtopics = []
        if subtopics_data and subtopics_data.subtopics:
            for subtopic in subtopics_data.subtopics:
                all_subtopics.append({"task": subtopic.task})
        else:
            print(f"Unexpected subtopics data format: {subtopics_data}")

        return all_subtopics

    def _is_budget_exceeded(self) -> bool:
        researcher = getattr(self, "gpt_researcher", None)
        checker = getattr(researcher, "is_budget_exceeded", None)
        return bool(checker()) if callable(checker) else False

    async def _generate_subtopic_reports(self, subtopics: List[Dict]) -> tuple:
        subtopic_reports = []
        subtopics_report_body = ""

        if self._is_budget_exceeded():
            return subtopic_reports, subtopics_report_body

        # Research is independent per subtopic, but each write must see the sections written before it :-)
        tasks = [asyncio.create_task(self._research_subtopic(subtopic)) for subtopic in subtopics]
        try:
            researched = await asyncio.gather(*tasks)
        except BaseException:
            # gather can propagate an error before the other researchers finish.
            # Caller cancellation may already have started their cleanup.
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            cleanup = asyncio.gather(*tasks, return_exceptions=True)
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                # A disconnect during error handling must not cancel finalizers again.
                await cleanup
                raise
            raise

        # Each writer is a different researcher, but sees the same growing
        # collection of sections. Keep vectors local to this report and model.
        section_cache = None
        previous_model = None
        for subtopic, (subtopic_assistant, draft_section_titles) in zip(subtopics, researched):
            if self._is_budget_exceeded():
                break
            cfg = subtopic_assistant.cfg
            model = (cfg.embedding_provider, cfg.embedding_model, cfg.embedding_kwargs)
            if model != previous_model:
                section_cache = WrittenSectionCache()
                previous_model = model
            subtopic_assistant.context_manager.written_section_cache = section_cache
            try:
                result = await self._write_subtopic_report(subtopic, subtopic_assistant, draft_section_titles)
            finally:
                subtopic_assistant.context_manager.written_section_cache = None
            if result["report"]:
                subtopic_reports.append(result)
                subtopics_report_body += f"\n\n\n{result['report']}"

        if not subtopic_reports and self._is_budget_exceeded():
            # No section was written. Let the parent synthesize a single report
            # from the original context and any completed subtopic research.
            contexts = [
                researcher.get_research_context()
                for researcher in [self.gpt_researcher, *(child for child, _ in researched)]
            ]
            contexts = [data if isinstance(data, list) else [data] for data in contexts if data]
            # Each one was sized for its own prompt; share one prompt between them. :-)
            self.gpt_researcher.context = [
                item
                for data in contexts
                for item in trim_context_to_word_limit(data, MAX_CONTEXT_WORDS // len(contexts))
            ]

        return subtopic_reports, subtopics_report_body

    async def _research_subtopic(self, subtopic: Dict) -> tuple:
        current_subtopic_task = subtopic.get("task")
        subtopic_assistant = GPTResearcher(
            query=current_subtopic_task,
            query_domains=self.query_domains,
            report_type="subtopic_report",
            report_source=self.report_source,
            websocket=self.websocket,
            headers=self.headers,
            parent_query=self.query,
            subtopics=self.subtopics,
            visited_urls=self.global_urls,
            agent=self.gpt_researcher.agent,
            role=self.gpt_researcher.role,
            tone=self.tone,
            complement_source_urls=self.complement_source_urls,
            source_urls=self.source_urls,
            document_urls=self.document_urls,
            config_path=self.config_path,
            # Propagate MCP configuration so follow-up researchers can use MCP
            mcp_configs=self.gpt_researcher.mcp_configs,
            mcp_strategy=self.gpt_researcher.mcp_strategy,
            _budget_parent=self.gpt_researcher,
        )

        # Re-rank the supplied pages for each section without re-fetching them
        # or splitting the visited set shared by concurrent web searches.
        if self.source_urls:
            supplied = set(self.source_urls)
            subtopic_assistant.add_research_sources([
                page for page in self.gpt_researcher.get_research_sources()
                if page.get("url") in supplied and page.get("raw_content")
            ])

        # Propagate max_search_results override to subtopic researcher
        if self.max_search_results is not None:
            subtopic_assistant.cfg.max_search_results_per_query = int(self.max_search_results)

        await subtopic_assistant.conduct_research()
        self._collect_retrieved_source_urls(subtopic_assistant)
        if self._is_budget_exceeded():
            return subtopic_assistant, []

        draft_section_titles = await subtopic_assistant.get_draft_section_titles(current_subtopic_task)

        # get_draft_section_titles() returns the markdown split into lines. :-)
        if isinstance(draft_section_titles, (list, tuple)):
            draft_section_titles = "\n".join(str(title) for title in draft_section_titles)
        elif not isinstance(draft_section_titles, str):
            draft_section_titles = str(draft_section_titles)

        parse_draft_section_titles = self.gpt_researcher.extract_headers(draft_section_titles)
        parse_draft_section_titles_text = [header.get(
            "text", "") for header in parse_draft_section_titles]

        return subtopic_assistant, parse_draft_section_titles_text

    async def _write_subtopic_report(
        self, subtopic: Dict, subtopic_assistant: GPTResearcher, draft_section_titles: List[str]
    ) -> Dict[str, str]:
        current_subtopic_task = subtopic.get("task")
        relevant_contents = await subtopic_assistant.get_similar_written_contents_by_draft_section_titles(
            current_subtopic_task, draft_section_titles, self.global_written_sections
        )
        if self._is_budget_exceeded():
            return {"topic": subtopic, "report": ""}

        # Write subtopic report (images are pre-generated at the main research level)
        subtopic_report = await subtopic_assistant.write_report(
            existing_headers=self.existing_headers,
            relevant_written_contents=relevant_contents,
        )

        if getattr(subtopic_assistant, "_budget_parent", None) is not self.gpt_researcher:
            self.gpt_researcher.add_costs(subtopic_assistant.get_costs())
        self.global_written_sections.extend(self.gpt_researcher.extract_sections(subtopic_report))
        self.global_urls.update(subtopic_assistant.visited_urls)

        self.existing_headers.append({
            "subtopic task": current_subtopic_task,
            "headers": self.gpt_researcher.extract_headers(subtopic_report),
        })

        return {"topic": subtopic, "report": subtopic_report}

    async def _construct_detailed_report(self, introduction: str, report_body: str) -> str:
        toc = self.gpt_researcher.table_of_contents(report_body)
        conclusion = await self.gpt_researcher.write_report_conclusion(report_body)
        conclusion_with_references = self.gpt_researcher.add_references(
            conclusion, self.retrieved_source_urls)
        report = f"{introduction}\n\n{toc}\n\n{report_body}\n\n{conclusion_with_references}"
        
        # Note: Images are now pre-generated during conduct_research() and embedded during write_report()
        return report
