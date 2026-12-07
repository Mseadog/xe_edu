from enum import StrEnum
from dataclasses import dataclass


class SkillCode(StrEnum):
    COURSE_SERVICE = "course_service"
    ORDER_SERVICE = "order_service"
    LEARNING_SERVICE = "learning_service"
    POLICY_SERVICE = "policy_service"

@dataclass(slots=True, frozen=True)
class SkillDefinition:
    """定义技能包"""

    skill_code: SkillCode  # 技能属于哪个领域下
    description: str  # 技能包的描述
    tools: list[str]  # 技能包下的干活工具的名字
    guidance: list[str]  # 技能包的指导规则


class SkillCatalog:
    """
    职责：集中管理技能包
    """

    def __init__(self, skill_definitions: list[SkillDefinition]):
        self.skill_definitions = skill_definitions
        self.code_mapping = {skill.skill_code: skill for skill in skill_definitions}

    def get_skill_definitions(self) -> list[SkillDefinition]:
        return self.skill_definitions

    def get_skill_definition(self, skill_code: SkillCode) -> SkillDefinition:
        return self.code_mapping[skill_code]

    def get_skill_index(self) -> str:
        """
        职责：提供给LLM 推理当前任务属于哪个领域的必要信息
        """

        return "\n".join(
            f"{skill_definition.skill_code}: {skill_definition.description}"
            for skill_definition in self.skill_definitions
        )


SKILL_CATALOG = SkillCatalog([
    SkillDefinition(SkillCode.COURSE_SERVICE, "课程内容、适合人群、班次价格和安排",
                    ["search_courses", "get_course", "get_cohort"], [
        "按课程关键词搜索，再用返回的编号查看课程和班次。只在原文给出时说明适用人群。",
        "用户未指明哪一期且有多个匹配时列出候选并澄清。",
    ]),
    SkillDefinition(SkillCode.ORDER_SERVICE, "本人订单、支付状态、实付金额与报名明细",
                    ["list_orders", "get_order"], [
        "学员给出 ORD 订单号时按完整单号查询详情。未给单号时可列出本人订单。",
        "用 paidAmount 回答实付，不用应付金额代替。只描述本人可见的记录。",
    ]),
    SkillDefinition(SkillCode.LEARNING_SERVICE, "本人班次及考勤、视频、作业、考试进度",
                    ["list_my_cohorts", "get_progress"], [
        "先查本人班次。多个可能的班次请学员选择，收到序号后按历史候选顺序查所选班次的进度。",
        "区分可学总数、已播放数和已完成数；分别说明考勤、视频、作业、考试。",
    ]),
    SkillDefinition(SkillCode.POLICY_SERVICE, "教育FAQ、选课和售后规则",
                    ["search_knowledge"], [
        "用主题关键词检索已上传资料。回答须引用命中片段的文件名。",
        "无相关依据或资料未回答该问题时，说明无法核实并给出咨询人工的途径。",
    ]),
])
