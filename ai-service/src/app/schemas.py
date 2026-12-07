from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class CurrentUser(BaseModel):
    user_id: str
    role: Literal["user", "staff", "admin"]
    access_token: str


class AgentRunRequest(BaseModel):
    conversation_id: str
    turn_id: str | None = None
    turn_attempt: int | None = None
    message: list[dict[str, Any]]
    history: list[dict[str, Any]]
    task_state: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_turn_pair(self):
        if (self.turn_id is None) != (self.turn_attempt is None):
            raise ValueError("turn_id and turn_attempt must be provided together")
        return self
