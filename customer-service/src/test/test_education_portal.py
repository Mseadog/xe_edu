"""Identity and resource-ownership regressions at the portal boundary, without a VM."""
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def portal(monkeypatch):
    # The module also registers the chat worker. TestClient without lifespan tests HTTP only.
    for key, value in {"DEMO_LOGIN_ENABLED": "true", "API_HOST": "127.0.0.1",
                       "DATABASE_URL": "postgresql+psycopg://localhost/test_portal",
                       "REDIS_URL": "redis://localhost/0", "JWT_SECRET": "a" * 40,
                       "JWT_ALGORITHM": "HS256", "INTERNAL_SERVICE_TOKEN": "test-internal",
                       "EDU_SERVICE_TOKEN": "test-upstream"}.items():
        monkeypatch.setenv(key, value)
    from src.common.settings import get_settings
    get_settings.cache_clear()
    from src.app.app import app
    from src.app.dependecies import get_education_service
    from src.app.services.education import EducationService
    from src.infrastructure.education import EducationClient

    def upstream(request):
        assert request.headers['X-Internal-Token'] == 'test-upstream'
        if request.url.path == '/internal/demo-users':
            return httpx.Response(200, json={'users': [
                {'id': '11', 'name': '学员甲', 'role': 'user'},
                {'id': '12', 'name': '学员乙', 'role': 'user'},
                {'id': 'staff_demo', 'name': '客服', 'role': 'staff'},
            ]})
        if request.url.path == '/api/v1/orders/91':
            if request.headers['X-User-Id'] == '11':
                return httpx.Response(200, json={'code': 0, 'data': {'orderId': 91}})
            return httpx.Response(404)
        raise AssertionError(request.url.path)

    async def stub():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            yield EducationService(EducationClient(client))

    app.dependency_overrides[get_education_service] = stub
    try:
        yield TestClient(app, base_url='http://127.0.0.1:8100', client=('127.0.0.1', 51000))
    finally:
        app.dependency_overrides.pop(get_education_service)
        get_settings.cache_clear()


def bearer(portal, user_id):
    response = portal.post('/api/v1/auth/demo-token', json={'user_id': user_id})
    assert response.status_code == 200
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


def test_order_visibility_comes_from_signed_identity(portal):
    path = '/api/v1/edu/orders/91'
    assert portal.get(path, headers=bearer(portal, '11')).json() == {'orderId': 91}
    assert portal.get(path, headers={**bearer(portal, '12'), 'X-User-Id': '11'}).status_code == 404
    assert portal.get(path, headers=bearer(portal, 'staff_demo')).status_code == 403
    assert portal.get(path).status_code == 401


def test_demo_scope_and_expiry(portal):
    url = '/api/v1/auth/demo-token'
    assert portal.post(url, json={'user_id': '11', 'role': 'admin'}).status_code == 422
    assert portal.post(url, json={'user_id': 'unknown'}).status_code == 404
    assert portal.post(url, json={'user_id': '11'}, headers={'Origin': 'https://example.invalid'}).status_code == 403
    expired = jwt.encode({'user_id': '11', 'role': 'user', 'exp': datetime.now(timezone.utc) - timedelta(seconds=1)}, 'a' * 40, algorithm='HS256')
    assert portal.get('/api/v1/edu/orders/91', headers={'Authorization': 'Bearer ' + expired}).status_code == 401


def test_expiry_closes_existing_realtime_subscription(portal, monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from starlette.websockets import WebSocketDisconnect
    from src.app.routers import realtime

    class Subscription:
        async def subscribe(self, channel):
            assert channel == 'staff'

        async def listen(self):
            while True:
                await asyncio.sleep(10)
                yield {'type': 'message', 'data': 'event'}

    @asynccontextmanager
    async def pubsub():
        yield Subscription()

    monkeypatch.setattr(realtime.redis_client, 'pubsub', pubsub)
    token = bearer(portal, 'staff_demo')['Authorization'][7:]
    # Authentication succeeds, then the subscription reaches its expiry time.
    monkeypatch.setattr(realtime, 'time', lambda: datetime.now(timezone.utc).timestamp() + 3601)
    with portal.websocket_connect('/api/v1/realtime') as ws:
        ws.send_json({'token': token})
        assert ws.receive_json() == {'event_type': 'connected'}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1008
