import re
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

from src.infrastructure.education import EducationClient


REFUND_TYPES = {"personal_reason": "个人原因", "course_unsatisfied": "课程不满意",
                "schedule_conflict": "时间冲突", "duplicate_purchase": "重复购买"}
TICKET_TYPES = {"after_sales": "售后", "complaint": "投诉", "refund": "退款"}


def _choice(prompt, field=None, options=()):
    return {"prompt": prompt, "candidates": [
        {"field": field, "value": value, "label": label} for value, label in options
    ], "card": None}


def _money(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    if not amount.is_finite() or not 0 <= amount <= Decimal("9999999999.99"):
        return None
    return amount if amount == amount.quantize(Decimal("0.01")) else None


def _data(body):
    if isinstance(body, dict) and type(body.get("code")) is int and body["code"] == 0:
        if isinstance(body.get("data"), dict):
            return body["data"]
    raise HTTPException(502, "教育服务业务数据格式错误")


class EducationOperations:
    def __init__(self, client: EducationClient):
        self.client = client

    async def _get(self, path, user_id, **params):
        try:
            body = await self.client.get("/api/v1" + path, user_id=user_id, params=params)
        except HTTPException as exc:
            if exc.status_code == 403:
                raise HTTPException(502, "教育服务无法核验学员身份") from exc
            raise
        return _data(body)

    async def _rows(self, path, user_id):
        page = 1
        while True:
            result = await self._get(path, user_id, pageNo=page, pageSize=100)
            rows, total, size = result.get("list"), result.get("total"), result.get("pageSize")
            if (not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
                    or type(total) is not int or type(size) is not int or size <= 0
                    or result.get("pageNo") != page or (not rows and (page - 1) * size < total)):
                raise HTTPException(502, "教育服务分页格式错误")
            for row in rows:
                yield row
            if page * size >= total:
                return
            page += 1

    async def _items(self, user_id, order_no):
        async for row in self._rows("/orders", user_id):
            if row.get("orderNo") == order_no:
                order_id = row.get("orderId")
                if type(order_id) is not int or order_id <= 0:
                    break
                try:
                    detail = await self._get(f"/orders/{order_id}", user_id)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        return []
                    raise
                items = detail.get("items")
                if (detail.get("orderNo") == order_no and detail.get("orderId") == order_id
                        and isinstance(items, list) and all(
                            isinstance(item, dict) and type(item.get("orderItemId")) is int
                            and type(item.get("studentId")) is int and isinstance(item.get("itemName"), str)
                            for item in items
                        )):
                    return items
                break
        else:
            return []
        raise HTTPException(502, "教育服务订单明细格式错误")

    async def prepare(self, user_id: str, kind: str, slots: dict, *, known_refunds=()) -> dict:
        if kind not in ("refund", "ticket"):
            raise HTTPException(422, "未知业务类型")
        order_no = str(slots.get("order_no") or "").strip()
        if not re.fullmatch(r"ORD[0-9]+", order_no):
            return _choice("请提供完整的ORD订单号。")
        items = await self._items(user_id, order_no)
        if not items:
            return _choice("未找到该订单的可用明细，请核对本人完整ORD订单号。")
        selected = slots.get("order_item_id")
        item = next((row for row in items if str(row["orderItemId"]) == str(selected)), None)
        if selected is None and len(items) == 1:
            item = items[0]
        if item is None:
            return _choice("请选择订单明细。", "order_item_id", (
                (row["orderItemId"], f'{row["itemName"]}（{row["orderItemId"]}）') for row in items
            ))
        card = {"order_no": order_no, "order_item_id": item["orderItemId"], "item_name": item["itemName"]}
        type_field, text_field, types, type_label, text_label = (
            ("refund_type", "reason", REFUND_TYPES, "退款类型", "退款原因") if kind == "refund" else
            ("ticket_type", "description", TICKET_TYPES, "工单类型", "问题描述")
        )
        type_value = slots.get(type_field)
        if not isinstance(type_value, str) or type_value not in types:
            return _choice(f"请选择{type_label}（{'、'.join(types.values())}）。", type_field, types.items())
        text = slots.get(text_field)
        if not isinstance(text, str) or not text.strip():
            return _choice(f"请填写{text_label}。")
        card.update({type_field: type_value, text_field: text.strip()})
        if kind == "refund":
            limit = _money(item.get("refundableAmount"))
            if limit is None:
                raise HTTPException(502, "教育服务未返回有效的明细可退金额")
            if limit == 0:
                return _choice("该订单明细当前无可退金额，请核对订单明细。")
            amount = _money(slots.get("amount"))
            if amount is None or not 0 < amount <= limit:
                return _choice(f"请填写申请退款金额，最多{limit:.2f}元，最多两位小数。")
            card["amount"] = format(amount, ".2f")
        elif type_value == "refund":
            item_id = item["orderItemId"]
            known = {}
            for receipt in known_refunds:
                key = (receipt["refund_request_id"], receipt["number"])
                known.setdefault(key, set()).add(receipt["order_item_id"])
            verified, historical = {}, {}
            review_note = "提交时由教育服务核对明细"
            async for row in self._rows("/refund-requests", user_id):
                refund_id, number = row.get("refundRequestId"), row.get("refundNo")
                if type(refund_id) is not int or not isinstance(number, str) or not number.strip():
                    continue
                linked_item = row.get("orderItemId")
                known_items = known.get((refund_id, number), set())
                if linked_item == item_id or (linked_item is None and known_items == {item_id}):
                    verified[refund_id] = number
                elif linked_item is None and not known_items:
                    historical[refund_id] = number
            refunds = verified | {key: number for key, number in historical.items() if key not in verified}
            selected = slots.get("refund_request_id")
            refund_id = next((key for key in refunds if str(key) == str(selected)), None)
            if refund_id is None:
                if not refunds:
                    return _choice("未找到可选的本人退款申请，请核对订单明细或联系人工客服。")
                return _choice("请选择关联退款申请。", "refund_request_id", (
                    (key, number if key in verified else f"{number}（{review_note}）")
                    for key, number in refunds.items()
                ))
            card.update(refund_request_id=refund_id, refund_no=refunds[refund_id])
            note = f"（{review_note}）" if refund_id not in verified else ""
            return {"prompt": f"关联退款申请 {card['refund_no']}{note}。请核对并确认提交。",
                    "candidates": [], "card": card}
        return {"prompt": "请核对并确认提交。", "candidates": [], "card": card}

    async def submit(self, user_id: str, kind: str, card: dict, operation_id: str) -> dict:
        # The caller supplies the persisted card from prepare and reuses the same operation ID.
        if not re.fullmatch(r"[!-~]{1,128}", operation_id):
            raise HTTPException(422, "操作号格式不正确")
        item_id = card["order_item_id"]
        if kind == "refund":
            # A committed request can change the refundable amount before its receipt is recovered.
            path = f"/order-items/{item_id}/refund-requests"
            payload = {"refundType": card["refund_type"], "refundReason": card["reason"],
                       "applyAmount": card["amount"]}
            id_field, no_field = "refundRequestId", "refundNo"
        elif kind == "ticket":
            items = await self._items(user_id, card["order_no"])
            item = next((row for row in items if row["orderItemId"] == item_id), None)
            if item is None:
                raise HTTPException(502, "暂时无法核验工单对应的订单明细")
            path = "/service-tickets"
            ticket_type = card["ticket_type"]
            payload = {"ticketType": ticket_type, "priorityLevel": "medium", "ticketSource": "customer_service",
                       "title": TICKET_TYPES[ticket_type] + "工单", "ticketContent": card["description"],
                       "studentId": item["studentId"], "orderItemId": item_id,
                       "refundRequestId": card.get("refund_request_id")}
            id_field, no_field = "ticketId", "ticketNo"
        else:
            raise HTTPException(422, "未知业务类型")
        data = _data(await self.client.post("/api/v1" + path, user_id=user_id, payload=payload,
                                            operation_id=operation_id))
        number, record_id = data.get(no_field), data.get(id_field)
        if not isinstance(number, str) or not number.strip() or type(record_id) is not int or record_id <= 0:
            raise HTTPException(502, "教育服务未返回有效的受理编号")
        return {"number": number, id_field: record_id}
