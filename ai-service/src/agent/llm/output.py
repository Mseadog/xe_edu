from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.app.models.enums import ReplyType


class TaskSlots(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    order_no: str | None = None
    order_item_id: str | int | None = None
    refund_type: Literal["personal_reason", "course_unsatisfied", "schedule_conflict", "duplicate_purchase"] | None = Field(
        default=None, description="按学员明确选择填写，对应个人原因、课程不满意、时间冲突、重复购买"
    )
    reason: str | None = None
    amount: str | int | float | None = None
    ticket_type: Literal["after_sales", "complaint", "refund"] | None = Field(
        default=None, description="按学员明确选择填写，对应售后、投诉、退款"
    )
    description: str | None = None
    refund_request_id: str | int | None = None


class TaskProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["update", "cancel", "resume", "interrupt"]
    kind: Literal["refund", "ticket"] | None
    slots: TaskSlots = Field(default_factory=TaskSlots)


class AgentOutput(BaseModel):
    """原Agent交给校验器的结构化草稿。"""

    task: TaskProposal | None = Field(default=None, description="只提出任务意图，不执行写入")
    reply_type: ReplyType
    text: str = Field(min_length=1, description="面向学员的完整回复")
    handoff_summary: str | None = Field(default=None, description="转人工时对学员诉求的摘要")
    choice_ids: list[str] = Field(default_factory=list, max_length=5, description="澄清时依次展示的候选编号")
