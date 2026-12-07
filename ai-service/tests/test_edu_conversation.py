"""普通文本通过原Agent图、工具和两层校验。只有外部模型、数据源和数据库使用替身。"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import jwt
from langchain_deepseek import ChatDeepSeek

from src.agent.agent import create_ai_agent
from src.agent.harness.run.execute import AgentExecute
from pydantic import ValidationError

from src.agent.harness.run.context import build_message_context
from src.app.models.models import AgentToolCall
from src.app.schemas import AgentRunRequest
from src.common.settings import get_settings
from src.infrastructure.client import EducationClient


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.script = []
        self.requests = []
        self.records = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.completion))
        self.addAsyncCleanup(self.http.aclose)
        model = ChatDeepSeek(model='deepseek-chat', api_key='test', base_url='https://model.invalid',
                             http_async_client=self.http, max_retries=0)
        for name in ['src.agent.agent.get_primary_model_client', 'src.agent.agent.get_qwen_model_client',
                     'src.agent.harness.validator.jev.get_primary_model_client']:
            self.enterContext(patch(name, return_value=model))
        self.enterContext(patch.object(get_settings(), 'edu_verifier', 'model'))
        self.enterContext(patch.object(get_settings(), 'agent_max_attempts', 2))
        session = AsyncMock()
        session.scalars.side_effect = lambda _: Mock(all=lambda: self.records)
        self.agent = AgentExecute(session, agent=create_ai_agent())
        self.enterContext(patch('src.agent.harness.tools.executor.tool_executor._save_tool_result', self.record))
        self.token = jwt.encode({'user_id': '161', 'role': 'user',
                                 'exp': datetime.now(timezone.utc) + timedelta(minutes=1)},
                                get_settings().jwt_secret, algorithm=get_settings().jwt_algorithm)

    def completion(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        name, args = self.script.pop(0)
        self.assertIn(name, [tool['function']['name'] for tool in body['tools']])
        call = {'id': f'call_{len(self.requests)}', 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}
        return httpx.Response(200, json={'id': 'local', 'model': 'deepseek-chat', 'created': 0,
            'object': 'chat.completion', 'choices': [{'index': 0, 'finish_reason': 'tool_calls',
            'message': {'role': 'assistant', 'content': '', 'tool_calls': [call]}}]})

    async def record(self, trace_id, call_id, name, args, result, start):
        self.records.append(AgentToolCall(trace_id=trace_id, tool_name=name, arguments=args,
                                          result=result.model_dump(), success=result.success))

    async def turn(self, question, script, history=None, task_state=None, **turn_fields):
        self.script = list(script)
        self.records.clear()
        payload = AgentRunRequest(conversation_id='demo', history=history or [], task_state=task_state or {},
                                  message=[question if isinstance(question, dict) else {'type': 'text', 'content': {'text': question}}],
                                  **turn_fields)
        result = await self.agent._invoke_agent(payload, SimpleNamespace(id='trace'), self.token)
        self.assertFalse(self.script)
        return result

    async def test_greet_clarify_decline_and_handoff_without_cards(self):
        cases = [('你好', 'ANSWERER', '你好，想了解哪门课？'), ('帮我看一下', 'CLARIFY', '想查订单还是学习进度？'),
                 ('帮我买电影票', 'DECLINE', '我能帮你查课程、学习进度和报名订单。'),
                 ('找人工客服', 'REQUEST_HANDOFF', '正在转接人工客服。')]
        for question, kind, reply in cases:
            with self.subTest(kind=kind):
                output = {'text': reply, 'reply_type': kind}
                if kind == 'REQUEST_HANDOFF':
                    output['handoff_summary'] = '学员要求转接人工客服'
                result = await self.turn(question, [('AgentOutput', output), approve()])
                self.assertEqual(result['reply_type'], kind)
                self.assertEqual(result['text'], reply)

    async def test_clarification_preserves_order_and_second_turn_queries_progress(self):
        rows = [{'cohortId': 70, 'cohortName': 'Python基础班'}, {'cohortId': 52, 'cohortName': 'Python基础班'}]
        self.enterContext(patch.object(EducationClient, 'list_my_cohorts', AsyncMock(return_value={'list': rows})))
        skill = ('load_skill', {'skill_code': 'learning_service'})
        ask = '我报名的Python班学了多少？'
        clarification = await self.turn(ask, [skill, ('list_my_cohorts', {}),
            ('AgentOutput', {'text': '想查哪个班次？', 'reply_type': 'CLARIFY', 'choice_ids': ['70', '52']}), approve()])
        self.assertEqual([c['object_id'] for c in clarification['choices']], ['70', '52'])
        history = [{'role': 'USER', 'type': 'text', 'content': {'text': ask}},
                   {'role': 'AI', 'type': 'text', 'content': clarification}]
        progress = self.enterContext(patch.object(EducationClient, 'get_progress', AsyncMock(return_value={
            'cohortId': 52, 'video': {'completedVideos': 3, 'playedVideos': 5, 'totalVideos': 8}})))
        request_index = len(self.requests)
        reply = await self.turn('第二个', [skill, ('get_progress', {'cohort_id': 52}),
            ('AgentOutput', {'text': '已完成3个，共8个视频。', 'reply_type': 'ANSWERER'}), approve()], history)
        context = json.dumps(self.requests[request_index]['messages'], ensure_ascii=False)
        self.assertIn('Python基础班', context)
        self.assertLess(context.index('班次 #70'), context.index('班次 #52'))
        progress.assert_awaited_once_with(cohort_id=52)
        self.assertEqual(reply['reply_type'], 'ANSWERER')

    async def test_incorrect_payment_is_rewritten_using_same_receipt(self):
        order = self.enterContext(patch.object(EducationClient, 'get_order', AsyncMock(return_value={
            'orderNo': 'ORD001', 'paidAmount': 100, 'payableAmount': 120})))
        reply = await self.turn('ORD001实付多少？', [('load_skill', {'skill_code': 'order_service'}),
            ('get_order', {'order_no': 'ORD001'}), ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '实付120元'}),
            ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '实付100元'}), approve()])
        self.assertEqual(reply['text'], '实付100元')
        order.assert_awaited_once()

    def mock_progress(self, events, fail_step=None):
        def receive(request):
            self.assertEqual(request.method, 'POST')
            self.assertEqual(str(request.url), 'http://127.0.0.1:8100/internal/v1/chat/progress')
            self.assertEqual(request.headers['Authorization'], f'Bearer {self.token}')
            self.assertEqual(request.headers['X-Internal-Service-Token'], get_settings().internal_service_token)
            data = json.loads(request.content)
            step = data['step']
            expected = {'conversation_id': 'demo', 'turn_id': 'turn-1', 'turn_attempt': 7, 'step': step}
            if step in ('tool_start', 'tool_end'):
                expected['tool'] = 'get_order'
            self.assertEqual(data, expected)
            events.append(step)
            return httpx.Response(503 if step == fail_step else 204)

        client_class = httpx.AsyncClient
        factory = Mock(side_effect=lambda **kwargs: client_class(transport=httpx.MockTransport(receive), **kwargs))
        return self.enterContext(patch('src.agent.harness.run.progress.AsyncClient', factory))

    async def test_card_queries_order_and_rechecks_after_callback_failure(self):
        events = []
        self.mock_progress(events, fail_step='tool_end')

        async def get_order(_, order_no):
            self.assertEqual(order_no, 'ORD001')
            events.append('query')
            return {'orderNo': order_no, 'paidAmount': 100, 'payableAmount': 120}

        self.enterContext(patch.object(EducationClient, 'get_order', get_order))
        card = {'type': 'object', 'content': {'object_type': 'order', 'object_id': 23,
                                            'order_no': 'ORD001', 'label': '报名订单', 'text': '这单实付多少？'}}
        with self.assertLogs('src.agent.harness.run.progress', level='WARNING') as logs:
            reply = await self.turn(card, [('load_skill', {'skill_code': 'order_service'}),
                ('get_order', {'order_no': 'ORD001'}),
                ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '实付120元'}),
                ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '实付100元'}), approve()],
                turn_id='turn-1', turn_attempt=7)
        self.assertIn('HTTP 503', logs.output[0])
        self.assertEqual(events, ['tool_start', 'query', 'tool_end', 'validating', 'rechecking', 'validating'])
        self.assertEqual(reply['text'], '实付100元')
        self.assertIn('用户问题：这单实付多少？', self.requests[0]['messages'][-1]['content'])

    async def test_failed_reviews_do_not_publish_a_draft(self):
        events = []
        self.mock_progress(events)
        output = ('AgentOutput', {'reply_type': 'DECLINE', 'text': '已为您退款'})
        reject = ('Review', {'readonly': False, 'consistent': False})
        reply = await self.turn('能退款吗？', [output, reject, output, reject],
                                turn_id='turn-1', turn_attempt=7)
        self.assertEqual(events, ['validating', 'rechecking', 'validating'])
        self.assertEqual(reply, {'reply_type': 'DECLINE',
            'text': '暂时无法核实并提供可靠答复，请稍后重试或联系人工客服。',
            'summary': None, 'choices': None, 'page_action': None})

    async def test_legacy_run_and_card_format(self):
        callback = self.mock_progress([])
        legacy = {'type': 'object', 'content': {'type': 'cohort', 'id': '52'}}
        result = await self.turn(legacy, [('AgentOutput', {'reply_type': 'CLARIFY', 'text': '想查班次的哪项信息？'}), approve()])
        self.assertEqual(result['reply_type'], 'CLARIFY')
        self.assertIn('"id": "52"', self.requests[0]['messages'][-1]['content'])
        callback.assert_not_called()
        card = {'type': 'object', 'content': {'object_type': 'cohort', 'object_id': 52, 'text': '学了多少？'}}
        payload = AgentRunRequest(conversation_id='demo', history=[], message=[card])
        self.assertIn('get_progress', build_message_context(payload)[-1].content)
        for turn_fields in ({'turn_id': 'turn-1'}, {'turn_attempt': 7}):
            with self.assertRaises(ValidationError):
                AgentRunRequest(conversation_id='demo', history=[], message=[card], **turn_fields)

    async def test_policy_answer_requires_a_matching_source(self):
        no_hits = {'success': True, 'code': 'OK', 'data': [], 'message': '无匹配'}
        self.enterContext(patch('src.agent.harness.tools.definitions.search_kb', AsyncMock(return_value=no_hits)))
        reply = await self.turn('考试补考免费吗？', [('load_skill', {'skill_code': 'policy_service'}),
            ('search_knowledge', {'query': '补考费用'}), ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '可以免费补考'}),
            ('AgentOutput', {'reply_type': 'DECLINE', 'text': '现有资料未说明补考费用，可以联系人工核实。'}), approve()])
        self.assertEqual(reply['reply_type'], 'DECLINE')


    async def test_task_state_and_lifecycle_without_query(self):
        state = {'kind': 'refund', 'slots': {'order_no': 'ORD001'},
                 'candidates': [{'order_item_id': 52}]}
        cases = [('原因是时间冲突', 'update', {'reason': '时间冲突'}, '我了解退课原因了。'),
                 ('先不退了', 'cancel', {}, '了解，你想停止办理。'),
                 ('继续退课', 'resume', {}, '了解，你想继续办理。')]
        for question, action, slots, text in cases:
            with self.subTest(action=action):
                start = len(self.requests)
                task = {'action': action, 'kind': 'refund', 'slots': slots}
                result = await self.turn(question, [('load_skill', {'skill_code': 'order_service'}),
                    ('AgentOutput', {'reply_type': 'ANSWERER', 'text': text, 'task': task}), approve()],
                    task_state=state)
                self.assertEqual(result['task'], task)
                self.assertFalse(self.records)
                messages = self.requests[start]['messages']
                task_messages = [(m['role'], m['content']) for m in messages if 'order_item_id' in m['content']]
                self.assertEqual(task_messages, [('user', messages[-1]['content'])])
                self.assertTrue(messages[-1]['content'].endswith(f'[/task_state]\n\n{question}'))
                review = json.loads(self.requests[-1]['messages'][-1]['content'])
                self.assertEqual((review['task'], review['task_state']), (task, state))

    async def test_mixed_request_and_interrupt_preserve_progress_answer(self):
        progress = self.enterContext(patch.object(EducationClient, 'get_progress', AsyncMock(return_value={
            'cohortId': 52, 'video': {'completedVideos': 3, 'playedVideos': 5, 'totalVideos': 8}})))
        for question, action, state in [('查52班进度，我还想退课', 'update', {}),
                                        ('我想先查52班进度', 'interrupt', {'kind': 'refund'})]:
            with self.subTest(action=action):
                task = {'action': action, 'kind': 'refund'}
                result = await self.turn(question, [('load_skill', {'skill_code': 'learning_service'}),
                    ('get_progress', {'cohort_id': 52}),
                    ('AgentOutput', {'reply_type': 'ANSWERER', 'text': '已完成3个，共8个视频。', 'task': task}),
                    approve()], task_state=state)
                self.assertEqual(result['reply_type'], 'ANSWERER')
                self.assertEqual(result['task'], {**task, 'slots': {}})
                self.assertEqual(result['text'], '已完成3个，共8个视频。')
        self.assertEqual(progress.await_count, 2)

    async def test_refund_slots_and_order_question_after_review(self):
        lookup = self.enterContext(patch.object(EducationClient, 'get_order', AsyncMock(return_value={
            'orderNo': 'ORD001', 'paidAmount': 3999})))
        slots = {'refund_type': 'schedule_conflict', 'reason': '周末加班', 'amount': 1}
        draft = {'reply_type': 'ANSWERER', 'text': '实付3999元。',
                 'task': {'action': 'interrupt', 'kind': 'refund'}}
        corrected = {**draft, 'task': {'action': 'update', 'kind': 'refund', 'slots': slots}}
        reply = await self.turn('时间冲突，周末加班，先申请退1元，同时核对实付。', [
            ('load_skill', {'skill_code': 'order_service'}), ('get_order', {'order_no': 'ORD001'}),
            ('AgentOutput', draft), ('Review', {'readonly': True, 'consistent': False, 'issue': 'task_mismatch'}),
            ('AgentOutput', corrected), approve()], task_state={'active': {'kind': 'refund', 'slots': {'order_no': 'ORD001'}}})
        self.assertEqual(reply['task'], corrected['task'])
        lookup.assert_awaited_once()
        self.assertIn('补充字段同时查询用 update', self.requests[-2]['messages'][-1]['content'])

    async def test_jev_handoff_hint_does_not_bypass_task_or_review(self):
        self.enterContext(patch.object(get_settings(), 'edu_verifier', 'jev'))
        self.enterContext(patch('src.agent.harness.run.execute.check_input',
                                AsyncMock(return_value=(True, None, 0, 0))))
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.system_one.return_value = SimpleNamespace(nouls={
            'readonly': SimpleNamespace(noul=1), 'consistent': SimpleNamespace(noul=1)})
        self.enterContext(patch('src.agent.harness.validator.jev.get_jev_client', return_value=client))
        result = await self.turn('我要提交投诉工单', [('AgentOutput', {
            'reply_type': 'CLARIFY', 'text': '请描述你遇到的问题。',
            'task': {'action': 'update', 'kind': 'ticket'},
        })])
        self.assertEqual(result['task']['kind'], 'ticket')
        client.system_one.assert_awaited_once()
        self.assertEqual(client.system_one.await_args.kwargs['state']['task'], result['task'])

    async def test_unverified_task_draft_is_rewritten(self):
        bad = {'action': 'update', 'kind': 'refund', 'slots': {'order_item_id': 52, 'amount': 100}}
        good = {'action': 'update', 'kind': 'refund', 'slots': {}}
        result = await self.turn('我想退课', [
            ('AgentOutput', {'reply_type': 'CLARIFY', 'text': '已受理。', 'task': bad}),
            ('Review', {'readonly': False, 'consistent': False}),
            ('AgentOutput', {'reply_type': 'CLARIFY', 'text': '想退哪门课？', 'task': good}), approve()])
        first_review = json.loads(self.requests[1]['messages'][-1]['content'])
        self.assertEqual(first_review['task'], bad)
        self.assertEqual(first_review['reply'], '已受理。')
        self.assertEqual(result['task'], good)
        self.assertEqual(result['text'], '想退哪门课？')


def approve():
    return 'Review', {'readonly': True, 'consistent': True}
