import unittest
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import FastAPI, HTTPException

from src.agent.harness.run.execute import AgentExecute
from src.app.dependencies import get_admin_service, require_admin
from src.app.models.models import AgentToolCall, AgentTrace
from src.app.routers.admin import router
from src.app.schemas import AgentRunRequest
from src.app.services.admin import AdminService


class RunAuditTests(unittest.IsolatedAsyncioTestCase):
    async def test_audit_exists_at_each_commit_without_changing_response(self):
        for failure, fields in ((False, {'turn_id': 'turn_1', 'turn_attempt': 2}),
                                (True, {'turn_id': 'turn_1', 'turn_attempt': 3}),
                                (False, {})):
            with self.subTest(failure=failure, fields=fields):
                session = Mock()
                snapshots = []

                async def commit():
                    trace = session.add.call_args.args[0]
                    snapshots.append((trace.status, trace.result))

                session.commit = AsyncMock(side_effect=commit)
                runner = AgentExecute(session, agent=None)
                reply = {'reply_type': 'ANSWERER', 'text': 'result'}
                runner._invoke_agent = AsyncMock(return_value=reply,
                                                 side_effect=RuntimeError('private') if failure else None)
                payload = AgentRunRequest(conversation_id='conv', message=[], history=[], **fields)
                if failure:
                    with self.assertLogs(level='ERROR'), self.assertRaises(HTTPException):
                        await runner.start_run(payload, 'token')
                else:
                    self.assertEqual(await runner.start_run(payload, 'token'), reply)
                self.assertEqual(snapshots[0], ('RUNNING', {'audit': fields} if fields else None))
                self.assertEqual(snapshots[1][0], 'FAILED' if failure else 'COMPLETED')
                self.assertEqual(snapshots[1][1].get('audit'), fields or None)

    async def test_admin_routes_project_turns_and_tool_evidence(self):
        trace = AgentTrace(id='trace', conversation_id='conv', model_name='model', status='COMPLETED',
                           result={'audit': {'turn_id': 'turn_1', 'turn_attempt': 2},
                                   'reply_type': 'ANSWERER', 'text': 'private model content'})
        legacy = AgentTrace(id='legacy', conversation_id='conv', model_name='model', status='FAILED',
                            result={'error_type': 'RuntimeError', 'text': 'private exception'})

        def tool(name, success, code, data):
            return AgentToolCall(tool_call_id=name, tool_name=name, arguments={}, success=success,
                                 result={'code': code, 'message': 'private tool message', 'data': data})

        calls = [tool('get_order', True, 'OK', {'orderNo': 'ORD123', 'paidAmount': '39.99', 'phone': 'private phone'}),
                 tool('get_progress', True, 'OK', {'cohortId': 737, 'video': {'totalVideos': 30,
                     'completedVideos': 3, 'playedVideos': 8, 'extra': 'private video'}}),
                 tool('get_order', False, 'NOT_FOUND', {'paidAmount': 39}),
                 tool('search_knowledge', True, 'OK', [{'content': 'private policy'}])]
        session = Mock()
        session.get = AsyncMock(side_effect=lambda _, key: {'trace': trace, 'legacy': legacy}[key])
        session.scalars = AsyncMock(side_effect=[Mock(all=Mock(return_value=rows))
                                                for rows in ([trace, legacy], calls, [])])
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[require_admin] = lambda: None
        app.dependency_overrides[get_admin_service] = lambda: AdminService(session)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            listing, detail, old = [await client.get('/api/v1/runs' + suffix)
                                    for suffix in ('', '/trace', '/legacy')]
        for response in (listing, detail, old):
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('private', response.text)
        for run in (listing.json()[0], detail.json()['run']):
            self.assertEqual((run['conversation_id'], run['turn_id'], run['turn_attempt']), ('conv', 'turn_1', 2))
        for run in (listing.json()[1], old.json()['run']):
            self.assertIsNone(run['turn_id'])
            self.assertIsNone(run['turn_attempt'])
        self.assertEqual([(row['success'], row['code'], row['evidence']) for row in detail.json()['tool_calls']], [
            (True, 'OK', {'orderNo': 'ORD123', 'paidAmount': '39.99'}),
            (True, 'OK', {'cohortId': 737, 'video': {'totalVideos': 30, 'completedVideos': 3, 'playedVideos': 8}}),
            (False, 'NOT_FOUND', {}),
            (True, 'OK', {}),
        ])
