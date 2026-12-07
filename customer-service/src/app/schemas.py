from typing import Literal, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatMessageRequest(BaseModel):
    message_id: str  # 前端发送的每一条消息 都会携带上消息唯一标识[随机值]
    type: Literal[
        "text", "object"
    ]  # 消息的类型（"text":输入框直接输入文本 or "object":订单 or 商品卡片）
    content: dict[str, Any]  # 消息的内容(文本 or 对象 消息内容都用dict接收)


Role = Literal["user", "staff", "admin"]


class DemoAccount(BaseModel):
    id: str
    name: str
    role: Role


class DemoRoster(BaseModel):
    users: list[DemoAccount]


class DemoLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=80)


class CurrentUser(BaseModel):
    user_id: str
    role: Role
    exp: int


class ReplyRequest(BaseModel):
    text: str


class TaskSelection(BaseModel):
    field: str
    value: str | int


class TaskConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation_id: str = Field(min_length=1, max_length=80)


class EducationCard(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    object_type: Literal['order', 'cohort']
    object_id: int = Field(gt=0)
    text: str = Field(min_length=1)


TOOL_LABELS = {
    'search_courses': '搜索课程', 'get_course': '读取课程详情',
    'get_cohort': '查询班次', 'list_my_cohorts': '读取本人班次', 'get_progress': '查询学习进度',
    'list_orders': '读取本人订单列表', 'get_order': '读取订单', 'search_knowledge': '检索知识库',
}


class AgentProgress(BaseModel):
    model_config = ConfigDict(extra='forbid')
    conversation_id: str = Field(min_length=1, max_length=80)
    turn_id: str = Field(min_length=1, max_length=80)
    turn_attempt: int = Field(ge=1)
    step: Literal['tool_start', 'tool_end', 'validating', 'rechecking']
    tool: str | None = None

    @model_validator(mode='after')
    def check_step(self):
        if self.step in ('tool_start', 'tool_end'):
            if self.tool not in TOOL_LABELS:
                raise ValueError('工具名无效')
        elif self.tool is not None:
            raise ValueError('校验状态不能携带工具名')
        return self
