"""Tests for adapters: OpenAI, REST API, MCP server."""

import json
from datetime import datetime, timedelta, timezone

import pytest


class TestOpenAIAdapter:
    def test_get_tools(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        tools = adapter.get_tools()
        assert len(tools) == 3
        names = [t["function"]["name"] for t in tools]
        assert "mempalace_remember" in names
        assert "mempalace_recall" in names
        assert "mempalace_add_fact" in names
        remember_schema = tools[names.index("mempalace_remember")]["function"]["parameters"]["properties"]
        recall_schema = tools[names.index("mempalace_recall")]["function"]["parameters"]["properties"]
        assert {"metadata", "source", "ttl", "tags"}.issubset(remember_schema)
        assert "room" in recall_schema

    def test_handle_remember(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("mempalace_remember", {
            "content": "Use uvicorn as ASGI server",
            "room": "config",
        })
        data = json.loads(result)
        assert data["stored"] is True

    def test_handle_remember_forwards_sdk_metadata(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("mempalace_remember", {
            "content": "OpenAI adapter metadata test",
            "room": "config",
            "metadata": {"priority": "high"},
            "source": "openai-test-source",
            "ttl": 3600,
            "tags": ["openai", "agent"],
        })
        data = json.loads(result)

        col = palace._get_collection()
        batch = col.get(ids=[data["id"]], include=["metadatas"])
        meta = batch["metadatas"][0]
        assert meta["priority"] == "high"
        assert meta["source_file"] == "openai-test-source"
        assert meta["tags"] == "openai,agent"
        assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

    def test_handle_recall(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        palace.remember("Database uses PostgreSQL 15", room="config")
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("mempalace_recall", {"query": "database"})
        data = json.loads(result)
        assert len(data["results"]) >= 1

    def test_handle_recall_forwards_room_filter(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        palace.remember("Adapter room filter target", room="config")
        palace.remember("Adapter room filter target", room="decisions", source="other-room")
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("mempalace_recall", {
            "query": "Adapter room filter target",
            "room": "config",
            "limit": 5,
        })
        data = json.loads(result)
        assert len(data["results"]) >= 1
        assert all(r["metadata"].get("room") == "config" for r in data["results"])

    def test_handle_add_fact(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("mempalace_add_fact", {
            "subject": "app",
            "predicate": "runs_on",
            "object": "port 8000",
        })
        data = json.loads(result)
        assert data["added"] is True

    def test_handle_unknown_tool(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        result = adapter.handle_tool_call("nonexistent_tool", {})
        data = json.loads(result)
        assert "error" in data

    def test_session_lifecycle(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        context = {"first_message": "How does auth work?"}
        result = adapter.on_session_start(context)
        # Should return None (no memories yet) or a string
        assert result is None or isinstance(result, str)


class TestBaseAdapter:
    def test_on_error_stores_memory(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        adapter.on_error("TypeError: NoneType has no attribute 'split'", {})
        results = palace.recall("TypeError NoneType")
        assert len(results) >= 1

    def test_remember_and_recall_shortcuts(self, palace):
        from mempalace_evolve.adapters.openai_adapter import OpenAIAdapter
        adapter = OpenAIAdapter(palace)
        did = adapter.remember("Test via adapter shortcut", room="general")
        assert did
        results = adapter.recall("Test via adapter")
        assert len(results) >= 1


class TestLangChainAdapter:
    @pytest.fixture(autouse=True)
    def _check_langchain(self):
        try:
            import langchain_core  # noqa: F401
        except ImportError:
            pytest.skip("langchain-core not available")

    def _tools_by_name(self, palace):
        from mempalace_evolve.adapters.langchain_adapter import LangChainAdapter

        adapter = LangChainAdapter(palace)
        return {tool.name: tool for tool in adapter.get_tools()}

    def test_langchain_remember_forwards_sdk_metadata(self, palace):
        tools = self._tools_by_name(palace)
        result = tools["mempalace_remember"].invoke({
            "content": "LangChain adapter metadata test",
            "room": "config",
            "metadata": {"priority": "high"},
            "source": "langchain-test-source",
            "ttl": 3600,
            "tags": ["langchain", "agent"],
        })
        data = json.loads(result)

        col = palace._get_collection()
        batch = col.get(ids=[data["id"]], include=["metadatas"])
        meta = batch["metadatas"][0]
        assert meta["priority"] == "high"
        assert meta["source_file"] == "langchain-test-source"
        assert meta["tags"] == "langchain,agent"
        assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

    def test_langchain_recall_forwards_room_filter(self, palace):
        palace.remember("LangChain room filter target", room="config")
        palace.remember("LangChain room filter target", room="decisions", source="other-room")
        tools = self._tools_by_name(palace)
        result = tools["mempalace_recall"].invoke({
            "query": "LangChain room filter target",
            "room": "config",
            "limit": 5,
        })
        data = json.loads(result)
        assert len(data["results"]) >= 1
        assert all(r["room"] == "config" for r in data["results"])
        assert all(r["metadata"]["room"] == r["room"] for r in data["results"])
        assert data["results"][0]["explanation"]["status"] == "active"


class TestRestAPI:
    @pytest.fixture(autouse=True)
    def _check_fastapi(self, tmp_path):
        pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        from mempalace_evolve.adapters.rest_api import create_app

        self._create_app = create_app
        self._TestClient = TestClient
        # Smoke test: ensure TestClient routes correctly
        test_app = self._create_app(str(tmp_path / "rest-smoke"), wing="_smoke")
        client = self._TestClient(test_app)
        response = client.post("/remember", json={"content": "smoke", "room": "t"})
        assert response.status_code == 200, response.text

    def _make_client(self, tmp_palace):
        app = self._create_app(tmp_palace, wing="test_api")
        return self._TestClient(app)

    def test_create_app(self, tmp_palace):
        app = self._create_app(tmp_palace, wing="test_api")
        assert app is not None
        assert app.title == "MemPalace Evolve API"

    def test_health_endpoint(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"

    def test_remember_and_recall(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/remember", json={
            "content": "FastAPI handles the REST endpoints",
            "room": "architecture",
        })
        assert resp.status_code == 200
        assert resp.json()["status"] == "stored"

        resp = client.post("/recall", json={"query": "REST endpoints"})
        assert resp.status_code == 200
        assert resp.json()["count"] >= 1

    def test_remember_forwards_sdk_metadata(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/remember", json={
            "content": "REST adapter metadata test",
            "room": "config",
            "metadata": {"priority": "high"},
            "source": "rest-test-source",
            "ttl": 3600,
            "tags": ["rest", "agent"],
        })
        assert resp.status_code == 200
        drawer_id = resp.json()["drawer_id"]

        from mempalace_evolve.sdk import MemPalace
        palace = MemPalace(tmp_palace, wing="test_api")
        col = palace._get_collection()
        batch = col.get(ids=[drawer_id], include=["metadatas"])
        meta = batch["metadatas"][0]
        assert meta["priority"] == "high"
        assert meta["source_file"] == "rest-test-source"
        assert meta["tags"] == "rest,agent"
        assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

    def test_batch_remember_endpoint_forwards_metadata(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/remember/batch", json={"memories": [{
            "content": "REST batch metadata test",
            "room": "config",
            "metadata": {"priority": "high"},
            "source": "rest-batch-source",
            "ttl": 3600,
            "tags": ["rest", "batch"],
        }]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["stored"] == 1

        from mempalace_evolve.sdk import MemPalace
        palace = MemPalace(tmp_palace, wing="test_api")
        col = palace._get_collection()
        batch = col.get(where={"source_file": "rest-batch-source"}, include=["metadatas"])
        meta = batch["metadatas"][0]
        assert meta["priority"] == "high"
        assert meta["tags"] == "rest,batch"
        assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

    def test_batch_recall_endpoint_forwards_room_filter(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/remember/batch", json={"memories": [
            {"content": "REST batch recall target", "room": "config", "source": "rest-batch-config"},
            {"content": "REST batch recall target", "room": "decisions", "source": "rest-batch-decision"},
        ]})
        assert resp.status_code == 200

        resp = client.post("/recall/batch", json={
            "queries": ["REST batch recall target"],
            "room": "config",
            "limit": 5,
            "threshold": 1.0,
        })
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["results"]) == 1
        memories = data["results"][0]["memories"]
        assert len(memories) >= 1
        assert all(m["metadata"].get("room") == "config" for m in memories)

    def test_knowledge_graph(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/kg/add", json={
            "subject": "service",
            "predicate": "depends_on",
            "object": "database",
        })
        assert resp.status_code == 200

        resp = client.post("/kg/query/service")
        assert resp.status_code == 200
        assert len(resp.json()["relations"]) >= 1
        assert client.get("/stats").json()["kg_triples"] == 1

    def test_batch_forget_deletes_requested_memories_only(self, tmp_palace):
        client = self._make_client(tmp_palace)
        memories = [{"content": text} for text in ("Database", "Web server", "Keep this")]
        stored = client.post("/remember/batch", json={"memories": memories})
        assert stored.status_code == 200
        first, second, keep = stored.json()["ids"]

        deleted = client.post("/forget/batch", json={"drawer_ids": [first, second]})
        assert deleted.status_code == 200
        assert deleted.json() == {
            "results": [
                {"drawer_id": first, "status": "deleted"},
                {"drawer_id": second, "status": "deleted"},
            ],
            "count": 2,
        }
        remaining = client.get("/export").json()["memories"]
        assert [memory["id"] for memory in remaining] == [keep]
        assert client.post(f"/forget/{keep}").status_code == 200
        assert client.get("/stats").json()["total_memories"] == 0

    def test_invalid_input_rejected_before_writing_or_streaming(self, tmp_palace):
        client = self._make_client(tmp_palace)
        invalid_batch = [{"content": "Valid"}, {"content": "Invalid", "ttl": "bad"}]
        for path, payload in (
            ("/remember", {"content": "  "}),
            ("/remember", {"content": "Valid", "tags": [" "]}),
            ("/remember", {"content": "Valid", "ttl": True}),
            ("/remember/batch", {"memories": invalid_batch}),
            ("/recall", {"query": "test", "room": " "}),
            ("/recall/batch", {"queries": ["test", " "]}),
            ("/recall_stream", {"query": "test", "room": ""}),
        ):
            response = client.post(path, json=payload)
            assert response.status_code == 422, (path, response.text)
        assert client.get("/stats").json()["total_memories"] == 0

    def test_lifecycle_purge_endpoint(self, tmp_palace):
        client = self._make_client(tmp_palace)
        resp = client.post("/remember", json={
            "content": "Temporary REST lifecycle memory",
            "room": "general",
        })
        assert resp.status_code == 200
        drawer_id = resp.json()["drawer_id"]

        from mempalace_evolve.sdk import MemPalace
        palace = MemPalace(tmp_palace, wing="test_api")
        col = palace._get_collection()
        batch = col.get(ids=[drawer_id], include=["documents", "metadatas"])
        meta = batch["metadatas"][0]
        doc = batch["documents"][0]
        meta["last_accessed"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        meta["enhanced_importance"] = 0.0
        col.update(ids=[drawer_id], documents=[doc], metadatas=[meta])

        resp = client.post("/lifecycle/purge", json={"ttl_days": 1, "ttl_summary_days": 2})
        assert resp.status_code == 200
        data = resp.json()
        assert data["purged"] == 1
        assert drawer_id in data["purged_ids"]

    def test_lifecycle_compress_endpoint(self, tmp_palace):
        client = self._make_client(tmp_palace)
        contents = [
            "REST lifecycle compression item one. Extra detail.",
            "REST lifecycle compression item two. Extra detail.",
        ]
        drawer_ids = []
        for content in contents:
            resp = client.post("/remember", json={"content": content, "room": "archive_test"})
            assert resp.status_code == 200
            drawer_ids.append(resp.json()["drawer_id"])

        from mempalace_evolve.sdk import MemPalace
        palace = MemPalace(tmp_palace, wing="test_api")
        col = palace._get_collection()
        old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        batch = col.get(ids=drawer_ids, include=["documents", "metadatas"])
        for doc_id, doc, meta in zip(batch["ids"], batch["documents"], batch["metadatas"]):
            meta["last_accessed"] = old
            col.update(ids=[doc_id], documents=[doc], metadatas=[meta])

        resp = client.post("/lifecycle/compress", json={"compress_after_days": 1, "max_chars": 120})
        assert resp.status_code == 200
        data = resp.json()
        assert data["rooms_compressed"] >= 1
        assert data["drawers_archived"] >= 2


class TestMCPServer:
    @pytest.fixture
    def mcp_server(self, tmp_palace, monkeypatch):
        pytest.importorskip("fastmcp")
        from mempalace_evolve.adapters.mcp_server import create_mcp_server

        monkeypatch.delenv("MEMPALACE_WING", raising=False)
        return create_mcp_server(palace_path=tmp_palace, wing="test_mcp")

    @pytest.fixture
    def mcp_client(self, mcp_server):
        from fastmcp import Client

        return Client(mcp_server)

    @staticmethod
    def _tool_json(result):
        # Earlier FastMCP 2.x clients return a list of content blocks directly.
        blocks = getattr(result, "content", result)
        return json.loads(blocks[0].text)

    def test_create_mcp_server(self, mcp_server):
        assert mcp_server is not None
        assert mcp_server.name == "mempalace"

    async def test_mcp_tools_registered(self, mcp_client):
        async with mcp_client:
            tools = await mcp_client.list_tools()
            names = {tool.name for tool in tools}
            assert {"remember", "recall", "forget"}.issubset(names)
            assert {"batch_remember", "batch_recall", "batch_forget"}.issubset(names)
            assert {"purge_expired", "compress_old_memories", "consolidate"}.issubset(names)

    async def test_mcp_remember_forwards_sdk_metadata(self, tmp_palace, mcp_client):
        async with mcp_client:
            from mempalace_evolve.sdk import MemPalace

            result = await mcp_client.call_tool("remember", {
                "content": "MCP metadata forwarding test",
                "room": "config",
                "metadata": {"priority": "high"},
                "source": "mcp-test-source",
                "ttl": 3600,
                "tags": ["mcp", "agent"],
            })
            data = self._tool_json(result)
            assert data["stored"] is True

            palace = MemPalace(tmp_palace, wing="test_mcp")
            col = palace._get_collection()
            batch = col.get(ids=[data["id"]], include=["metadatas"])
            meta = batch["metadatas"][0]
            assert meta["priority"] == "high"
            assert meta["source_file"] == "mcp-test-source"
            assert meta["tags"] == "mcp,agent"
            assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

    async def test_mcp_batch_memory_tools(self, tmp_palace, mcp_client):
        async with mcp_client:
            from mempalace_evolve.sdk import MemPalace

            stored = await mcp_client.call_tool("batch_remember", {
                "memories": [
                    {
                        "content": "MCP batch target",
                        "room": "config",
                        "metadata": {"priority": "high"},
                        "source": "mcp-batch-config",
                        "ttl": 3600,
                        "tags": ["mcp", "batch"],
                    },
                    {
                        "content": "MCP batch target",
                        "room": "decisions",
                        "source": "mcp-batch-decision",
                    },
                ],
            })
            store_data = self._tool_json(stored)
            assert store_data["stored"] == 2

            palace = MemPalace(tmp_palace, wing="test_mcp")
            col = palace._get_collection()
            batch = col.get(where={"source_file": "mcp-batch-config"}, include=["metadatas"])
            meta = batch["metadatas"][0]
            assert meta["priority"] == "high"
            assert meta["tags"] == "mcp,batch"
            assert meta["expire_at"] > datetime.now(timezone.utc).timestamp()

            recalled = await mcp_client.call_tool("batch_recall", {
                "queries": ["MCP batch target"],
                "room": "config",
                "limit": 5,
            })
            recall_data = self._tool_json(recalled)
            memories = recall_data["results"][0]["memories"]
            assert len(memories) >= 1
            assert all(m["metadata"].get("room") == "config" for m in memories)
            assert all(m["room"] == m["metadata"]["room"] for m in memories)
            assert memories[0]["explanation"]["source"] == "mcp-batch-config"

            deleted = await mcp_client.call_tool("batch_forget", {
                "memory_ids": store_data["ids"],
            })
            delete_data = self._tool_json(deleted)
            assert delete_data["deleted"] == 2
            assert col.get(ids=store_data["ids"])["ids"] == []

    async def test_mcp_lifecycle_purge_tool(self, tmp_palace, mcp_client):
        async with mcp_client:
            from mempalace_evolve.sdk import MemPalace

            stored = await mcp_client.call_tool("remember", {
                "content": "Temporary MCP lifecycle memory",
                "room": "general",
            })
            drawer_id = self._tool_json(stored)["id"]

            palace = MemPalace(tmp_palace, wing="test_mcp")
            col = palace._get_collection()
            batch = col.get(ids=[drawer_id], include=["documents", "metadatas"])
            meta = batch["metadatas"][0]
            doc = batch["documents"][0]
            meta["last_accessed"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
            meta["enhanced_importance"] = 0.0
            col.update(ids=[drawer_id], documents=[doc], metadatas=[meta])

            result = await mcp_client.call_tool("purge_expired", {
                "ttl_days": 1,
                "ttl_summary_days": 2,
            })
            data = self._tool_json(result)
            assert data["purged"] == 1
            assert drawer_id in data["purged_ids"]
