import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import jwt

from src.agent.harness.tools import definitions
from src.agent.harness.tools.catelog import TOOL_CATALOG


class EducationToolsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings = SimpleNamespace(edu_base_url="http://edu.test/", edu_service_token="internal",
                                   edu_timeout_seconds=2, jwt_secret="a" * 40, jwt_algorithm="HS256")
        for target in ("src.infrastructure.client.get_settings", "src.app.services.auth.get_settings"):
            self.enterContext(patch(target, return_value=settings))
        token = jwt.encode({"user_id": "10", "role": "user",
                            "exp": datetime.now(timezone.utc) + timedelta(minutes=1)}, settings.jwt_secret)
        self.runtime = SimpleNamespace(context=SimpleNamespace(access_token=token, trace_id="trace"),
                                       tool_call_id="call")
        self.save = self.enterContext(patch.object(definitions.tool_executor, "_save_tool_result", new_callable=AsyncMock))

    async def invoke(self, name, **kwargs):
        return json.loads(await getattr(definitions, name).coroutine(runtime=self.runtime, **kwargs))

    def upstream(self, handler):
        client = httpx.AsyncClient
        self.enterContext(patch("src.infrastructure.client.httpx.AsyncClient", side_effect=lambda **kwargs:
                                client(transport=httpx.MockTransport(handler), **kwargs)))

    async def test_order_matches_exact_number_on_second_page_and_strips_pii(self):
        paths = []

        def handle(request):
            self.assertEqual(request.headers["X-User-Id"], "10")
            self.assertEqual(request.headers["X-Internal-Token"], "internal")
            self.assertNotIn("Authorization", request.headers)
            paths.append((request.url.path, request.url.params.get("pageNo")))
            if request.url.path == "/api/v1/orders":
                page = int(request.url.params["pageNo"])
                row = {"orderNo": "ORD1234", "orderId": 80} if page == 1 else {"orderNo": "ORD123", "orderId": 81}
                data = {"list": [row], "pageNo": page, "pageSize": 20, "total": 21}
            else:
                self.assertEqual(request.url.path, "/api/v1/orders/81")
                data = {"orderNo": "ORD123", "paidAmount": 100, "phone": "private",
                        "items": [{"cohortId": 5, "itemName": "Python", "studentId": 10}],
                        "paymentSummary": {"paidAt": "2026-01-01", "payer": "private"}}
            return httpx.Response(200, json={"code": 0, "data": data})

        self.upstream(handle)
        result = await self.invoke("get_order", order_no=" ORD123 ")
        self.assertEqual(paths, [("/api/v1/orders", "1"), ("/api/v1/orders", "2"), ("/api/v1/orders/81", None)])
        self.assertEqual(result["data"], {"orderNo": "ORD123", "paidAmount": 100,
                                         "items": [{"cohortId": 5, "itemName": "Python"}],
                                         "paymentSummary": {"paidAt": "2026-01-01"}})
        self.assertEqual(self.save.call_args.args[:4], ("trace", "call", "get_order", {"order_no": " ORD123 "}))
        self.assertEqual(self.save.call_args.args[4].model_dump(), result)

    async def test_hidden_progress_and_invalid_token(self):
        requests = []

        def handle(request):
            requests.append(request)
            return httpx.Response(404)

        self.upstream(handle)
        result = await self.invoke("get_progress", cohort_id=42)
        self.assertEqual((result["success"], result["code"], result["data"]), (False, "NOT_FOUND", None))
        self.assertEqual(requests[0].url.path, "/api/v1/me/cohorts/42/progress")
        self.runtime.context.access_token += "bad"
        result = await self.invoke("list_orders")
        self.assertEqual(result["code"], "TOOL_CALL_FAILED")
        self.assertEqual(len(requests), 1)

    async def test_progress_preserves_server_denominators(self):
        progress = {"attendance": {"totalSessions": 12, "presentCount": 1, "absentCount": 2},
                    "video": {"totalVideos": 9, "completedVideos": 1},
                    "homework": {"totalHomeworks": 8, "submittedCount": 2},
                    "exam": {"totalExams": 3, "submittedCount": 1, "averageScore": None}}
        self.upstream(lambda request: httpx.Response(200, json={"code": 0, "data": progress}))
        result = await self.invoke("get_progress", cohort_id=42)
        self.assertEqual(result["data"], {"cohortId": 42, **progress})

    async def test_catalog_and_knowledge_contract(self):
        self.assertEqual({tool.name for tool in TOOL_CATALOG.get_agent_tools()}, {
            "search_courses", "get_course", "get_cohort", "list_my_cohorts", "get_progress",
            "list_orders", "get_order", "load_skill", "search_knowledge",
        })
        expected = {"success": True, "code": "OK", "message": "found",
                    "data": [{"source": "policy", "content": "policy text"}]}
        with patch.object(definitions, "search_kb", new=AsyncMock(return_value=expected)) as search:
            self.assertEqual(await self.invoke("search_knowledge", query="policy"), expected)
            search.assert_awaited_once_with("policy")
