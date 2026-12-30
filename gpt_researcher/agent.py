"""GPT Researcher agent module.

This module provides the main GPTResearcher class that orchestrates
autonomous research and report generation using LLMs and web search.
"""

import asyncio
import json
import math
import os
import re
from collections.abc import Callable
from typing import Any, Optional

from .actions import (
    CitationAudit,
    add_references,
    choose_agent,
    extract_headers,
    extract_sections,
    get_retrievers,
    get_search_results,
    stream_output,
    table_of_contents,
    verify_report_citations,
)
from .config import Config
from .llm_provider import GenericLLMProvider
from .memory import Memory
from .observability import ResearchObserver, emit_research_event
from .prompts import get_prompt_family
from .skills.browser import BrowserManager
from .skills.context_manager import ContextManager
from .skills.curator import SourceCurator
from .skills.deep_research import DeepResearchSkill
from .skills.image_generator import ImageGenerator
from .skills.researcher import ResearchConductor
from .skills.vision_analyzer import VisionAnalyzer
from .skills.writer import ReportGenerator
from .utils.enum import ReportSource, ReportType, Tone
from .utils.llm import create_chat_completion
from .utils.research_cache import ResearchCache
from .vector_store import VectorStoreWrapper

# Strong references so fire-and-forget log tasks aren't garbage-collected mid-flight.
_PENDING_LOG_TASKS: set[asyncio.Task] = set()


def _count_embedded_images(report: str, available_images: list) -> int:
    """Count pre-generated images actually embedded in ``report``.

    The model is only *asked* to embed the available images; it may use
    some, none, or (when generation is skipped for lack of context) the
    report may contain no images at all. Reporting ``len(available_images)``
    therefore overstates what was embedded. Count an available image only
    when its URL appears as a Markdown image (``![alt](url)``, optionally
    with a title or angle-bracketed URL) or an HTML ``<img src="url">``,
    so a bare mention/link of the URL does not count.
    """
    if not report or not available_images:
        return 0

    def is_embedded(url: str) -> bool:
        target = re.escape(url)
        return bool(
            re.search(rf"!\[[^\]]*\]\(\s*(?:<{target}>|{target})(?:\s+[\"'][^\n]*?)?\s*\)", report)
            or re.search(rf"<img\b[^>]*\bsrc\s*=\s*[\"']{target}[\"']", report, re.IGNORECASE)
        )

    return sum(
        1 for img in available_images
        if isinstance(img, dict) and img.get("url") and is_embedded(img["url"])
    )


