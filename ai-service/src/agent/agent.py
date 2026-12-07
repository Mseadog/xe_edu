from langchain.agents import create_agent
from langchain.agents.middleware import ModelFallbackMiddleware

from src.agent.harness.middleware.scope import SkillScopeMiddleware
from src.agent.harness.run.context import AgentRunContext, AgentRunState
from src.agent.harness.tools.catelog import TOOL_CATALOG
from src.agent.llm.adapter import get_deepseek_model_client, get_qwen_model_client
from src.agent.llm.output import AgentOutput
from src.agent.llm.prompt import BASE_PROMPT, get_system_prompt


def create_ai_agent():

    return create_agent(  # type: ignore
        system_prompt=get_system_prompt(),
        model=get_deepseek_model_client(),  # 初始化的时候给Agent指定的是主模型。
        tools=TOOL_CATALOG.get_agent_tools(),
        middleware=[SkillScopeMiddleware(), ModelFallbackMiddleware(get_qwen_model_client())],  # 备用模型
        context_schema=AgentRunContext,
        state_schema=AgentRunState,
        response_format=AgentOutput

    )