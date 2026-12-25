"""Remote smoke test with the official Python Streamable HTTP client."""

import asyncio
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(base):
    async with httpx.AsyncClient(trust_env=False, timeout=20) as http:
        url = base + "/mcp"
        assert (await http.post(url, json={})).status_code == 401
        token = (
            await http.post(
                base + "/api/eval/token",
                json=dict(
                    city="Bengaluru", diet="veg", budget=500, allergens=["peanut"]
                ),
            )
        ).json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                assert len(tools) >= 8 and all(
                    t.outputSchema and t.inputSchema for t in tools
                )

                async def call(name, error=False, **args):
                    result = await client.call_tool(name, args)
                    assert result.isError == error, str(result.content)[:250]
                    return result.structuredContent

                hits = await call("search_restaurants", query="dosa", max_price=400)
                assert hits["restaurants"]
                assert (await call("get_menu", restaurant_id="R001"))["matches"]
                await call("add_to_cart", True, dish_id="D0002")
                await call("add_to_cart", dish_id="D0001")
                assert (await call("view_cart"))["total"] == 343
                await call("place_order", True)
                code = (await call("preview_order"))["confirmation_id"]
                o = (await call("place_order", confirmation_id=code))["order"]
                await call("place_order", True, confirmation_id=code)
                assert (await call("track_order", order_id=o["order_id"]))[
                    "status"
                ] == "PLACED"
                assert (await call("cancel_order", order_id=o["order_id"]))[
                    "status"
                ] == "CANCELLED"
                print(
                    "PASS: authenticated Streamable HTTP, typed schemas, all eight required tools"
                )


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
