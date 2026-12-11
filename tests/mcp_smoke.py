"""Start the MCP server over stdio like an agent would, list tools, call one."""
import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(command=sys.executable, args=["-m", "hidden_twins.mcp_server"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("tools:", [t.name for t in tools.tools])
            res = await s.call_tool("why_overlap", {"fund_a": "HDFC Flexi Cap Fund", "fund_b": "HDFC ELSS", "limit": 3})
            print(res.content[0].text[:600])


asyncio.run(main())
