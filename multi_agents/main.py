from dotenv import load_dotenv
import sys
import os
import uuid

# Load project-local environment configuration before evaluating any optional
# tracing/instrumentation gates below.
load_dotenv()

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Optional Monocle observability, gated by MONOCLE_TRACING (mirrors the LangSmith
# toggle below). Runs before the framework imports so Monocle instruments them as
# they load. The app owns MONOCLE_EXPORTERS: it validates the selection, then
# forwards the raw comma-separated string to Monocle. No-op when unset.
if os.environ.get("MONOCLE_TRACING", "").strip().lower() in ("1", "true", "yes", "on"):
    _exporters = os.environ.get("MONOCLE_EXPORTERS", "").strip() or "file"
    _allowed = ("file", "console", "okahu", "s3", "blob", "gcs")
    _selected = [e.strip() for e in _exporters.split(",") if e.strip()]
    _unknown = [e for e in _selected if e not in _allowed]
    if _unknown:
        raise ValueError(
            f"MONOCLE_EXPORTERS has unknown exporter(s): {', '.join(_unknown)}. "
            f"Allowed: {', '.join(_allowed)}."
        )
    if "okahu" in _selected and not os.environ.get("OKAHU_API_KEY"):
        raise ValueError("Monocle 'okahu' exporter is selected but OKAHU_API_KEY is not set.")
    try:
        from monocle_apptrace import setup_monocle_telemetry
    except ImportError as exc:
        raise RuntimeError(
            "MONOCLE_TRACING is enabled but monocle_apptrace is not installed. "
            'Install the "monocle" extra: pip install "gpt-researcher[monocle]".'
        ) from exc
    setup_monocle_telemetry(workflow_name="gpt-researcher", monocle_exporters_list=_exporters)

from multi_agents.agents import ChiefEditorAgent
import asyncio
import json
from gpt_researcher.config import Config
from gpt_researcher.utils.enum import Tone

# Run with LangSmith if API key is set, unless tracing is explicitly turned off
_tracing = os.environ.get("LANGCHAIN_TRACING_V2") or os.environ.get("LANGSMITH_TRACING") or "true"
if os.environ.get("LANGCHAIN_API_KEY") and _tracing.strip().lower() in ("1", "true", "yes", "on"):
    os.environ["LANGCHAIN_TRACING_V2"] = "true"

def open_task():
    # Get the directory of the current script
    current_dir = os.path.dirname(os.path.abspath(__file__))
    # Construct the absolute path to task.json
    task_json_path = os.path.join(current_dir, 'task.json')
    
    with open(task_json_path, 'r') as f:
        task = json.load(f)

    if not task:
        raise Exception("No task found. Please ensure a valid task.json file is present in the multi_agents directory and contains the necessary task information.")

    # Override model with STRATEGIC_LLM if defined in environment
    strategic_llm = os.environ.get("STRATEGIC_LLM")
    if strategic_llm and ":" in strategic_llm:
        task["llm_provider"], task["model"] = Config.parse_llm(strategic_llm)
    elif strategic_llm:
        task["model"] = strategic_llm

    return task

async def run_research_task(query, websocket=None, stream_output=None, tone=Tone.Objective, headers=None,
                            mcp_configs=None, mcp_strategy=None, task_overrides=None):
    task = open_task()
    task["query"] = query
    task.update({key: value for key, value in (task_overrides or {}).items() if value is not None})
    if mcp_configs is not None:
        task["mcp_configs"] = mcp_configs
    if mcp_strategy is not None:
        task["mcp_strategy"] = mcp_strategy

    chief_editor = ChiefEditorAgent(task, websocket, stream_output, tone, headers)
    research_report = await chief_editor.run_research_task()

    if websocket and stream_output:
        await stream_output("logs", "research_report", research_report, websocket)

    return research_report

async def main():
    task = open_task()

    chief_editor = ChiefEditorAgent(task)
    research_report = await chief_editor.run_research_task(task_id=uuid.uuid4())

    return research_report

if __name__ == "__main__":
    asyncio.run(main())
