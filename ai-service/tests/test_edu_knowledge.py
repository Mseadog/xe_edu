from contextlib import asynccontextmanager
import unittest
from unittest.mock import AsyncMock, Mock, patch

from src.agent.harness.tools.executor import ToolResult
from src.app.models.models import KnowledgeChunk
from src.app.services.admin import search_kb


class KnowledgeSearchTests(unittest.IsolatedAsyncioTestCase):
    async def search(self, query, chunks):
        session = AsyncMock()
        session.scalars.return_value = Mock(all=Mock(return_value=chunks))

        @asynccontextmanager
        async def session_factory():
            yield session

        with patch("src.app.services.admin.async_session_factory", session_factory):
            return ToolResult.model_validate(await search_kb(query))

    async def test_ranks_multiple_documents_and_returns_original_excerpts(self):
        chunks = [
            KnowledgeChunk(file_name="图书馆.pdf", content="图书馆周末开放。"),
            KnowledgeChunk(file_name="宿舍说明.pdf", content="宿舍申请结束后统一分配。"),
            KnowledgeChunk(
                file_name="新生指南.pdf",
                content="欢迎新生。宿舍申请须在迎新系统提交，申请时间以校内通知为准。",
            ),
        ]
        result = await self.search("请问宿舍申请怎么在迎新系统提交？", chunks)
        self.assertTrue(result.success)
        self.assertEqual(result.code, "OK")
        self.assertEqual(result.data, [
            {"source": "新生指南.pdf", "content": "宿舍申请须在迎新系统提交，申请时间以校内通知为准。"},
            {"source": "宿舍说明.pdf", "content": "宿舍申请结束后统一分配。"},
        ])

    async def test_no_match_blank_or_empty_collection(self):
        chunks = [KnowledgeChunk(file_name="校内地图.pdf", content="图书馆在教学楼东侧。")]
        for query, rows in [("学费缴纳截止日期？", chunks), ("请问？", chunks), ("图书馆", [])]:
            with self.subTest(query=query):
                result = await self.search(query, rows)
                self.assertTrue(result.success)
                self.assertEqual(result.data, [])

    async def test_retrieves_stored_education_material_not_live_or_invented_facts(self):
        chunks = [KnowledgeChunk(file_name="课程手册.pdf", content="选课时间以教务处通知为准。")]
        result = await self.search("选课时间是什么时候？", chunks)
        self.assertEqual(result.data, [{"source": "课程手册.pdf", "content": "选课时间以教务处通知为准。"}])
        for query in ["我的订单物流进度", "平台退货政策", "我的考试成绩"]:
            with self.subTest(query=query):
                self.assertEqual((await self.search(query, chunks)).data, [])
