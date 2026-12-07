from enum import StrEnum


class AgentTraceStatus(StrEnum):
    """
    Agent运行的状态

    """

    RUNNING = "RUNNING"      # Agent正在运行
    COMPLETED = "COMPLETED"  # Agent运行完毕(成功运行完)
    FAILED = "FAILED"        # Agent运行期间出现问题

class ReplyType(StrEnum):
    ANSWERER = "ANSWERER"               #  正常的寒暄
    CLARIFY="CLARIFY"                   #  需要用户选择的时候
    DECLINE="DECLINE"                   #  超出业务范围的能力
    REQUEST_HANDOFF="REQUEST_HANDOFF"   # 我想转接人工（明确）  or  “存在很明显争议”
