from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from fastapi import  HTTPException

from src.app.models.enums import HandoffStatus, ConversationMode, MessageRole
from src.app.models.models import Handoff, Conversation, Message
from src.app.schemas import ReplyRequest
from src.app.services.realtime import RealTimeService
from src.common.utils import get_uid, get_utcnow


class AdminService:

    def __init__(self, session: AsyncSession):
        self._session = session
        self._realtime_service = RealTimeService(session)

    def create_handoffs(self,
                        conversation: Conversation,
                        *,
                        summary: str
                        ):
        """
        职责：创建工单
        :return:
        """

        # 1. 实例化工单数据模型
        handoffs = Handoff(
            conversation_id=conversation.id,
            user_id=conversation.user_id,
            summary=summary,  # 给客服看
            status=HandoffStatus.WAITING
        )

        # 2. 保存
        self._session.add(handoffs)

    async def get_handoffs(self) -> list[Handoff]:
        """
        职责：查询所有处于有效状态的工单列表
        :return:
        """
        # 1. 定义查询SQL语句
        stmt = select(Handoff).where(Handoff.status.in_([HandoffStatus.WAITING, HandoffStatus.ACTIVE])).order_by(
            Handoff.created_at
        )

        # 2. 执行SQL语句
        return list((await self._session.scalars(stmt)).all())

    async def get_messages(self, handoff_id: str) -> dict[str, Any]:
        """
        职责： 查询指定工单对应的会话下所有的消息
        :param handoff_id:
        :return:
        """

        # 1. 定义查询SQL语句
        stmt = select(Message).join(Handoff, Handoff.conversation_id == Message.conversation_id).where(
            Handoff.id == handoff_id
        ).order_by(Message.created_at)

        # 2. 执行SQL语句
        messages = (await self._session.scalars(stmt)).all()

        # 3. 返回消息
        return {"messages": messages}

    async def accept_handoff(self,
                             handoff_id: str,
                             staff_id: str):
        """

        职责：客服staff_id接收工单handoff_id以及给用户端 提示开场语
        :param handoff_id:  工单
        :param staff_id:    客服的ID
        :return:
        """
        handoff, conversation = await self._get_handoff_conversation(
            handoff_id, expected_status=HandoffStatus.WAITING,
        )
        handoff.status = HandoffStatus.ACTIVE
        handoff.staff_id = staff_id
        conversation.mode = ConversationMode.HUMAN

        # 4. 调用保存人工的回复方法
        self.save_human_reply(conversation, reply_text=f"客服 {staff_id} 已经接入工单，请问您有什么需要帮助的?")  # 开场白

        # 5. 提交
        await self._session.commit()

    async def _get_handoff_conversation(
        self, handoff_id: str, *, expected_status: HandoffStatus, staff_id: str | None = None,
    ) -> tuple[Handoff, Conversation]:
        handoff = await self._session.scalar(
            select(Handoff).where(Handoff.id == handoff_id).with_for_update()
        )
        if handoff is None:
            raise HTTPException(status_code=404, detail="工单不存在")
        if handoff.status != expected_status:
            raise HTTPException(status_code=409, detail="当前工单状态不允许此操作")
        if staff_id is not None and handoff.staff_id != staff_id:
            raise HTTPException(status_code=403, detail="仅接单客服可操作此工单")

        conversation = await self._session.scalar(
            select(Conversation).where(Conversation.id == handoff.conversation_id).with_for_update()
        )
        return handoff, conversation

    async def reply_message(self,
                            handoff_id: str,
                            payload: ReplyRequest,
                            *, staff_id: str):
        """
        职责： 客服回复用户的工单信息（相互聊天）
        :param handoff_id:
        :param payload:
        :return:
        """

        # 1. 查询工单对应的会话
        _, conversation = await self._get_handoff_conversation(
            handoff_id, expected_status=HandoffStatus.ACTIVE, staff_id=staff_id,
        )

        # 2. 保存客服回复到消息表(对内)以及事实事件表(对外)
        self.save_human_reply(
            conversation,
            reply_text=payload.text  # 客服的回复内容
        )

        # 3. 统一commit
        await self._session.commit()

    def save_human_reply(self,
                         conversation: Conversation,
                         *,
                         reply_text: str
                         ):
        # 1. 构建message对象
        message = Message(
            message_id=get_uid("human"),
            conversation_id=conversation.id,
            role=MessageRole.HUMAN,
            message_type="text",
            content={"text": reply_text}
        )

        self._session.add(message)

        conversation.last_active_at = get_utcnow()

        # 2. 调用realtime_service的add_event方法(客服侧只需要通知用户端即可)
        self._realtime_service.add_events(message, conversation, notify_user=True)

    async def resolve_handoff(self, handoff_id: str, *, staff_id: str):
        """
        职责：客服关闭工单以及给用户端结束语
        :param handoff_id:
        :return:
        """

        # 1. 查询工单以及会话
        handoff, conversation = await self._get_handoff_conversation(
            handoff_id, expected_status=HandoffStatus.ACTIVE, staff_id=staff_id,
        )

        # 2. 修改工单状态
        handoff.status = HandoffStatus.RESOLVE  # 关闭

        # 3. 修改会话模式
        conversation.mode = ConversationMode.AI  # 切回AI会话模式

        # 4. 调用保存人工的回复方法
        self.save_human_reply(conversation,
                              reply_text=f"人工客服{handoff.staff_id}已经结束，稍后由AI 继续为你服务。")  # 结束语

        # 5. 提交
        await self._session.commit()

    async def get_metric(self) -> dict[str, Any]:
        """
        职责：返回customer-service观测的指标项
        :return:
        """
        return {

            "conversations": await  self._get_count(Conversation.id),  # 会话总数（不会区分哪一种会话模式）
            "handoffs": await self._get_count(Handoff.id),  # 工单总数
            "queued": await self._get_count(Conversation.id, Conversation.mode == ConversationMode.QUEUED),
            # 查询会话模式是排队中的会话数
            "human": await self._get_count(Conversation.id, Conversation.mode == ConversationMode.HUMAN)
            # 查询会话模式是人工服务中的会话数

        }

    async def _get_count(self, col, *condition_expr1) -> int:
        """
        :param col:
        :param condition_expr1:
        :return:
        """
        return await self._session.scalar(select(func.count(col)).where(*condition_expr1))
