"""Keep copy-paste instructions in sync with the installed command and tool schemas."""

import json
import re
import sys
import tomllib
from pathlib import Path

import anyio
from jsonschema import validate
from mcp import Client, StdioServerParameters

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
GUIDE = (ROOT / "agent.md").read_text(encoding="utf-8")


def blocks(document, language):
    return re.findall(rf"```{language}\n(.*?)\n```", document, re.DOTALL)


def test_documented_clients_can_discover_tools(tmp_path):
    config = json.loads(blocks(README, "json")[0])["mcpServers"]["comdirect"]
    assert config == tomllib.loads(blocks(README, "toml")[0])["mcp_servers"]["comdirect"]
    args = [str(ROOT) if arg == "/absolute/path/to/comdirect-mcp" else arg for arg in config["args"]]
    server = StdioServerParameters(
        command=config["command"], args=args, cwd=tmp_path, env={"UV_PYTHON": sys.executable}
    )

    async def discover():
        async with Client(server, read_timeout_seconds=30) as client:
            return (await client.list_tools()).tools

    tools = {tool.name: tool for tool in anyio.run(discover)}
    assert len(tools) == 17
    for name in tools:
        assert f"`{name}`" in README
        assert f"`{name}" in GUIDE
    for name, example in zip(("allocation", "past_value", "depot_return"), blocks(GUIDE, "json"), strict=True):
        validate(json.loads(example), tools[name].input_schema)