class GPTResearcher:
    """Main GPT Researcher agent class.

    This class orchestrates the entire research process including
    web searching, content scraping, context management, and
    report generation using LLMs.

    Attributes:
        query: The research query or question.
        report_type: Type of report to generate.
        cfg: Configuration object.
        context: Accumulated research context.
        research_costs: Total accumulated API costs.
        step_costs: Per-step cost breakdown dictionary.
    """

    _budget_parent: Optional["GPTResearcher"] = None

    def __init__(
        self,
        query: str,
        report_type: str = ReportType.ResearchReport.value,
        report_format: str = "markdown",
        report_source: str = ReportSource.Web.value,
        tone: Tone = Tone.Objective,
        source_urls: list[str] | None = None,
        document_urls: list[str] | None = None,
        complement_source_urls: bool = False,
        query_domains: list[str] | None = None,
        documents=None,
        vector_store=None,
        vector_store_filter=None,
        config_path=None,
        websocket=None,
        agent=None,
        role=None,
        parent_query: str = "",
        subtopics: list | None = None,
        visited_urls: set | None = None,
        verbose: bool = True,
        context=None,
        headers: dict | None = None,
        max_subtopics: int | None = None,
        log_handler=None,
        prompt_family: str | None = None,
        mcp_configs: list[dict] | None = None,
        mcp_max_iterations: int | None = None,
        mcp_strategy: str | None = None,
        research_observer: ResearchObserver | Callable[..., Any] | None = None,
        **kwargs
    ):
        """
        Initialize a GPT Researcher instance.
        
        Args:
            query (str): The research query or question.
            report_type (str): Type of report to generate.
            report_format (str): Format of the report (markdown, pdf, etc).
            report_source (str): Source of information for the report (web, local, etc).
            tone (Tone): Tone of the report.
            source_urls (list[str], optional): List of specific URLs to use as sources.
            document_urls (list[str], optional): List of document URLs to use as sources.
            complement_source_urls (bool): Whether to complement source URLs with web search.
            query_domains (list[str], optional): List of domains to restrict search to.
            documents: Document objects for LangChain integration.
            vector_store: Vector store for document retrieval.
            vector_store_filter: Filter for vector store queries.
            config_path: Path to configuration file.
            websocket: WebSocket for streaming output.
            agent: Pre-defined agent type.
            role: Pre-defined agent role.
            parent_query: Parent query for subtopic reports.
            subtopics: List of subtopics to research.
            visited_urls: Set of already visited URLs.
            verbose (bool): Whether to output verbose logs.
            context: Pre-loaded research context.
            headers (dict, optional): Additional headers for requests and configuration.
            max_subtopics (int, optional): Maximum number of subtopics to
                generate for a detailed report. Applied to this instance's
                config, which is what the subtopic prompt reads. Defaults to
                the MAX_SUBTOPICS config value.
            log_handler: Handler for logging events.
            prompt_family: Family of prompts to use.
            mcp_configs (list[dict], optional): List of MCP server configurations.
                Each dictionary can contain:
                - name (str): Name of the MCP server
                - command (str): Command to start the server
                - args (list[str]): Arguments for the server command
                - tool_name (str): Specific tool to use on the MCP server
                - env (dict): Environment variables for the server
                - connection_url (str): URL for WebSocket or HTTP connection
                - connection_type (str): Connection type (stdio, websocket, http)
                - connection_token (str): Authentication token for remote connections
                
                Example:
                ```python
                mcp_configs=[{
                    "command": "python",
                    "args": ["my_mcp_server.py"],
                    "name": "search"
                }]
                ```
            mcp_strategy (str, optional): MCP execution strategy. Options:
                - "fast" (default): Run MCP once with original query for best performance
                - "deep": Run MCP for all sub-queries for maximum thoroughness  
                - "disabled": Skip MCP entirely, use only web retrievers
            research_observer: Optional callable or object with an ``on_event``
                method. Observer failures never interrupt research.
            max_cost (float, optional): Optional maximum USD cost budget for
                this research run. Overrides ``MAX_RESEARCH_COST`` in config
                when provided. When reached, remaining sub-queries, recursive
                deep-research branches, and optional pre-generated images are
                skipped, and the report is written from what was already found.
                Defaults to ``None`` (unlimited).
        """
        self.kwargs = kwargs
        self.query = query
        self.report_type = report_type
        self.cfg = Config(config_path)
        self.cfg.set_verbose(verbose)
        self.report_source = report_source if report_source else getattr(self.cfg, 'report_source', None)
        self.report_format = report_format
        # construct_subtopics() renders its prompt from cfg.max_subtopics, so the
        # per-instance argument has to override the config value here; storing it
        # on the researcher alone meant the documented option was never applied.
        if max_subtopics is not None:
            self.cfg.max_subtopics = max_subtopics
        # temperature is a config value, not an LLM-call kwarg: leaving it in
        # self.kwargs forwards it into calls that already pass temperature=
        # explicitly (agent selection, planner fallback, report generation),
        # raising "got multiple values for keyword argument 'temperature'".
        if "temperature" in self.kwargs:
            self.cfg.temperature = self.kwargs.pop("temperature")
        self.max_subtopics = getattr(self.cfg, "max_subtopics", max_subtopics)
        self.tone = tone if isinstance(tone, Tone) else Tone.Objective
        self.source_urls = source_urls
        self.document_urls = document_urls
        self.complement_source_urls = complement_source_urls
        self.query_domains = query_domains or []
        self.research_sources = []  # The list of scraped sources including title, content and images
        self.research_images = []  # The list of selected research images
        self.documents = documents
        # An empty vector store can be falsy (e.g. Chroma defines __len__
        # by document count), so test for None rather than truthiness;
        # otherwise a supplied-but-empty store is silently discarded.
        self.vector_store = (
            VectorStoreWrapper(vector_store) if vector_store is not None else None
        )
        self.vector_store_filter = vector_store_filter
        self.websocket = websocket
        self.agent = agent
        self.role = role
        self.parent_query = parent_query
        self.subtopics = subtopics or []
        self.visited_urls = visited_urls if visited_urls is not None else set()
        self.verbose = verbose
        self.context = context or []
        self.headers = headers or {}
        self.research_costs = 0.0
        self.step_costs: dict[str, float] = {}
        self._current_step: str = "general"
        # Pop max_cost from kwargs so it is accepted as a keyword option without
        # shifting existing positional parameters or leaking into LLM kwargs.
        max_cost = self.kwargs.pop("max_cost", None)
        parent = self.kwargs.pop("_budget_parent", None)
        if getattr(parent, "max_cost", None) is not None:
            self._budget_parent = parent
            self.max_cost = parent.max_cost
        else:
            self.max_cost = self._resolve_max_cost(max_cost)
        self._budget_exceeded_notified: bool = False
        self.log_handler = log_handler
        self.research_observer = research_observer
        # Opt-in cross-run cache of search results and scraped pages; None
        # unless RESEARCH_CACHE_DIR is set.
        self.research_cache: ResearchCache | None = ResearchCache.from_config(self.cfg)
        self.prompt_family = get_prompt_family(prompt_family or self.cfg.prompt_family, self.cfg)
        
        # Process MCP configurations if provided
        self.mcp_configs = mcp_configs
        if mcp_configs:
            self._process_mcp_configs(mcp_configs)
        
        self.retrievers = get_retrievers(self.headers, self.cfg)
        # Built on first use: with the Jev or no-op context filter a standard
        # research run never needs an embedding model, or its credentials.
        self._memory = None
        
        # Set default encoding to utf-8
        self.encoding = kwargs.get('encoding', 'utf-8')
        self.kwargs.pop('encoding', None)  # Remove encoding from kwargs to avoid passing it to LLM calls

        # Initialize components
        self.research_conductor: ResearchConductor = ResearchConductor(self)
        self.report_generator: ReportGenerator = ReportGenerator(self)
        self.context_manager: ContextManager = ContextManager(self)
        self.scraper_manager: BrowserManager = BrowserManager(self)
        self.source_curator: SourceCurator = SourceCurator(self)
        self.deep_researcher: Optional[DeepResearchSkill] = None
        if report_type == ReportType.DeepResearch.value:
            self.deep_researcher = DeepResearchSkill(self)

        # Initialize image generator (optional - only if configured)
        self.image_generator: Optional[ImageGenerator] = ImageGenerator(self)
        self.available_images: list = []  # Pre-generated images ready for embedding

        # Initialize vision analyzer (optional - VLM understanding of scraped images)
        self.vision_analyzer: VisionAnalyzer = VisionAnalyzer(self)
        self._research_id: str = ""  # Unique ID for this research session

        # Handle MCP strategy configuration with backwards compatibility
        self.mcp_strategy = self._resolve_mcp_strategy(mcp_strategy, mcp_max_iterations)
    
    def _generate_research_id(self) -> str:
        """Generate a unique research ID for this session.
        
        Returns:
            A unique string identifier for this research session.
        """
        if not self._research_id:
            import hashlib
            import time
            import uuid
            # Create unique ID from query + timestamp + random component.
            # Query + timestamp alone collides for concurrent sessions with
            # the same query that read the same clock value, making them
            # share e.g. the image output directory.
            unique_str = f"{self.query}_{time.time()}_{uuid.uuid4().hex}"
            self._research_id = f"research_{hashlib.md5(unique_str.encode()).hexdigest()[:12]}"
        return self._research_id

    def _resolve_mcp_strategy(self, mcp_strategy: str | None, mcp_max_iterations: int | None) -> str:
        """
        Resolve MCP strategy from various sources with backwards compatibility.
        
        Priority:
        1. Parameter mcp_strategy (new approach)
        2. Parameter mcp_max_iterations (backwards compatibility)  
        3. Config MCP_STRATEGY
        4. Default "fast"
        
        Args:
            mcp_strategy: New strategy parameter
            mcp_max_iterations: Legacy parameter for backwards compatibility
            
        Returns:
            str: Resolved strategy ("fast", "deep", or "disabled")
        """
        # Priority 1: Use mcp_strategy parameter if provided
        if mcp_strategy is not None:
            # Support new strategy names
            if mcp_strategy in ["fast", "deep", "disabled"]:
                return mcp_strategy
            # Support old strategy names for backwards compatibility
            elif mcp_strategy == "optimized":
                import logging
                logging.getLogger(__name__).warning("mcp_strategy 'optimized' is deprecated, use 'fast' instead")
                return "fast"
            elif mcp_strategy == "comprehensive":
                import logging
                logging.getLogger(__name__).warning("mcp_strategy 'comprehensive' is deprecated, use 'deep' instead")
                return "deep"
            else:
                import logging
                logging.getLogger(__name__).warning(f"Invalid mcp_strategy '{mcp_strategy}', defaulting to 'fast'")
                return "fast"
        
        # Priority 2: Convert mcp_max_iterations for backwards compatibility
        if mcp_max_iterations is not None:
            import logging
            logging.getLogger(__name__).warning("mcp_max_iterations is deprecated, use mcp_strategy instead")
            
            if mcp_max_iterations == 0:
                return "disabled"
            elif mcp_max_iterations == 1:
                return "fast"
            elif mcp_max_iterations == -1:
                return "deep"
            else:
                # Treat any other number as fast mode
                return "fast"
        
        # Priority 3: Use config setting
        if hasattr(self.cfg, 'mcp_strategy'):
            config_strategy = self.cfg.mcp_strategy
            # Support new strategy names
            if config_strategy in ["fast", "deep", "disabled"]:
                return config_strategy
            # Support old strategy names for backwards compatibility
            elif config_strategy == "optimized":
                return "fast"
            elif config_strategy == "comprehensive":
                return "deep"
            
        # Priority 4: Default to fast
        return "fast"

    @property
    def memory(self) -> Memory:
        if self._memory is None:
            self._memory = Memory(
                self.cfg.embedding_provider, self.cfg.embedding_model, **self.cfg.embedding_kwargs
            )
        return self._memory

    @memory.setter
    def memory(self, value: Memory) -> None:
        self._memory = value

    def _process_mcp_configs(self, mcp_configs: list[dict]) -> None:
        """
        Process MCP configurations from a list of configuration dictionaries.

        Adds the MCP retriever to the active retriever list by modifying
        self.cfg.retrievers directly.  Deliberately avoids touching os.environ
        so that concurrent or subsequent requests are not affected by this
        session's MCP settings (fixes issue #1676 – process-level env pollution).

        Args:
            mcp_configs (list[dict]): List of MCP server configuration dictionaries.
        """
        # Add MCP to retrievers via cfg (not os.environ) to avoid env pollution.
        if hasattr(self.cfg, 'retrievers') and self.cfg.retrievers:
            current_retrievers = (
                list(self.cfg.retrievers)
                if isinstance(self.cfg.retrievers, list)
                else [r.strip() for r in str(self.cfg.retrievers).split(",") if r.strip()]
            )
            if "mcp" not in current_retrievers:
                current_retrievers.append("mcp")
                self.cfg.retrievers = current_retrievers
        else:
            self.cfg.retrievers = ["mcp"]

        # Store the mcp_configs for use by the MCP retriever
        self.mcp_configs = mcp_configs

    async def _log_event(self, event_type: str, **kwargs):
        """Helper method to handle logging events"""
        if self.log_handler:
            try:
                if event_type == "tool":
                    await self.log_handler.on_tool_start(kwargs.get('tool_name', ''), **kwargs)
                elif event_type == "action":
                    await self.log_handler.on_agent_action(kwargs.get('action', ''), **kwargs)
                elif event_type == "research":
                    await self.log_handler.on_research_step(kwargs.get('step', ''), kwargs.get('details', {}))

                # Add direct logging as backup
                import logging
                research_logger = logging.getLogger('research')
                research_logger.info(f"{event_type}: {json.dumps(kwargs, default=str)}")

            except Exception as e:
                import logging
                logging.getLogger('research').error(f"Error in _log_event: {e}", exc_info=True)

    async def emit_research_event(self, event: str, **fields: Any) -> None:
        """Emit an optional structured lifecycle event."""
        await emit_research_event(self.research_observer, event, **fields)

    async def conduct_research(self, on_progress=None):
        """Conduct the research process.

        This method orchestrates the main research workflow including
        agent selection, web searching, and context gathering.

        Args:
            on_progress: Optional callback for progress updates during deep research.

        Returns:
            The accumulated research context.
        """
        await self._log_event("research", step="start", details={
            "query": self.query,
            "report_type": self.report_type,
            "agent": self.agent,
            "role": self.role
        })

        if self.is_budget_exceeded():
            return self.context

        if not (self.agent and self.role):
            self._current_step = "agent_selection"
            await self._log_event("action", action="choose_agent")
            # Filter out encoding parameter as it's not supported by LLM APIs
            # filtered_kwargs = {k: v for k, v in self.kwargs.items() if k != 'encoding'}
            self.agent, self.role = await choose_agent(
                query=self.query,
                cfg=self.cfg,
                parent_query=self.parent_query,
                cost_callback=self.add_costs,
                research_budget_exceeded=self.is_budget_exceeded,
                headers=self.headers,
                prompt_family=self.prompt_family,
                **self.kwargs,
                # **filtered_kwargs
            )
            await self._log_event("action", action="agent_selected", details={
                "agent": self.agent,
                "role": self.role
            })

        # Handle deep research separately, after the role its report is written with is set
        if self.report_type == ReportType.DeepResearch.value and self.deep_researcher:
            self._current_step = "deep_research"
            return await self._handle_deep_research(on_progress)

        await self._log_event("research", step="conducting_research", details={
            "agent": self.agent,
            "role": self.role
        })
        self._current_step = "research"
        self.context = await self.research_conductor.conduct_research()

        await self._log_event("research", step="research_completed", details={
            "context_length": len(self.context)
        })
        
        # Pre-generate images if enabled (happens BEFORE report writing for better UX)
        self.available_images = []
        if self.image_generator and self.image_generator.is_enabled() and not self.is_budget_exceeded():
            await self._log_event("research", step="planning_images")
            # Convert context list to string for analysis
            context_str = "\n\n".join(self.context) if isinstance(self.context, list) else str(self.context)
            self.available_images = await self.image_generator.plan_and_generate_images(
                context=context_str,
                query=self.query,
                research_id=self._generate_research_id(),
            )
            await self._log_event("research", step="images_pre_generated", details={
                "images_count": len(self.available_images)
            })
        
        return self.context

    async def _handle_deep_research(self, on_progress=None):
        """Handle deep research execution and logging.

        Args:
            on_progress: Optional callback for progress updates.

        Returns:
            The accumulated research context from deep research.
        """
        # Log deep research configuration
        await self._log_event("research", step="deep_research_initialize", details={
            "type": "deep_research",
            "breadth": self.deep_researcher.breadth,
            "depth": self.deep_researcher.depth,
            "concurrency": self.deep_researcher.concurrency_limit
        })

        # Log deep research start
        await self._log_event("research", step="deep_research_start", details={
            "query": self.query,
            "breadth": self.deep_researcher.breadth,
            "depth": self.deep_researcher.depth,
            "concurrency": self.deep_researcher.concurrency_limit
        })

        # Run deep research and get context
        self.context = await self.deep_researcher.run(on_progress=on_progress)

        # Get total research costs
        total_costs = self.get_costs()

        # Log deep research completion with costs
        await self._log_event("research", step="deep_research_complete", details={
            "context_length": len(self.context),
            "visited_urls": len(self.visited_urls),
            "total_costs": total_costs
        })

        # Log final cost update
        await self._log_event("research", step="cost_update", details={
            "cost": total_costs,
            "total_cost": total_costs,
            "research_type": "deep_research"
        })

        # Return the research context
        return self.context

    async def write_report(
        self,
        existing_headers: list = [],
        relevant_written_contents: list = [],
        ext_context=None,
        custom_prompt="",
    ) -> str:
        """Write the research report.

        Args:
            existing_headers: List of existing headers to avoid duplication.
            relevant_written_contents: List of previously written content for context.
            ext_context: External context to use instead of internal context.
            custom_prompt: Custom prompt to guide report generation.

        Returns:
            The generated report as a string.
        """
        # Use pre-generated images if available (generated during conduct_research)

        self._current_step = "report_writing"
        await self._log_event("research", step="writing_report", details={
            "existing_headers": existing_headers,
            "context_source": "external" if ext_context else "internal",
            "available_images_count": len(self.available_images),
        })

        # Generate report with available images embedded
        report = await self.report_generator.write_report(
            existing_headers=existing_headers,
            relevant_written_contents=relevant_written_contents,
            ext_context=ext_context or self.context,
            custom_prompt=custom_prompt,
            available_images=self.available_images,  # Pass pre-generated images
        )

        await self._log_event("research", step="report_completed", details={
            "report_length": len(report),
            "images_embedded": _count_embedded_images(report, self.available_images),
        })
        return report

    async def write_report_conclusion(self, report_body: str) -> str:
        """Write the conclusion section of the report.

        Args:
            report_body: The main body of the report to conclude.

        Returns:
            The generated conclusion text.
        """
        await self._log_event("research", step="writing_conclusion")
        conclusion = await self.report_generator.write_report_conclusion(report_body)
        await self._log_event("research", step="conclusion_completed")
        return conclusion

    async def write_introduction(self) -> str:
        """Write the introduction section of the report.

        Returns:
            The generated introduction text.
        """
        await self._log_event("research", step="writing_introduction")
        intro = await self.report_generator.write_introduction()
        await self._log_event("research", step="introduction_completed")
        return intro

    async def quick_search(
        self,
        query: str,
        query_domains: list[str] = None,
        aggregated_summary: bool = False,
        all_retrievers: bool = False,
    ) -> list[Any] | str:
        """Perform a quick search without full research workflow.

        Args:
            query: The search query.
            query_domains: Optional list of domains to restrict search to.
            aggregated_summary: Whether to return an aggregated summary of the search results.
            all_retrievers: If True, query every configured retriever concurrently and
                merge the results (de-duplicated by URL). Defaults to False, which uses
                only the primary retriever for backward compatibility.

        Returns:
            List of search results or a synthesized summary string.
        """
        if all_retrievers and len(self.retrievers) > 1:
            search_results = await self._search_all_retrievers(query, query_domains)
        else:
            search_results = await get_search_results(
                query, self.retrievers[0], query_domains=query_domains, researcher=self
            )

        if not aggregated_summary:
            return search_results

        # Format results for summary. Search retrievers return records keyed
        # by "href" (URL) and "body" (content); fall back to the alternate
        # keys so callers that pass pre-normalized records still work.
        context = ""
        for i, result in enumerate(search_results, 1):
            title = result.get("title", "")
            body = result.get("body") or result.get("content", "")
            url = result.get("href") or result.get("url", "")
            context += f"[{i}] {title}: {body} ({url})\n\n"

        prompt = self.prompt_family.generate_quick_summary_prompt(query, context)

        summary = await create_chat_completion(
            model=self.cfg.smart_llm_model,
            messages=[{"role": "user", "content": prompt}],
            llm_provider=self.cfg.smart_llm_provider,
            max_tokens=self.cfg.smart_token_limit,
            llm_kwargs=self.cfg.llm_kwargs,
            cost_callback=self.add_costs
        )

        return summary

    async def _search_all_retrievers(
        self, query: str, query_domains: list[str] = None
    ) -> list[dict[str, Any]]:
        """Query every configured retriever concurrently and merge the results.

        Results are de-duplicated by URL (checking both ``url`` and ``href`` keys,
        which different retrievers use). Retrievers that raise are skipped so a
        single failing provider does not abort the whole search.

        Args:
            query: The search query.
            query_domains: Optional list of domains to restrict search to.

        Returns:
            A merged, de-duplicated list of search results.
        """
        tasks = [
            get_search_results(query, retriever, query_domains=query_domains, researcher=self)
            for retriever in self.retrievers
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        merged: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for result in results:
            if isinstance(result, Exception) or not result:
                continue
            for item in result:
                url = item.get("url") or item.get("href") or ""
                if url and url in seen_urls:
                    continue
                if url:
                    seen_urls.add(url)
                merged.append(item)
        return merged

    async def get_subtopics(self):
        """Generate subtopics for the research query.

        Returns:
            List of generated subtopics.
        """
        return await self.report_generator.get_subtopics()

    async def get_draft_section_titles(self, current_subtopic: str) -> list[str]:
        """Generate draft section titles for a subtopic.

        Args:
            current_subtopic: The subtopic to generate sections for.

        Returns:
            List of section title strings.
        """
        return await self.report_generator.get_draft_section_titles(current_subtopic)

    async def get_similar_written_contents_by_draft_section_titles(
        self,
        current_subtopic: str,
        draft_section_titles: list[str],
        written_contents: list[dict],
        max_results: int = 10
    ) -> list[str]:
        """Find similar previously written contents based on section titles.

        Args:
            current_subtopic: The current subtopic being written.
            draft_section_titles: List of draft section titles.
            written_contents: Previously written content to search through.
            max_results: Maximum number of results to return.

        Returns:
            List of similar content strings.
        """
        return await self.context_manager.get_similar_written_contents_by_draft_section_titles(
            current_subtopic,
            draft_section_titles,
            written_contents,
            max_results
        )

    # Utility methods
    def get_research_images(self, top_k: int = 10) -> list[dict[str, Any]]:
        """Get the top research images collected during research.

        Args:
            top_k: Maximum number of images to return.

        Returns:
            List of image dictionaries.
        """
        return self.research_images[:top_k]

    def add_research_images(self, images: list[dict[str, Any]]) -> None:
        """Add images to the research image collection.

        Args:
            images: List of image dictionaries to add.
        """
        self.research_images.extend(images)

    def get_research_sources(self) -> list[dict[str, Any]]:
        """Get all research sources collected during research.

        Returns:
            List of source dictionaries containing title, content, and images.
        """
        return self.research_sources

    def add_research_sources(self, sources: list[dict[str, Any]]) -> None:
        """Add sources to the research source collection.

        Args:
            sources: List of source dictionaries to add.
        """
        self.research_sources.extend(sources)

    def add_references(self, report_markdown: str, visited_urls: set) -> str:
        """Add reference section to a markdown report.

        Args:
            report_markdown: The markdown report text.
            visited_urls: Set of URLs to include as references.

        Returns:
            The report with references appended.
        """
        return add_references(report_markdown, visited_urls)

    def verify_citations(self, report_markdown: str) -> CitationAudit:
        """Verify URLs cited in ``report_markdown`` against visited and collected sources.

        Args:
            report_markdown: The markdown report text to audit.

        Returns:
            A :class:`CitationAudit` detailing verified, unverified, and uncited URLs.
        """
        return verify_report_citations(
            report_markdown,
            getattr(self, "visited_urls", None),
            getattr(self, "research_sources", None),
        )

    def extract_headers(self, markdown_text: str) -> list[dict]:
        """Extract headers from markdown text.

        Args:
            markdown_text: The markdown text to parse.

        Returns:
            List of header dictionaries.
        """
        return extract_headers(markdown_text)

    def extract_sections(self, markdown_text: str) -> list[dict]:
        """Extract sections from markdown text.

        Args:
            markdown_text: The markdown text to parse.

        Returns:
            List of section dictionaries.
        """
        return extract_sections(markdown_text)

    def table_of_contents(self, markdown_text: str) -> str:
        """Generate a table of contents for markdown text.

        Args:
            markdown_text: The markdown text to generate TOC for.

        Returns:
            The table of contents as markdown string.
        """
        return table_of_contents(markdown_text)

    def get_source_urls(self) -> list:
        """Get all visited source URLs.

        Returns:
            List of visited URL strings.
        """
        return list(self.visited_urls)

    def get_research_context(self) -> list:
        """Get the accumulated research context.

        Returns:
            List of context items collected during research.
        """
        return self.context

    def _resolve_max_cost(self, max_cost: float | None) -> float | None:
        """Resolve and validate the optional USD cost budget."""
        resolved = (
            max_cost
            if max_cost is not None
            else getattr(self.cfg, "max_research_cost", None)
        )
        if resolved is None:
            return None
        # Zero would stop every run before its first search, so it is not a way to say "no limit". :-)
        if (
            isinstance(resolved, bool)
            or not isinstance(resolved, (int, float))
            or not math.isfinite(resolved)
            or resolved <= 0
        ):
            raise ValueError(
                "max_cost (MAX_RESEARCH_COST) must be a finite number above 0, "
                f"or None for no limit; got {resolved!r}"
            )
        return float(resolved)

    def get_research_cache_stats(self) -> dict[str, int]:
        """Hit, miss and write counts of the research cache for this researcher.

        Returns an empty dict when the cache is disabled (``RESEARCH_CACHE_DIR``
        unset).
        """
        if self.research_cache is None:
            return {}
        return self.research_cache.stats

    def get_costs(self) -> float:
        """Get the total accumulated API costs.

        Returns:
            Total cost in USD.
        """
        return self.research_costs

    def is_budget_exceeded(self) -> bool:
        """Return True when an active cost budget has been reached or exceeded."""
        return self.get_remaining_budget() == 0.0

    def get_remaining_budget(self) -> float | None:
        """Return remaining USD budget, or None when no budget is configured."""
        if self._budget_parent is not None:
            return self._budget_parent.get_remaining_budget()
        max_cost = getattr(self, "max_cost", None)
        if max_cost is None:
            return None
        return max(0.0, max_cost - self.research_costs)

    def get_step_costs(self) -> dict[str, float]:
        """Get a breakdown of API costs per research step.

        Returns:
            Dictionary mapping step names to their costs in USD.
        """
        return dict(self.step_costs)

    def set_verbose(self, verbose: bool) -> None:
        """Set the verbose output mode.

        Args:
            verbose: Whether to enable verbose output.
        """
        self.verbose = verbose

    def _schedule_background_task(self, coro) -> None:
        """Schedule a fire-and-forget coroutine if an event loop is running."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        _PENDING_LOG_TASKS.add(task)
        task.add_done_callback(_PENDING_LOG_TASKS.discard)

    def add_costs(self, cost: float) -> None:
        """Add to the accumulated API costs.

        The cost is attributed to the current step set via ``_current_step``.

        Args:
            cost: Cost amount to add in USD.

        Raises:
            ValueError: If cost is not a number.
        """
        if not isinstance(cost, (float, int)):
            raise ValueError("Cost must be an integer or float")
        self.research_costs += cost
        step = self._current_step
        self.step_costs[step] = self.step_costs.get(step, 0.0) + cost
        if self.log_handler:
            self._schedule_background_task(
                self._log_event("research", step="cost_update", details={
                    "cost": cost,
                    "total_cost": self.research_costs,
                    "step_name": step,
                })
            )
        if self._budget_parent is not None:
            # Publish the charge before another coroutine can schedule work.
            # Only the run owner emits the budget event.
            self._budget_parent.add_costs(cost)
            return
        if self.is_budget_exceeded() and not getattr(self, "_budget_exceeded_notified", False):
            self._budget_exceeded_notified = True
            max_cost = getattr(self, "max_cost", None)
            if getattr(self, "verbose", False):
                self._schedule_background_task(stream_output(
                    "logs",
                    "budget_exceeded",
                    f"Research budget of ${max_cost:g} reached (${self.research_costs:.4f} spent). "
                    "No new research will start; the report uses what was already found.",
                    self.websocket,
                ))
            if self.log_handler:
                self._schedule_background_task(
                    self._log_event("research", step="budget_exceeded", details={
                        "max_cost": max_cost,
                        "total_cost": self.research_costs,
                        "step_name": step,
                    })
                )
            if getattr(self, "research_observer", None) is not None:
                self._schedule_background_task(
                    self.emit_research_event(
                        "budget_exceeded",
                        max_cost=max_cost,
                        total_cost=self.research_costs,
                        step_name=step,
                    )
                )
