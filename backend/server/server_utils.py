import asyncio
import json
import os
import re
import time
import shutil
import tempfile
import traceback
from typing import Awaitable, Dict, List, Any
from fastapi.responses import JSONResponse, FileResponse
from gpt_researcher.document.document import DocumentLoader
from gpt_researcher import GPTResearcher
from gpt_researcher.actions import stream_output
# This module is imported under two different package names: as
# `backend.server.server_utils` (main.py / the Procfile entrypoint) and as
# `server.server_utils` (backend/server/app.py prepends backend/ to sys.path).
# Only the first can resolve `backend.utils`, so fall back to the bare name.
try:
    from backend.utils import write_md_to_pdf, write_md_to_word, write_text_to_md
except ImportError:  # pragma: no cover - legacy sys.path-shimmed import
    from utils import write_md_to_pdf, write_md_to_word, write_text_to_md
from pathlib import Path
from datetime import datetime
from fastapi import HTTPException, WebSocketDisconnect
import logging
import hashlib
import uuid

from .multi_agent_runner import run_multi_agent_task
from .ws_security import restrict_client_mcp_configs

# Import chat agent
try:
    import sys
    backend_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)
    from chat.chat import ChatAgentWithMemory
except ImportError:
    ChatAgentWithMemory = None

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 500
STOP_TIMEOUT_SECONDS = 5

class CustomLogsHandler:
    """Custom handler to capture streaming logs from the research process"""
    def __init__(self, websocket, task: str):
        self.logs = []
        self.websocket = websocket
        sanitized_filename = unique_task_filename(task)
        self.log_file = os.path.join("outputs", f"{sanitized_filename}.json")
        self.timestamp = datetime.now().isoformat()
        # Initialize log file with metadata
        os.makedirs("outputs", exist_ok=True)
        self._write_log_file(self._empty_log_data())

    async def send_json(self, data: Dict[str, Any]) -> None:
        """Store log data and send to websocket"""
        # Send to websocket for real-time display
        if self.websocket:
            await self.websocket.send_json(data)
            
        # Report text is streamed one paragraph at a time, without the table of
        # contents and references of a detailed report. save_report() stores the
        # finished report instead.
        if data.get('type') == 'report':
            return

        log_data = self._read_log_file()

        # Update appropriate section based on data type
        if data.get('type') == 'logs':
            log_data['events'].append({
                "timestamp": datetime.now().isoformat(),
                "type": "event",
                "data": data
            })
        else:
            # Update content section for other types of data
            log_data['content'].update(data)

        # Save updated log file atomically: a failed serialization or
        # write must not truncate previously saved events (#2470).
        self._write_log_file(log_data)

    def save_report(self, report: str) -> None:
        """Store the finished report in the log"""
        log_data = self._read_log_file()
        log_data['content']['report'] = report
        self._write_log_file(log_data)

    def _read_log_file(self) -> Dict[str, Any]:
        # Read current log file. A file left incomplete by an older
        # non-atomic write must not block every later update, so start
        # from a fresh structure instead of raising JSONDecodeError.
        try:
            with open(self.log_file, 'r') as f:
                log_data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning(
                "Research log %s is not valid JSON; starting a fresh log",
                self.log_file,
            )
            log_data = self._empty_log_data()
        if not isinstance(log_data, dict):
            log_data = self._empty_log_data()
        log_data.setdefault('events', [])
        log_data.setdefault('content', {})
        return log_data

    def _empty_log_data(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "events": [],
            "content": {
                "query": "",
                "sources": [],
                "context": [],
                "report": "",
                "costs": 0.0
            }
        }

    def _write_log_file(self, log_data: Dict[str, Any]) -> None:
        # Serialize before touching the filesystem so unserializable
        # metadata cannot corrupt the existing log.
        payload = json.dumps(log_data, indent=2)
        directory = os.path.dirname(os.path.abspath(self.log_file))
        fd, tmp_path = tempfile.mkstemp(
            dir=directory, prefix=".tmp-log-", suffix=".json"
        )
        try:
            with os.fdopen(fd, 'w') as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.log_file)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise


class Researcher:
    def __init__(self, query: str, report_type: str = "research_report"):
        self.query = query
        self.report_type = report_type
        # Generate unique ID for this research task
        self.research_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{hash(query)}"
        # Initialize logs handler with research ID
        self.logs_handler = CustomLogsHandler(None, self.research_id)
        self.researcher = GPTResearcher(
            query=query,
            report_type=report_type,
            websocket=self.logs_handler
        )

    async def research(self) -> dict:
        """Conduct research and return paths to generated files"""
        await self.researcher.conduct_research()
        report = await self.researcher.write_report()
        self.logs_handler.save_report(report)
        
        # Generate the files
        sanitized_filename = unique_task_filename(self.query)
        file_paths = await generate_report_files(report, sanitized_filename)
        
        # Get the JSON log path that was created by CustomLogsHandler
        json_relative_path = os.path.relpath(self.logs_handler.log_file)
        
        return {
            "output": {
                **file_paths,  # Include PDF, DOCX, and MD paths
                "json": json_relative_path
            }
        }

