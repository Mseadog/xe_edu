from pydantic import BaseModel, Field

from src.app.models.enums import ReplyType


class AgentOutput(BaseModel):
    """原Agent交给校验器的结构化草稿。"""

    reply_type: ReplyType
    text: str = Field(min_length=1, description="面向学员的完整回复")
    handoff_summary: str | None = Field(default=None, description="转人工时对学员诉求的摘要")
    choice_ids: list[str] = Field(default_factory=list, max_length=5, description="澄清时依次展示的候选编号")
