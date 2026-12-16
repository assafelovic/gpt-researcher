import pytest
from unittest.mock import AsyncMock, patch
from fastapi import WebSocket
from backend.server.server_utils import CustomLogsHandler
import os
import json

@pytest.mark.asyncio
async def test_custom_logs_handler():
    # Mock websocket
    mock_websocket = AsyncMock()
    mock_websocket.send_json = AsyncMock()
    
    # Test initialization
    handler = CustomLogsHandler(mock_websocket, "test_query")
    
    # Verify log file creation
    assert os.path.exists(handler.log_file)
    
    # Test sending log data
    test_data = {
        "type": "logs",
        "message": "Test log message"
    }
    
    await handler.send_json(test_data)
    
    # Verify websocket was called with correct data
    mock_websocket.send_json.assert_called_once_with(test_data)
    
    # Verify log file contents
    with open(handler.log_file, 'r') as f:
        log_data = json.load(f)
        assert len(log_data['events']) == 1
        assert log_data['events'][0]['data'] == test_data 

@pytest.mark.asyncio
async def test_content_update():
    """Test handling of non-log type data that updates content"""
    mock_websocket = AsyncMock()
    mock_websocket.send_json = AsyncMock()
    
    handler = CustomLogsHandler(mock_websocket, "test_query")
    
    # Test content update
    content_data = {
        "query": "test query",
        "sources": ["source1", "source2"],
        "report": "test report"
    }
    
    await handler.send_json(content_data)
    
    mock_websocket.send_json.assert_called_once_with(content_data)
    
    # Verify log file contents
    with open(handler.log_file, 'r') as f:
        log_data = json.load(f)
        assert log_data['content']['query'] == "test query"
        assert log_data['content']['sources'] == ["source1", "source2"]
        assert log_data['content']['report'] == "test report"

@pytest.mark.asyncio
async def test_second_handler_same_second_preserves_query(tmp_path, monkeypatch):
    """Regression test for #2467: handle_start_command saves the query via
    one handler, then run_agent creates a second handler for the same task.
    In the same second both resolve to the same log file, and the second
    handler must not reset content.query (or recorded events) to empty."""
    monkeypatch.chdir(tmp_path)
    mock_websocket = AsyncMock()
    mock_websocket.send_json = AsyncMock()

    with patch("backend.server.server_utils.time.time", return_value=1700000000):
        first = CustomLogsHandler(mock_websocket, "one query")
        await first.send_json({
            "query": "one query",
            "sources": [],
            "context": [],
            "report": "",
        })
        await first.send_json({
            "type": "logs",
            "content": "proof",
            "output": "ran",
        })

        second = CustomLogsHandler(mock_websocket, "one query")
        assert second.log_file == first.log_file

        with open(second.log_file, 'r') as f:
            log_data = json.load(f)
        assert log_data['content']['query'] == "one query"
        assert len(log_data['events']) == 1
        assert log_data['events'][0]['data']['output'] == "ran"