def sanitize_filename(filename: str) -> str:
    # Split into components
    prefix, timestamp, *task_parts = filename.split('_')
    task = '_'.join(task_parts)
    task_hash = hashlib.md5(task.encode('utf-8', errors='ignore')).hexdigest()[:10]
            
    # Reassemble and clean the filename
    sanitized = f"{prefix}_{timestamp}_{task_hash}"
    return re.sub(r"[^\w\s-]", "", sanitized).strip()


def unique_task_filename(task: str) -> str:
    """Output filename for one research request.

    The timestamp has one-second resolution and the task hash is
    deterministic, so two identical queries submitted within the same
    second would otherwise share a filename and the later report (and
    its JSON log) would silently overwrite the earlier one. The random
    suffix keeps every request's output files distinct.
    """
    base = sanitize_filename(f"task_{int(time.time())}_{task}")
    return f"{base}_{uuid.uuid4().hex[:8]}"


async def handle_start_command(websocket, data: str, manager):
    json_data = json.loads(data[6:])
    (
        task,
        report_type,
        source_urls,
        document_urls,
        tone,
        headers,
        report_source,
        query_domains,
        mcp_enabled,
        mcp_strategy,
        mcp_configs,
        max_search_results,
    ) = extract_command_data(json_data)
    requested_mcp_configs = mcp_configs
    mcp_configs = restrict_client_mcp_configs(mcp_configs)

    if not task or not report_type:
        print("Error: Missing task or report_type")
        return

    # Create logs handler with websocket and task
    logs_handler = CustomLogsHandler(websocket, task)
    # Initialize log content with query
    await logs_handler.send_json({
        "query": task,
        "sources": [],
        "context": [],
        "report": ""
    })

    if mcp_enabled and mcp_configs != requested_mcp_configs:
        await logs_handler.send_json({
            "type": "logs",
            "content": "mcp_restricted",
            "output": (
                "⚠️ Skipped MCP servers that start a local command. To allow them, set "
                "RESTRICT_CLIENT_MCP_STDIO=false on the server and restart it. "
                "MCP servers with a URL still work."
            ),
        })

    # The report files share the log's unique name :-)
    sanitized_filename = Path(logs_handler.log_file).stem

    try:
        report = await manager.start_streaming(
            task,
            report_type,
            report_source,
            source_urls,
            document_urls,
            tone,
            websocket,
            headers,
            query_domains,
            mcp_enabled,
            mcp_strategy,
            mcp_configs,
            max_search_results,
            logs_handler=logs_handler,
        )
        report = str(report)
        file_paths = await generate_report_files(report, sanitized_filename)
    except asyncio.CancelledError:
        # Detach first: leftover work must not write into the next run on this socket :-)
        logs_handler.websocket = None
        await logs_handler.send_json({
            "type": "logs",
            "content": "stopped",
            "output": "Research stopped before it finished.",
        })
        raise
    # Add JSON log path to file_paths
    file_paths["json"] = os.path.relpath(logs_handler.log_file)
    await send_file_paths(websocket, file_paths)


async def handle_human_feedback(data: str):
    feedback_data = json.loads(data[14:])  # Remove "human_feedback" prefix
    print(f"Received human feedback: {feedback_data}")
    # TODO: Add logic to forward the feedback to the appropriate agent or update the research state


