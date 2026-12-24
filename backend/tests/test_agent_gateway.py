from types import SimpleNamespace

import httpx
import pytest
from app.agent.gateway import evidence_gateway
from app.agent.ledger import Ledger
from app.database import migrate_database


async def test_scoped_gateway_revoked_at_cancel(tmp_path):
    path = tmp_path / "app.sqlite"
    migrate_database(path)
    store = Ledger(path)
    host = SimpleNamespace(active_trip_id="A")
    service = SimpleNamespace(store=store, host=host)
    store.submit("A", "unique", "route_plan", {"goal": "test"})
    job = store.claim("A")
    packet = {"request": {"evidence": {"A": "trip-specific"}}, "budget": (4, 2)}
    async with evidence_gateway(service, job, packet) as config:
        assert "trip-specific" not in str(config)
        url = config["mcp"]["url"]
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.post(url)).status_code == 403
            headers = dict(
                config["mcp"]["headers"], accept="application/json, text/event-stream"
            )

            async def rpc(method, **params):
                response = await client.post(
                    url,
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": method,
                        "params": params,
                    },
                )
                return response.json()["result"]

            tools = (await rpc("tools/list"))["tools"]
            assert [t["name"] for t in tools] == ["read_evidence"]

            async def read(key):
                return await rpc(
                    "tools/call", name="read_evidence", arguments={"ref": key}
                )

            assert (await read("B"))["isError"]
            assert "trip-specific" in str(await read("A"))
            store.action("A", job["task_id"], "cancel", 1, "stop")
            assert (await read("A"))["isError"]
    with pytest.raises(httpx.ConnectError):
        async with httpx.AsyncClient(trust_env=False) as client:
            await client.post(url)
