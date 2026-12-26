from .utils.file_formats import \
    write_md_to_pdf, \
    write_md_to_word, \
    write_text_to_md

from .utils.views import print_agent_output
from .report_policy import publication_errors

# The LangGraph entry point (multi_agents/agent.py) never sets publish_formats. :-)
DEFAULT_PUBLISH_FORMATS = {"markdown": True}


class PublisherAgent:
    def __init__(self, output_dir: str, websocket=None, stream_output=None, headers=None):
        self.websocket = websocket
        self.stream_output = stream_output
        self.output_dir = output_dir
        self.headers = headers or {}
        
    async def publish_research_report(self, research_state: dict, publish_formats: dict):
        layout = self.generate_layout(research_state)
        await self.write_report_by_formats(layout, publish_formats)

        return layout

    def generate_layout(self, research_state: dict):
        errors = publication_errors(research_state)
        if research_state.get("custom_report"):
            if errors:
                raise ValueError("Cannot publish an invalid report: " + " ".join(errors))
            if research_state.get("fact_check_notes"):
                raise ValueError(
                    "Cannot publish the requested layout with unresolved fact-check findings:\n"
                    f"{research_state['fact_check_notes']}"
                )
            return research_state["custom_report"]

        sections = []
        research_data = research_state.get("research_data") or []
        if not isinstance(research_data, (list, tuple)):
            research_data = [research_data]
        for subheader in research_data:
            if isinstance(subheader, dict):
                # Handle dictionary case
                for key, value in subheader.items():
                    sections.append(f"{value}")
            else:
                # Handle string case
                sections.append(f"{subheader}")

        sections_text = "\n\n".join(sections)
        sources = research_state.get("sources") or []
        if not isinstance(sources, (list, tuple)):
            sources = [sources] if sources else []
        references = "\n".join(f"{reference}" for reference in sources)
        headers = research_state.get("headers") or {}
        if not isinstance(headers, dict):
            headers = {}

        diagrams_text = ""
        diagrams = research_state.get("diagrams") or []
        if not isinstance(diagrams, (list, tuple)):
            diagrams = [diagrams] if diagrams else []
        if diagrams:
            diagrams_text = (
                "\n## Visualizations\n" + "\n\n".join(str(d) for d in diagrams) + "\n"
            )

        # A finished standard report is worth keeping; tell the reader what to check. :-)
        fact_check_notes = (research_state.get("fact_check_notes") or "").strip()
        new_errors = [error for error in errors if error not in fact_check_notes]
        fact_check_notes = "\n\n".join(filter(None, [fact_check_notes, *new_errors]))
        fact_check_notice = (
            f"## Unresolved fact-check findings\n\n{fact_check_notes}\n\n"
            if fact_check_notes
            else ""
        )

        layout = f"""# {headers.get('title')}
#### {headers.get("date")}: {research_state.get('date')}

{fact_check_notice}## {headers.get("introduction")}
{research_state.get('introduction')}

## {headers.get("table_of_contents")}
{research_state.get('table_of_contents')}

{sections_text}

## {headers.get("conclusion")}
{research_state.get('conclusion')}
{diagrams_text}
## {headers.get("references")}
{references}
"""
        return layout

    async def write_report_by_formats(self, layout:str, publish_formats: dict):
        if publish_formats.get("pdf"):
            await write_md_to_pdf(layout, self.output_dir)
        if publish_formats.get("docx"):
            await write_md_to_word(layout, self.output_dir)
        if publish_formats.get("markdown"):
            await write_text_to_md(layout, self.output_dir)

    async def run(self, research_state: dict):
        task = research_state.get("task") or {}
        publish_formats = task.get("publish_formats")
        if not isinstance(publish_formats, dict):
            publish_formats = dict(DEFAULT_PUBLISH_FORMATS)
        if self.websocket and self.stream_output:
            await self.stream_output("logs", "publishing", f"Publishing final research report based on retrieved data...", self.websocket)
        else:
            print_agent_output(output="Publishing final research report based on retrieved data...", agent="PUBLISHER")
        final_research_report = await self.publish_research_report(research_state, publish_formats)
        # The final graph state is streamed to the client; omit raw review excerpts. :-)
        return {"report": final_research_report, "evidence": []}