async def handle_chat_command(websocket, data: str):
    """Handle chat command from WebSocket."""
    try:
        # Parse chat data - format is "chat {json_data}"
        json_str = data[5:].strip()  # Remove "chat " prefix
        chat_data = json.loads(json_str)
        
        message = chat_data.get("message", "")
        report = chat_data.get("report", "")
        messages = chat_data.get("messages", [])
        
        # If only message is provided, convert to messages format
        if message and not messages:
            messages = [{"role": "user", "content": message}]
        
        if not messages:
            await websocket.send_json({
                "type": "chat",
                "content": "No message provided.",
                "role": "assistant"
            })
            return
        
        # Check if ChatAgentWithMemory is available
        if ChatAgentWithMemory is None:
            await websocket.send_json({
                "type": "chat",
                "content": "Chat functionality is not available. Please check the server configuration.",
                "role": "assistant"
            })
            return
        
        # Create chat agent with the report context
        chat_agent = ChatAgentWithMemory(
            report=report,
            config_path="default",
            headers=None
        )
        
        # Process the chat
        response_content, tool_calls_metadata = await chat_agent.chat(messages, websocket)
        
        # Send response back via WebSocket
        await websocket.send_json({
            "type": "chat",
            "content": response_content,
            "role": "assistant",
            "metadata": {
                "tool_calls": tool_calls_metadata
            } if tool_calls_metadata else None
        })
        
        logger.info(f"Chat response sent successfully")
        
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse chat data: {e}")
        await websocket.send_json({
            "type": "chat",
            "content": f"Error: Invalid message format - {str(e)}",
            "role": "assistant"
        })
    except Exception as e:
        logger.error(f"Error handling chat command: {e}\n{traceback.format_exc()}")
        await websocket.send_json({
            "type": "chat",
            "content": f"Error processing your message: {str(e)}",
            "role": "assistant"
        })

async def generate_report_files(report: str, filename: str) -> Dict[str, str]:
    pdf_path = await write_md_to_pdf(report, filename)
    docx_path = await write_md_to_word(report, filename)
    md_path = await write_text_to_md(report, filename)
    return {"pdf": pdf_path, "docx": docx_path, "md": md_path}


async def send_file_paths(websocket, file_paths: Dict[str, str]):
    await websocket.send_json({"type": "path", "output": file_paths})


def get_config_dict(
    langchain_api_key: str, openai_api_key: str, tavily_api_key: str,
    google_api_key: str, google_cx_key: str, bing_api_key: str,
    searchapi_api_key: str, serpapi_api_key: str, serper_api_key: str, searx_url: str
) -> Dict[str, str]:
    return {
        "LANGCHAIN_API_KEY": langchain_api_key or os.getenv("LANGCHAIN_API_KEY", ""),
        "OPENAI_API_KEY": openai_api_key or os.getenv("OPENAI_API_KEY", ""),
        "TAVILY_API_KEY": tavily_api_key or os.getenv("TAVILY_API_KEY", ""),
        "GOOGLE_API_KEY": google_api_key or os.getenv("GOOGLE_API_KEY", ""),
        "GOOGLE_CX_KEY": google_cx_key or os.getenv("GOOGLE_CX_KEY", ""),
        "BING_API_KEY": bing_api_key or os.getenv("BING_API_KEY", ""),
        "SEARCHAPI_API_KEY": searchapi_api_key or os.getenv("SEARCHAPI_API_KEY", ""),
        "SERPAPI_API_KEY": serpapi_api_key or os.getenv("SERPAPI_API_KEY", ""),
        "SERPER_API_KEY": serper_api_key or os.getenv("SERPER_API_KEY", ""),
        "SEARX_URL": searx_url or os.getenv("SEARX_URL", ""),
        "LANGCHAIN_TRACING_V2": os.getenv("LANGCHAIN_TRACING_V2", "true"),
        "DOC_PATH": os.getenv("DOC_PATH", "./my-docs"),
        "RETRIEVER": os.getenv("RETRIEVER", ""),
        "EMBEDDING_MODEL": os.getenv("OPENAI_EMBEDDING_MODEL", "")
    }


def update_environment_variables(config: Dict[str, str]):
    for key, value in config.items():
        os.environ[key] = value


async def handle_file_upload(file, DOC_PATH: str) -> Dict[str, str]:
    file_path = os.path.join(DOC_PATH, os.path.basename(file.filename))
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    print(f"File uploaded to {file_path}")

    document_loader = DocumentLoader(DOC_PATH)
    await document_loader.load()

    return {"filename": file.filename, "path": file_path}


async def handle_file_deletion(filename: str, DOC_PATH: str) -> JSONResponse:
    file_path = os.path.join(DOC_PATH, os.path.basename(filename))
    if os.path.exists(file_path):
        os.remove(file_path)
        print(f"File deleted: {file_path}")
        return JSONResponse(content={"message": "File deleted successfully"})
    else:
        print(f"File not found: {file_path}")
        return JSONResponse(status_code=404, content={"message": "File not found"})


async def execute_multi_agents(manager) -> Any:
    websocket = manager.active_connections[0] if manager.active_connections else None
    if websocket:
        report = await run_multi_agent_task("Is AI in a hype cycle?", websocket, stream_output)
        return {"report": report}
    else:
        return JSONResponse(status_code=400, content={"message": "No active WebSocket connection"})


def is_human_feedback_message(data: str) -> bool:
    try:
        return json.loads(data).get("type") == "human_feedback"
    except (ValueError, AttributeError):
        return False


