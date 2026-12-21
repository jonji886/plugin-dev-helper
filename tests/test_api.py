import asyncio
import os
import json
import tempfile
import unittest
from pathlib import Path

import httpx

import app.main as main
from app.metrics_store import MetricsStore


class FakeSessionManager:
    def __init__(self):
        self.sessions = {"a1b2c3d4": [{"role": "user", "content": "旧消息"}]}

    def get_history(self, session_id):
        return self.sessions.get(session_id, [])

    def get_all_sessions(self):
        return [{"id": session_id, "message_count": len(messages), "last_message": ""}
                for session_id, messages in self.sessions.items()]

    def delete_session(self, session_id):
        self.sessions.pop(session_id, None)

    def clear_all_sessions(self):
        self.sessions.clear()


class FakeAgentRunner:
    def __init__(self):
        self.session_manager = FakeSessionManager()

    def chat(self, query, session_id=None, request_id=None, images=None):
        return {
            "answer": query,
            "session_id": session_id or "a1b2c3d4",
            "intent": "general",
            "retrieved_count": 1,
            "model_role": "main",
            "image_count": len(images or []),
            "citations": [{
                "id": "IDP.Miniapp.exit",
                "source": "index.d.ts",
                "sdk_version": "1.83.0",
                "start_line": 10,
                "end_line": 12,
            }],
        }


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._previous_admin_api_enabled = os.environ.get("ADMIN_API_ENABLED")
        os.environ["ADMIN_API_ENABLED"] = "true"

    def tearDown(self):
        if self._previous_admin_api_enabled is None:
            os.environ.pop("ADMIN_API_ENABLED", None)
        else:
            os.environ["ADMIN_API_ENABLED"] = self._previous_admin_api_enabled

    def test_chat_returns_structured_citations_and_clear_all_removes_sessions(self):
        previous_runner = main.agent_runner
        previous_metrics_store = main.metrics_store
        main.agent_runner = FakeAgentRunner()

        with tempfile.TemporaryDirectory() as directory:
            main.metrics_store = MetricsStore(Path(directory) / "app.sqlite3")

            async def request():
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    chat_response = await client.post("/api/chat", json={
                        "query": "如何退出？", "session_id": "a1b2c3d4"
                    })
                    feedback_response = await client.post("/api/chat/feedback", json={
                        "request_id": chat_response.json()["request_id"], "helpful": True
                    })
                    metrics_response = await client.get("/api/metrics")
                    negative_feedback_response = await client.post("/api/chat/feedback", json={
                        "request_id": chat_response.json()["request_id"],
                        "helpful": False,
                        "comment": "需要补充示例",
                    })
                    duplicate_feedback_response = await client.post("/api/chat/feedback", json={
                        "request_id": chat_response.json()["request_id"],
                        "helpful": False,
                        "reason": "incomplete",
                        "comment": "重复提交",
                    })
                    missing_feedback_response = await client.post("/api/chat/feedback", json={
                        "request_id": "missing-trace", "helpful": False,
                    })
                    invalid_reason_response = await client.post("/api/chat/feedback", json={
                        "request_id": chat_response.json()["request_id"],
                        "helpful": False, "reason": "not-a-reason",
                    })
                    badcases_response = await client.get("/api/badcases")
                    failures_response = await client.get("/api/metrics/failures?limit=10")
                    clear_response = await client.delete("/api/chat/history")
                    invalid_response = await client.get("/api/chat/history?session_id=invalid")
                    return (
                        chat_response, feedback_response, metrics_response,
                        negative_feedback_response, duplicate_feedback_response,
                        missing_feedback_response, invalid_reason_response,
                        badcases_response, failures_response,
                        clear_response, invalid_response,
                    )

            try:
                (
                    chat_response, feedback_response, metrics_response,
                    negative_feedback_response, duplicate_feedback_response,
                    missing_feedback_response, invalid_reason_response,
                    badcases_response, failures_response,
                    clear_response, invalid_response,
                ) = asyncio.run(request())
                self.assertEqual(chat_response.status_code, 200)
                self.assertEqual(chat_response.json()["citations"][0]["id"], "IDP.Miniapp.exit")
                self.assertEqual(feedback_response.status_code, 204)
                self.assertEqual(feedback_response.content, b"")
                self.assertEqual(metrics_response.json()["helpful_rate"], 1.0)
                self.assertEqual(negative_feedback_response.status_code, 204)
                self.assertEqual(duplicate_feedback_response.status_code, 204)
                self.assertEqual(missing_feedback_response.status_code, 404)
                self.assertEqual(invalid_reason_response.status_code, 422)
                self.assertEqual(len(badcases_response.json()), 1)
                self.assertEqual(badcases_response.json()[0]["created_at"] != "", True)
                self.assertEqual(failures_response.status_code, 200)
                self.assertEqual(failures_response.json()[0]["failure_reasons"], ["negative_feedback"])
                self.assertEqual(failures_response.json()[0]["feedback_comment"], "重复提交")
                self.assertEqual(clear_response.status_code, 200)
                self.assertEqual(main.agent_runner.session_manager.sessions, {})
                self.assertEqual(invalid_response.status_code, 400)
            finally:
                main.agent_runner = previous_runner
                main.metrics_store = previous_metrics_store

    def test_chat_accepts_bounded_image_data_url(self):
        previous_runner = main.agent_runner
        previous_metrics_store = main.metrics_store
        main.agent_runner = FakeAgentRunner()
        with tempfile.TemporaryDirectory() as directory:
            main.metrics_store = MetricsStore(Path(directory) / "app.sqlite3")

            async def request():
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    return await client.post("/api/chat", json={
                        "query": "分析这张图", "images": ["data:image/png;base64,AAAA"]
                    })

            try:
                response = asyncio.run(request())
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["image_count"], 1)
            finally:
                main.agent_runner = previous_runner
                main.metrics_store = previous_metrics_store

    def test_chat_rejects_invalid_image_url(self):
        previous_runner = main.agent_runner
        main.agent_runner = FakeAgentRunner()
        try:
            async def request():
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    return await client.post("/api/chat", json={
                        "query": "分析", "images": ["http://example.com/a.png"]
                    })

            response = asyncio.run(request())
            self.assertEqual(response.status_code, 400)
        finally:
            main.agent_runner = previous_runner



    def test_badcase_promotion_requires_human_gold_annotation(self):
        previous_metrics_store = main.metrics_store
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "regression.json"
            main.metrics_store = MetricsStore(root / "app.sqlite3", dataset)
            main.metrics_store.record_request({
                "request_id": "badcase-trace", "session_id": "session-1",
                "query": "Which exit API?", "answer": "Wrong.Api", "status": "success",
                "retrieved_documents": ["Wrong.Api"],
            })
            main.metrics_store.record_feedback("badcase-trace", False, "wrong source", "retrieval_wrong")
            badcase_id = main.metrics_store.list_badcases()[0]["id"]

            async def request():
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    missing_gold = await client.patch(
                        f"/api/badcases/{badcase_id}", json={"status": "PROMOTED"}
                    )
                    promoted = await client.patch(
                        f"/api/badcases/{badcase_id}", json={
                            "status": "PROMOTED",
                            "expected_answer": "Use IDP.Miniapp.exit to exit the plugin.",
                            "reference_docs": ["IDP.Miniapp.exit"],
                        }
                    )
                    return missing_gold, promoted

            try:
                missing_gold, promoted = asyncio.run(request())
                self.assertEqual(missing_gold.status_code, 422)
                self.assertEqual(promoted.status_code, 200)
                case = json.loads(dataset.read_text(encoding="utf-8"))[0]
                self.assertEqual(case["reference_docs"], ["IDP.Miniapp.exit"])
                self.assertNotIn("Wrong.Api", case["reference_docs"])
            finally:
                main.metrics_store = previous_metrics_store


    def test_answer_fallback_with_error_type_is_recorded_as_failed_metric(self):
        previous_runner = main.agent_runner
        previous_metrics_store = main.metrics_store

        class FailedAgentRunner(FakeAgentRunner):
            def chat(self, query, session_id=None, request_id=None, images=None):
                result = super().chat(query, session_id, request_id, images)
                result["answer"] = "回答生成失败；以下是知识库兜底信息。"
                result["error_type"] = "TimeoutError"
                return result

        main.agent_runner = FailedAgentRunner()
        with tempfile.TemporaryDirectory() as directory:
            main.metrics_store = MetricsStore(Path(directory) / "app.sqlite3")

            async def request():
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    response = await client.post("/api/chat", json={"query": "SDK 问题"})
                    return response, await client.get("/api/metrics")

            try:
                response, metrics = asyncio.run(request())
                self.assertEqual(response.status_code, 200)
                self.assertEqual(metrics.json()["successful_requests"], 0)
                self.assertEqual(metrics.json()["failed_requests"], 1)
            finally:
                main.agent_runner = previous_runner
                main.metrics_store = previous_metrics_store

if __name__ == "__main__":
    unittest.main()
