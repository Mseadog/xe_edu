import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from src.app.services.education_operations import EducationOperations
from src.infrastructure.education import EducationClient


REFUND = {"order_no": "ORD001", "order_item_id": "5", "refund_type": "personal_reason",
          "reason": "调整学习计划", "amount": "10.50"}
TICKET = {"order_no": "ORD001", "order_item_id": 5, "ticket_type": "after_sales",
          "description": "无法打开课程", "student_id": 999}
ITEM = {"orderItemId": 5, "studentId": 23, "itemName": "编程班", "refundableAmount": 12.50}


def ok(data):
    return httpx.Response(200, json={"code": 0, "data": data})


def page(rows, number=1, total=None):
    return ok({"list": rows, "pageNo": number, "pageSize": 1, "total": len(rows) if total is None else total})


def orders(request, items=None):
    if request.url.path == "/api/v1/orders":
        number = int(request.url.params["pageNo"])
        assert request.method == "GET" and number in (1, 2)
        return page([{"orderId": number, "orderNo": "ORD0011" if number == 1 else "ORD001"}], number, 2)
    assert request.method == "GET" and request.url.path == "/api/v1/orders/2"
    return ok({"orderId": 2, "orderNo": "ORD001", "items": [ITEM] if items is None else items})


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr("src.infrastructure.education.get_settings", lambda: SimpleNamespace(
        edu_base_url="https://edu.test", edu_service_token="test-upstream"))

    def execute(handler, scenario):
        def upstream(request):
            assert request.headers["X-User-Id"] == "11"
            assert request.headers["X-Internal-Token"] == "test-upstream"
            return handler(request)

        async def call():
            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
                await scenario(EducationOperations(EducationClient(http)))

        asyncio.run(call())

    return execute


def test_prepare_exact_order_on_second_page_and_validate_amount(run):
    async def scenario(ops):
        result = await ops.prepare("11", "refund", REFUND)
        assert result["card"] == dict(REFUND, order_item_id=5, item_name="编程班")
        for invalid in ("12.51", "NaN", "1.001"):
            result = await ops.prepare("11", "refund", dict(REFUND, amount=invalid))
            assert result["card"] is None and "12.50" in result["prompt"]
        assert (await ops.prepare("11", "refund", dict(REFUND, order_no="ORD002")))["card"] is None

    run(orders, scenario)


def test_multiple_items_require_selection(run):
    async def scenario(ops):
        result = await ops.prepare("11", "refund", dict(REFUND, order_item_id=None))
        assert result["card"] is None
        assert result["candidates"] == [
            {"field": "order_item_id", "value": 5, "label": "编程班（5）"},
            {"field": "order_item_id", "value": 6, "label": "编程班（6）"},
        ]

    run(lambda request: orders(request, [ITEM, dict(ITEM, orderItemId=6)]), scenario)


def test_refund_ticket_prioritizes_verified_items_and_requires_selection(run):
    def handler(request):
        if request.url.path == "/api/v1/refund-requests":
            n = int(request.url.params["pageNo"])
            rows = [{"refundRequestId": 7, "refundNo": "RF7"},
                    {"refundRequestId": 8, "refundNo": "RF8", "orderItemId": 9},
                    {"refundRequestId": 9, "refundNo": "RF9", "orderItemId": 5}]
            return page([rows[n - 1]], n, len(rows))
        if request.method == "POST":
            assert request.url.path == "/api/v1/service-tickets"
            assert request.headers["Idempotency-Key"] == "task-2"
            payload = json.loads(request.content)
            assert payload["studentId"] == 23
            assert payload["orderItemId"] == 5 and payload["refundRequestId"] == 9
            return ok({"ticketId": 1, "ticketNo": "TK1"})
        return orders(request)

    async def scenario(ops):
        slots = dict(TICKET, ticket_type="refund")
        for value in (None, 8, 999):
            result = await ops.prepare("11", "ticket", dict(slots, refund_request_id=value))
            assert result["card"] is None
            assert result["candidates"] == [
                {"field": "refund_request_id", "value": 9, "label": "RF9"},
                {"field": "refund_request_id", "value": 7, "label": "RF7（提交时由教育服务核对明细）"},
            ]
        result = await ops.prepare("11", "ticket", dict(slots, refund_request_id=9))
        assert "student_id" not in result["card"]
        assert await ops.submit("11", "ticket", result["card"], "task-2") == {"number": "TK1", "ticketId": 1}

    run(handler, scenario)


