from typing import Literal, Any

from pydantic import BaseModel, ConfigDict, Field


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