def describe_error(error: Exception) -> str:
    """Error text for the client, with the provider's reason and without API keys."""
    message = str(error) or type(error).__name__
    cause = str(error.__cause__ or "")
    if cause and cause not in message:
        message = f"{message}: {cause}"
    for name, value in os.environ.items():
        if name.endswith(("_KEY", "_TOKEN", "_SECRET")) and len(value) >= 8:
            message = message.replace(value, "[hidden]")
    return message[:MAX_ERROR_LENGTH]


async def cancel_running_task(task: asyncio.Task | None) -> str:
    """Cancel the task, wait briefly for its cleanup and return a status message."""
    if task is None or task.done():
        return "No research is running."
    task.cancel()
    await asyncio.wait({task}, timeout=STOP_TIMEOUT_SECONDS)
    if task.done():
        return "Research stopped."
    return "Research is stopping. Some work is still finishing."


async def handle_websocket_communication(websocket, manager):
    running_task: asyncio.Task | None = None
    # This loop is the socket's only reader, so plan feedback for the
    # multi agent HumanAgent is handed over through this queue.
    websocket.state.human_feedback = asyncio.Queue()

    def run_long_running_task(awaitable: Awaitable) -> asyncio.Task:
        async def safe_run():
            try:
                await awaitable
            except asyncio.CancelledError:
                logger.info("Task cancelled.")
                raise
            except Exception as e:
                logger.error(f"Error running task: {e}\n{traceback.format_exc()}")
                if asyncio.current_task().cancelling():
                    return  # Cleanup failed after a stop; the run was not a failure :-)
                await websocket.send_json(
                    {
                        "type": "logs",
                        "content": "error",
                        "output": f"Error: {describe_error(e)}",
                    }
                )

        return asyncio.create_task(safe_run())

    try:
        while True:
            try:
                data = await websocket.receive_text()
                logger.info(f"Received WebSocket message: {data[:50]}..." if len(data) > 50 else data)
                
                if data == "ping":
                    await websocket.send_text("pong")
                elif data.strip() == "stop":
                    await websocket.send_json(
                        {
                            "type": "logs",
                            "content": "stopped",
                            "output": await cancel_running_task(running_task),
                        }
                    )
                elif running_task and not running_task.done() and is_human_feedback_message(data):
                    await websocket.state.human_feedback.put(data)
                elif running_task and not running_task.done():
                    # discard any new request if a task is already running
                    logger.warning(
                        f"Received request while task is already running. Request data preview: {data[: min(20, len(data))]}..."
                    )
                    await websocket.send_json(
                        {
                            "type": "logs",
                            "content": "warning",
                            "output": "Task already running. Please wait.",
                        }
                    )
                # Normalize command detection by checking startswith after stripping whitespace
                elif data.strip().startswith("start"):
                    logger.info(f"Processing start command")
                    # Feedback left over from a stopped run must not answer this one :-)
                    websocket.state.human_feedback = asyncio.Queue()
                    running_task = run_long_running_task(
                        handle_start_command(websocket, data, manager)
                    )
                elif data.strip().startswith("human_feedback"):
                    logger.info(f"Processing human_feedback command")
                    running_task = run_long_running_task(handle_human_feedback(data))
                elif data.strip().startswith("chat"):
                    logger.info(f"Processing chat command")
                    running_task = run_long_running_task(handle_chat_command(websocket, data))
                else:
                    error_msg = f"Error: Unknown command or not enough parameters provided. Received: '{data[:100]}...'" if len(data) > 100 else f"Error: Unknown command or not enough parameters provided. Received: '{data}'"
                    logger.error(error_msg)
                    print(error_msg)
                    await websocket.send_json({
                        "type": "error",
                        "content": "error",
                        "output": "Unknown command received by server"
                    })
            except WebSocketDisconnect:
                # A closed tab or a new research run closing the old socket is a
                # normal disconnect, not an error. Let the endpoint clean it up.
                raise
            except Exception as e:
                logger.error(f"WebSocket error: {str(e)}\n{traceback.format_exc()}")
                print(f"WebSocket error: {e}")
                break
    finally:
        if running_task and not running_task.done():
            running_task.cancel()

def extract_command_data(json_data: Dict) -> tuple:
    return (
        json_data.get("task"),
        json_data.get("report_type"),
        json_data.get("source_urls"),
        json_data.get("document_urls"),
        json_data.get("tone"),
        json_data.get("headers", {}),
        json_data.get("report_source"),
        json_data.get("query_domains", []),
        json_data.get("mcp_enabled", False),
        json_data.get("mcp_strategy", "fast"),
        json_data.get("mcp_configs", []),
        json_data.get("max_search_results"),
    )