def test_refund_retry_reuses_operation_id_and_payload(run):
    sends = []

    def handler(request):
        if request.method == "GET":
            assert not sends
            return orders(request)
        assert request.method == "POST" and request.url.path == "/api/v1/order-items/5/refund-requests"
        sends.append((request.headers["Idempotency-Key"], json.loads(request.content)))
        if len(sends) == 1:
            raise httpx.ReadTimeout("timeout", request=request)
        return ok({"refundRequestId": 1, "refundNo": "RF1"})

    async def scenario(ops):
        card = (await ops.prepare("11", "refund", REFUND))["card"]
        with pytest.raises(HTTPException) as error:
            await ops.submit("11", "refund", card, "task-3")
        assert error.value.status_code == 503
        assert await ops.submit("11", "refund", card, "task-3") == {"number": "RF1", "refundRequestId": 1}
        assert sends == [("task-3", {"refundType": "personal_reason", "refundReason": REFUND["reason"],
                                     "applyAmount": "10.50"})] * 2

    run(handler, scenario)


@pytest.mark.parametrize("response, expected", [
    (httpx.Response(409, json={"code": "REFUND_IN_PROGRESS", "message": "已有退款申请"}), 409),
    (httpx.Response(400, json={"code": "INVALID_REFUND_AMOUNT", "message": "无效金额"}), 422),
    (httpx.Response(409, json={"code": "IDEMPOTENCY_IN_PROGRESS", "message": "处理中"}), 502),
    (httpx.Response(500), 502),
    (ok({"refundRequestId": 1, "refundNo": " "}), 502),
    (ok({"refundNo": "RF1"}), 502),
])
def test_submit_requires_valid_receipt_or_explicit_rejection(run, response, expected):
    async def scenario(ops):
        with pytest.raises(HTTPException) as error:
            await ops.submit("11", "refund", REFUND, "task-4")
        assert error.value.status_code == expected

    run(lambda request: response, scenario)


def test_refund_ticket_merges_owned_receipts_with_upstream_item_links(run):
    def handler(request):
        if request.url.path != "/api/v1/refund-requests":
            return orders(request)
        rows = [{"refundRequestId": 7, "refundNo": "RF7"},
                {"refundRequestId": 8, "refundNo": "RF8", "orderItemId": 9},
                {"refundRequestId": 9, "refundNo": "RF9", "orderItemId": 5},
                {"refundRequestId": 10, "refundNo": "RF10"},
                {"refundRequestId": 11, "refundNo": "RF11"}]
        n = int(request.url.params["pageNo"])
        return page([rows[n - 1]], n, len(rows))

    known = [{"order_item_id": item, "refund_request_id": refund, "number": number}
             for item, refund, number in [(5, 7, "RF7"), (5, 7, "RF7"), (5, 8, "RF8"), (5, 9, "RF9"),
                                          (5, 10, "OTHER"), (6, 11, "RF11"), (5, 12, "RF12")]]

    async def scenario(ops):
        slots = dict(TICKET, ticket_type="refund")
        for requested in (None, 8, 11, 12):
            result = await ops.prepare("11", "ticket", dict(slots, refund_request_id=requested), known_refunds=known)
            assert result["card"] is None
            assert result["candidates"] == [
                {"field": "refund_request_id", "value": 7, "label": "RF7"},
                {"field": "refund_request_id", "value": 9, "label": "RF9"},
                {"field": "refund_request_id", "value": 10, "label": "RF10（提交时由教育服务核对明细）"},
            ]
        result = await ops.prepare("11", "ticket", dict(slots, refund_request_id="7"), known_refunds=known)
        assert result["card"]["refund_request_id"] == 7

    run(handler, scenario)


def test_historical_refund_requires_explicit_selection_and_maps_mismatch_to_correction(run):
    def handler(request):
        if request.url.path == "/api/v1/refund-requests":
            return page([{"refundRequestId": 7, "refundNo": "RF7"}])
        if request.method == "POST":
            assert request.url.path == "/api/v1/service-tickets"
            payload = json.loads(request.content)
            assert payload["refundRequestId"] == 7 and payload["orderItemId"] == 5
            return httpx.Response(400, json={"code": "REFUND_MISMATCH", "message": "退款申请与订单明细不匹配"})
        return orders(request)

    async def scenario(ops):
        slots = dict(TICKET, ticket_type="refund")
        draft = await ops.prepare("11", "ticket", slots)
        assert draft["card"] is None
        assert draft["candidates"] == [
            {"field": "refund_request_id", "value": 7, "label": "RF7（提交时由教育服务核对明细）"}
        ]
        draft = await ops.prepare("11", "ticket", dict(slots, refund_request_id=7))
        assert draft["card"]["refund_no"] == "RF7"
        assert "RF7（提交时由教育服务核对明细）" in draft["prompt"]
        with pytest.raises(HTTPException) as error:
            await ops.submit("11", "ticket", draft["card"], "task-5")
        assert error.value.status_code == 422
        assert error.value.detail == "退款申请与订单明细不匹配"

    run(handler, scenario)
