import json
import math
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from desk.constants import MCP_CONFIG_PARTS, MCP_EXAMPLE_CONFIG_PARTS, \
    MCP_CONNECTION_TIMEOUT_SECONDS, MCP_CHILD_ENVIRONMENT_VARIABLES
from desk.errors import ConfigError


def expand_setting(value, workspace):
    if not isinstance(value, str):
        raise ConfigError("MCP commands, arguments and paths must be strings")
    return value.replace("${workspaceRoot}", str(workspace)).replace("${python}", sys.executable)


def load_mcp_config(config_path=None):
    path = Path(*MCP_CONFIG_PARTS)
    if config_path is not None:
        path = Path(config_path)
    elif not path.exists():
        path = Path(*MCP_EXAMPLE_CONFIG_PARTS)
    try:
        with open(path, encoding="utf-8-sig") as config_file:
            payload = json.load(config_file)
    except (OSError, ValueError) as error:
        raise ConfigError("Could not read MCP server configuration: " + str(error))
    if not isinstance(payload, dict) or not isinstance(payload.get("servers"), list):
        raise ConfigError("MCP configuration must contain a servers list")
    workspace_setting = payload.get("workspace_root", ".")
    if not isinstance(workspace_setting, str):
        raise ConfigError("workspace_root must be a path string")
    workspace = (path.resolve().parent / workspace_setting).resolve()
    servers = []
    names = set()
    for entry in payload["servers"]:
        if not isinstance(entry, dict):
            raise ConfigError("Each MCP server must be an object")
        if entry.get("enabled", True) is False:
            continue
        name = entry.get("name")
        if not isinstance(name, str) or re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", name) is None or name in names:
            raise ConfigError("MCP server names must be unique identifiers")
        names.add(name)
        server = dict(entry)
        transport = server.get("transport")
        if transport not in ["stdio", "streamable-http"]:
            raise ConfigError("MCP transport must be stdio or streamable-http")
        allowed_tools = server.get("allowed_tools")
        if allowed_tools is not None:
            if not isinstance(allowed_tools, list):
                raise ConfigError("allowed_tools must be a list of names")
            for tool_name in allowed_tools:
                if not isinstance(tool_name, str):
                    raise ConfigError("allowed_tools must contain strings")
        try:
            server["timeout"] = float(server.get("timeout", MCP_CONNECTION_TIMEOUT_SECONDS))
        except (TypeError, ValueError):
            raise ConfigError("MCP server timeouts must be numbers")
        if not math.isfinite(server["timeout"]) or server["timeout"] <= 0:
            raise ConfigError("MCP server timeouts must be positive")
        if transport == "stdio":
            server["command"] = expand_setting(server.get("command"), workspace)
            arguments = server.get("args", [])
            if not isinstance(arguments, list):
                raise ConfigError("MCP args must be a list")
            server["args"] = []
            for argument in arguments:
                server["args"].append(expand_setting(argument, workspace))
            server["cwd"] = expand_setting(server.get("cwd", "${workspaceRoot}"), workspace)
            environment = {}
            for variable_name in MCP_CHILD_ENVIRONMENT_VARIABLES:
                if variable_name in os.environ:
                    environment[variable_name] = os.environ[variable_name]
            env_from = server.get("env_from", {})
            if not isinstance(env_from, dict):
                raise ConfigError("env_from must map child variable names to parent variable names")
            for child_name, parent_name in env_from.items():
                if not isinstance(child_name, str):
                    raise ConfigError("Child environment variable names must be strings")
                if not isinstance(parent_name, str) or parent_name not in os.environ:
                    raise ConfigError("Missing MCP environment variable: " + str(parent_name))
                environment[child_name] = os.environ[parent_name]
            server["environment"] = environment
        else:
            url = server.get("url", "")
            if not isinstance(url, str):
                raise ConfigError("MCP HTTP server URL must be a string")
            parsed = urlparse(url)
            if parsed.scheme not in ["http", "https"] or not parsed.hostname or parsed.username or parsed.password:
                raise ConfigError("MCP HTTP servers need an HTTP(S) URL without embedded credentials")
            if parsed.scheme == "http" and parsed.hostname not in ["localhost", "127.0.0.1", "::1"]:
                raise ConfigError("Use HTTPS for non-local MCP servers")
            server["headers"] = {}
            token_env = server.get("token_env")
            if token_env is not None:
                if not isinstance(token_env, str):
                    raise ConfigError("token_env must name an environment variable")
                token = os.environ.get(token_env, "").strip()
                if token == "":
                    raise ConfigError("Missing MCP token environment variable: " + str(token_env))
                server["headers"]["Authorization"] = "Bearer " + token
        servers.append(server)
    if len(servers) == 0:
        raise ConfigError("Enable at least one MCP server")
    return servers
