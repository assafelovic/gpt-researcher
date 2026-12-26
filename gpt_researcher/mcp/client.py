"""
MCP Client Management Module

Handles MCP client creation, configuration conversion, and connection management.
"""
import asyncio
import logging
from typing import List, Dict, Any, Optional
from urllib.parse import urlsplit

try:
    from langchain_mcp_adapters.client import MultiServerMCPClient
    HAS_MCP_ADAPTERS = True
except ImportError:
    HAS_MCP_ADAPTERS = False

logger = logging.getLogger(__name__)

# A silent server must not hang a run; generous enough for a first `npx` install. :-)
MCP_TIMEOUT_SECONDS = 300


class MCPClientManager:
    """
    Manages MCP client lifecycle and configuration.
    
    Responsible for:
    - Converting GPT Researcher MCP configs to langchain format
    - Creating and managing MultiServerMCPClient instances
    - Handling client cleanup and resource management
    """

    def __init__(self, mcp_configs: List[Dict[str, Any]]):
        """
        Initialize the MCP client manager.
        
        Args:
            mcp_configs: List of MCP server configurations from GPT Researcher
        """
        self.mcp_configs = mcp_configs or []
        self._client = None
        self._client_lock = asyncio.Lock()

    def convert_configs_to_langchain_format(self) -> Dict[str, Dict[str, Any]]:
        """
        Convert GPT Researcher MCP configs to langchain-mcp-adapters format.
        
        Returns:
            Dict[str, Dict[str, Any]]: Server configurations for MultiServerMCPClient
        """
        server_configs = {}
        
        for i, config in enumerate(self.mcp_configs):
            # GPT Researcher MCP configs are dicts; tolerate list/json drift so
            # a single bad entry cannot AttributeError the whole conversion.
            if not isinstance(config, dict):
                logger.warning(
                    "Skipping MCP server config at index %s: expected dict, got %s",
                    i,
                    type(config).__name__,
                )
                continue
            # None means "all servers" in get_tools(), so treat a null name as omitted.
            server_name = config.get("name")
            if server_name is None:
                server_name = f"mcp_server_{i+1}"
            if server_name in server_configs:
                original_name, suffix = server_name, 2
                while server_name in server_configs:
                    server_name = f"{original_name}_{suffix}"
                    suffix += 1
                logger.warning(
                    "Duplicate MCP server name %r: using %r for the later server",
                    original_name,
                    server_name,
                )
            
            # Build the server config
            server_config = {}
            
            # Auto-detect transport type from URL if provided. URI scheme
            # names are case-insensitive, so normalize only the parsed scheme
            # and preserve the original URL for the downstream client.
            connection_url = config.get("connection_url")
            if connection_url:
                scheme = urlsplit(connection_url).scheme.lower()
                if scheme in {"ws", "wss"}:
                    server_config["transport"] = "websocket"
                    server_config["url"] = connection_url
                elif scheme in {"http", "https"}:
                    server_config["transport"] = "streamable_http"
                    server_config["url"] = connection_url
                else:
                    # Fallback to specified connection_type or stdio
                    connection_type = config.get("connection_type", "stdio")
                    server_config["transport"] = connection_type
                    if connection_type in ["websocket", "streamable_http", "http"]:
                        server_config["url"] = connection_url
            else:
                # No URL provided, use stdio (default) or specified connection_type
                connection_type = config.get("connection_type", "stdio")
                server_config["transport"] = connection_type
            
            if server_config.get("transport") in ["streamable_http", "http", "websocket"]:
                connection_headers = config.get("connection_headers")
                if connection_headers and isinstance(connection_headers, dict):
                    server_config["headers"] = connection_headers
            
            # Handle stdio transport configuration
            if server_config.get("transport") == "stdio":
                if config.get("command"):
                    server_config["command"] = config["command"]
                    
                    # Handle server_args
                    server_args = config.get("args", [])
                    if isinstance(server_args, str):
                        server_args = server_args.split()
                    server_config["args"] = server_args
                    
                    # Handle environment variables
                    server_env = config.get("env", {})
                    if server_env:
                        server_config["env"] = server_env
                        
            if config.get("connection_token"):
                if server_config["transport"] not in {"streamable_http", "http"}:
                    raise ValueError(
                        "connection_token requires an HTTP MCP connection; "
                        "use env for stdio server credentials"
                    )
                headers = dict(server_config.get("headers", {}))
                if not any(key.lower() == "authorization" for key in headers):
                    headers["Authorization"] = f"Bearer {config['connection_token']}"
                server_config["headers"] = headers
                
            server_configs[server_name] = server_config
            
        return server_configs

    async def get_or_create_client(self) -> Optional[object]:
        """
        Get or create a MultiServerMCPClient with proper lifecycle management.
        
        Returns:
            MultiServerMCPClient: The client instance or None if creation fails
        """
        async with self._client_lock:
            if self._client is not None:
                return self._client
                
            if not HAS_MCP_ADAPTERS:
                logger.error("langchain-mcp-adapters not installed")
                return None
                
            if not self.mcp_configs:
                logger.error("No MCP server configurations found")
                return None
                
            try:
                # Convert configs to langchain format
                server_configs = self.convert_configs_to_langchain_format()
                logger.info(f"Creating MCP client for {len(server_configs)} server(s)")
                
                # Initialize the MultiServerMCPClient
                self._client = MultiServerMCPClient(server_configs)
                
                return self._client
                
            except Exception as e:
                logger.error(f"Error creating MCP client: {e}")
                return None

    async def close_client(self):
        """
        Properly close the MCP client and clean up resources.
        """
        async with self._client_lock:
            if self._client is not None:
                try:
                    # Since MultiServerMCPClient doesn't support context manager
                    # or explicit close methods in langchain-mcp-adapters 0.1.0,
                    # we just clear the reference and let garbage collection handle it
                    logger.debug("Releasing MCP client reference")
                except Exception as e:
                    logger.error(f"Error during MCP client cleanup: {e}")
                finally:
                    # Always clear the reference
                    self._client = None

    async def get_all_tools(self) -> List:
        """Get all tools available from reachable MCP servers."""
        tools, _ = await self.discover_tools()
        return tools

    async def discover_tools(self) -> tuple[List, bool]:
        """Return available tools and whether every server responded."""
        client = await self.get_or_create_client()
        if not client:
            return [], False

        async def load_tools(server_name: str) -> Optional[List]:
            try:
                return await asyncio.wait_for(
                    client.get_tools(server_name=server_name), MCP_TIMEOUT_SECONDS
                )
            except Exception as exc:
                logger.warning(
                    "Could not discover tools from MCP server %r (%s)",
                    server_name,
                    type(exc).__name__,
                )
                return None

        # The adapter's aggregate call loses every result if one server fails.
        # Gather per server to keep concurrency and configuration order.
        results = await asyncio.gather(*(load_tools(name) for name in client.connections))
        tools = [tool for group in results if group is not None for tool in group]
        if tools:
            logger.info("Loaded %s total tools from MCP servers", len(tools))
        else:
            logger.warning("No tools available from MCP servers")
        return tools, all(group is not None for group in results)
