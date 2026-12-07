<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { chatHistory, sendChatText, chatTaskAction, createChatConversation } from './api'

const props = defineProps({ token: { type: String, required: true } })
const roles = { USER: '我', AI: '智能客服', HUMAN: '人工客服' }
const modes = { AI: '智能客服', QUEUED: '等待人工客服', HUMAN: '人工客服服务中' }
const history = ref(null)
const messages = computed(() => history.value?.messages.filter(
  message => message.conversation_id === history.value.conversation_id,
) ?? [])
const draft = ref('')
const sending = ref(false)
const reading = ref(false)
const sendError = ref('')
const readError = ref('')
const taskBusy = ref(false)
const taskError = ref('')
const receipt = ref(null)
const active = computed(() => history.value?.task_state?.active)
const suspended = computed(() => history.value?.task_state?.suspended ?? [])
const taskDisabled = computed(() => reading.value || sending.value || taskBusy.value || !!readError.value)
const editable = computed(() => ['collecting', 'ready'].includes(active.value?.status))
const kinds = { refund: '退款', ticket: '工单' }
const statuses = { collecting: '收集信息中', ready: '待确认', submitting: '提交结果待确认' }
const labels = {
  order_no: '订单号', order_item_id: '订单明细', item_name: '课程',
  refund_type: '退款类型', reason: '原因', amount: '金额',
  ticket_type: '工单类型', description: '问题描述', refund_request_id: '关联退款申请', refund_no: '关联退款编号',
}
const types = {
  refund_type: { personal_reason: '个人原因', course_unsatisfied: '课程不满意', schedule_conflict: '时间冲突', duplicate_purchase: '重复购买' },
  ticket_type: { after_sales: '售后', complaint: '投诉', refund: '退款' },
}
function display(field, value) {
  if (value == null || value === '') return '待补充'
  if (field === 'amount') return `${value} 元`
  if (types[field] && Object.hasOwn(types[field], value)) return types[field][value]
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
const replyWaitExpired = ref(false)
const pollInterval = 2000
const replyWaitWindow = 130_000
const controller = new AbortController()
const { signal } = controller
let timer
let pendingReply

async function refresh(afterAction = false) {
  if (reading.value || signal.aborted || (taskBusy.value && !afterAction)) return
  clearTimeout(timer)
  reading.value = true
  readError.value = ''
  try {
    const result = await chatHistory(props.token, signal)
    if (signal.aborted) return
    if (history.value?.conversation_id != null && history.value.conversation_id !== result.conversation_id) {
      draft.value = ''
      pendingReply = null
      replyWaitExpired.value = false
      sendError.value = taskError.value = ''
      receipt.value = null
    }
    history.value = result
    if (pendingReply) {
      // History has no message IDs. Match the submitted text only after the pre-send snapshot.
      const start = result.conversation_id === pendingReply.conversationId ? pendingReply.messageCount : 0
      const newMessages = messages.value.slice(start)
      const lastUser = newMessages.findLastIndex(message => message.role === 'USER')
      if (lastUser >= 0 && newMessages.slice(0, lastUser + 1).some(
        message => message.role === 'USER' && message.content.text === pendingReply.text,
      ) && newMessages.slice(lastUser + 1).some(message => message.role === 'AI' || message.role === 'HUMAN')) {
        pendingReply = null
        replyWaitExpired.value = false
      }
    }
    return result
  } catch (cause) {
    if (!signal.aborted) readError.value = cause.message
  } finally {
    reading.value = false
    if (pendingReply && !signal.aborted) {
      const remaining = pendingReply.deadline - Date.now()
      if (remaining > 0) timer = setTimeout(refresh, Math.min(pollInterval, remaining))
      else replyWaitExpired.value = true
    }
  }
}

async function send() {
  const text = draft.value.trim()
  if (!text || sending.value || reading.value || taskBusy.value || signal.aborted) return
  sending.value = true
  sendError.value = ''
  try {
    const conversationId = history.value?.conversation_id
    const snapshot = await refresh()
    if (!snapshot || signal.aborted || (conversationId != null && snapshot.conversation_id !== conversationId)) return
    const messageCount = messages.value.length
    clearTimeout(timer)
    await sendChatText(props.token, text, signal)
    if (signal.aborted) return
    draft.value = ''
    pendingReply = { conversationId: snapshot.conversation_id, messageCount, text, deadline: Date.now() + replyWaitWindow }
    replyWaitExpired.value = false
    await refresh()
  } catch (cause) {
    if (!signal.aborted) {
      sendError.value = `未能确认发送成功。${cause.message}。请先刷新记录。`
      if (pendingReply && !replyWaitExpired.value) await refresh()
    }
  } finally {
    sending.value = false
  }
}

async function mutate(action, task, candidate) {
  if (signal.aborted || taskDisabled.value) return
  if (action === 'resume' && !suspended.value.includes(task)) return
  if (['confirm', 'cancel', 'select'].includes(action) && task !== active.value) return
  if (['cancel', 'select'].includes(action) && !editable.value) return
  if (action === 'confirm' && (!task.card || !task.operation_id || !['ready', 'submitting'].includes(task.status))) return
  taskBusy.value = true
  taskError.value = ''
  clearTimeout(timer)
  try {
    if (action === 'new') {
      await createChatConversation(props.token, signal)
      if (signal.aborted) return
      history.value = null
      pendingReply = null
      replyWaitExpired.value = false
      draft.value = sendError.value = ''
      receipt.value = null
    } else {
      const payload = action === 'confirm' ? { operation_id: task.operation_id }
        : action === 'select' ? { field: candidate.field, value: candidate.value } : undefined
      const result = await chatTaskAction(props.token, task.id, action, signal, payload)
      if (signal.aborted) return
      if (action === 'confirm') {
        if (result?.number == null) throw new Error('服务未返回办理编号')
        receipt.value = result.number
      }
    }
  } catch (cause) {
    if (!signal.aborted) taskError.value = `${action === 'new' ? '新建会话失败' : '未能确认操作成功'}：${cause.message}`
  } finally {
    if (!signal.aborted) await refresh(true)
    taskBusy.value = false
  }
}

onMounted(() => refresh())
onBeforeUnmount(() => {
  clearTimeout(timer)
  controller.abort()
})
</script>

<template>
  <section class="panel">
    <h1>客服对话</h1>
    <p v-if="history" role="status">{{ modes[history.conversation_mode] ?? history.conversation_mode }}</p>
    <button :disabled="reading || sending || taskBusy" @click="refresh()">刷新记录</button>
    <button :disabled="taskDisabled" @click="mutate('new')">新建会话</button>
    <p v-if="taskError" role="alert">{{ taskError }}</p>
    <p v-if="receipt !== null" role="status">办理回执编号：{{ receipt }}</p>
    <section v-if="active || suspended.length" class="chat-task" aria-label="办理面板">
      <h2>办理面板</h2>
      <p>聊天和候选选择用于补充信息；只有在本页面点击「确认办理」才会提交业务申请。</p>
      <template v-if="active">
        <h3>{{ kinds[active.kind] }} · {{ statuses[active.status] }}</h3>
        <p v-if="active.prompt">{{ active.prompt }}</p>
        <dl v-if="Object.keys(active.slots ?? {}).length" aria-label="已收集信息">
          <template v-for="(value, field) in active.slots" :key="field">
            <dt>{{ labels[field] ?? field }}</dt><dd>{{ display(field, value) }}</dd>
          </template>
        </dl>
        <template v-if="active.card">
          <h4>办理明细</h4>
          <dl>
            <template v-for="(label, field) in labels" :key="field">
              <template v-if="active.card[field] != null">
                <dt>{{ label }}</dt><dd>{{ display(field, active.card[field]) }}</dd>
              </template>
            </template>
          </dl>
        </template>
        <template v-if="editable">
          <button v-for="(candidate, index) in active.candidates" :key="index" :disabled="taskDisabled"
            @click="mutate('select', active, candidate)">{{ candidate.label }}</button>
          <button :disabled="taskDisabled" @click="mutate('cancel', active)">取消办理</button>
        </template>
        <template v-if="active.card && ['ready', 'submitting'].includes(active.status)">
          <p v-if="!active.operation_id">当前确认卡缺少操作编号，请刷新记录后再试。</p>
          <p v-else-if="active.status === 'submitting'">刷新只读取记录；可用原操作编号重查提交结果。</p>
          <button :disabled="taskDisabled || !active.operation_id" @click="mutate('confirm', active)">
            {{ active.status === 'submitting' ? '重查提交结果' : '确认办理' }}
          </button>
        </template>
      </template>
      <template v-if="suspended.length">
        <h3>已挂起</h3>
        <p>挂起任务不会提交。点击「恢复办理」后，以当前面板显示的任务继续。</p>
        <ul>
          <li v-for="task in suspended" :key="task.id">
            {{ kinds[task.kind] }} · {{ task.prompt || statuses[task.status] }}
            <button :disabled="taskDisabled" @click="mutate('resume', task)">恢复办理</button>
          </li>
        </ul>
      </template>
    </section>
    <p v-if="replyWaitExpired" role="status">自动刷新已结束，可点击「刷新记录」查看后续回复。</p>
    <p v-if="readError" role="alert">读取记录失败：{{ readError }}</p>
    <p v-if="reading" role="status">正在读取记录…</p>
    <p v-else-if="history && !messages.length">当前会话暂无消息</p>
    <ol v-if="messages.length" class="chat-messages" aria-label="当前会话消息">
      <li v-for="(message, index) in messages" :key="index">
        <strong>{{ roles[message.role] ?? message.role }}</strong>
        <div class="chat-text">{{ message.content.text || '（非文本消息）' }}</div>
        <template v-if="message.role === 'AI' && message.content.choices?.length">
          <ol>
            <li v-for="(choice, position) in message.content.choices" :key="position">
              {{ choice.label }}<span v-if="choice.description"> · {{ choice.description }}</span>
            </li>
          </ol>
          <small>可直接输入序号回复，如“第二个”。</small>
        </template>
      </li>
    </ol>
    <form @submit.prevent="send">
      <input v-model="draft" aria-label="客服消息" placeholder="输入消息" :disabled="sending || taskBusy" />
      <button :disabled="sending || reading || taskBusy || !draft.trim()">{{ sending ? '发送中…' : '发送' }}</button>
    </form>
    <p v-if="sendError" role="alert">{{ sendError }}</p>
  </section>
</template>

<style scoped>
.chat-messages { list-style: none; padding: 0; }
.chat-messages > li { background: #10242c; border-radius: 8px; margin: 8px 0; padding: 10px 14px; }
.chat-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.chat-task { margin: 12px 0; padding: 12px 16px; background: #10242c; border-radius: 8px; }
.chat-task dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; }
.chat-task dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.chat-task button { margin: 4px; }
</style>
