import re
from decimal import Decimal

from src.agent.harness.validator.errors import ValidatedAgentOutputError
from src.app.models.models import AgentToolCall


ORDER_NO = re.compile(r"(?<![A-Za-z0-9])ORD\d+(?![A-Za-z0-9])", re.I)


def validate_answer(text: str, evidence: list[AgentToolCall]) -> None:
    """从成功回执校验订单号。知识正文、金额口径与跨字段关系交给语义校验器。"""
    confirmed = set()
    paid_amounts = set()
    for call in evidence:
        if call.tool_name == 'get_order':
            order = call.result['data']
            confirmed.add(order['orderNo'])
            if order.get('paidAmount') is not None:
                paid_amounts.add(Decimal(str(order['paidAmount'])))
        elif call.tool_name == 'list_orders':
            for order in call.result['data']['list']:
                confirmed.add(order['orderNo'])
                if order.get('paidAmount') is not None:
                    paid_amounts.add(Decimal(str(order['paidAmount'])))
    for order_no in ORDER_NO.findall(text):
        if order_no not in confirmed:
            raise ValidatedAgentOutputError("答复引用未经本轮工具核实的订单号，请重新查询或省略编号")
    for amount in re.findall(r'实付(?:金额)?\s*[为是：:]?\s*[￥¥]?\s*(\d[\d,]*(?:\.\d+)?)', text):
        if Decimal(amount.replace(',', '')) not in paid_amounts:
            raise ValidatedAgentOutputError('实付金额须与本人订单的 paidAmount 一致')
