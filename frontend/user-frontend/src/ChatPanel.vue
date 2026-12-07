<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { chatHistory, sendChatMessage, chatTaskAction, createChatConversation } from './api'
import { readChatEvents } from './chatEvents'

const props = defineProps({ token: { type: String, required: true } })
const chatObject = defineModel('chatObject', { type: Object })
const objectKinds = { cohort: '班次', order: '订单' }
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
const controller = new AbortController()
const { signal } = controller
let stream
let cursor = 0
let refreshQueued = false
const reconnecting = ref(false)
const streamStatus = ref(null)
const streamErrors = {
  401: '登录凭据已失效（401），请重新登录。',
  403: '当前账号无权订阅此会话（403），请重新登录。',
  404: '客服会话已关闭或不存在（404），请点击「刷新记录」重新获取当前会话。',
}

function stopStream() {
  stream?.controller.abort()
  clearTimeout(stream?.timer)
  stream = null
  reconnecting.value = false
}

function subscribe(conversationId) {
  const current = { controller: new AbortController(), timer: null }
  stream = current
  streamStatus.value = null
  async function connect() {
    try {
      await readChatEvents(props.token, conversationId, cursor, current.controller.signal, (event, data, id) => {
        if (stream !== current || data.conversation_id !== conversationId) return
        if (event === 'conversation_closed') {
          stopStream()
          void refresh()
          return
        }
        if (id <= cursor) return
        cursor = id
        if (event === 'progress') history.value.progress = data
        if (event === 'progress_clear' && history.value.progress?.turn_id === data.turn_id) history.value.progress = null
        if (event === 'message') {
          if (!messages.value.some(message => message.message_id === data.message_id)) history.value.messages.push(data)
          history.value.conversation_mode = data.conversation_mode
          if (data.turn_id != null && history.value.progress?.turn_id === data.turn_id && data.role !== 'USER') {
            history.value.progress = null
          }
          refresh()
        }
      }, () => { if (stream === current) reconnecting.value = false })
    } catch (cause) {
      if (stream !== current) return
      if (Object.hasOwn(streamErrors, cause.status)) {
        stopStream()
        streamStatus.value = cause.status
        return
      }
      console.warn('客服事件流中断', cause)
    } finally {
      if (stream === current) {
        reconnecting.value = true
        current.timer = setTimeout(connect, 1000)
      }
    }
  }
  connect()
}

async function refresh(afterAction = false, manual = false) {
  if (signal.aborted) return
  if (reading.value) {
    refreshQueued = true
    return
  }
  if (taskBusy.value && !afterAction) return
  refreshQueued = false
  reading.value = true
  readError.value = ''
  const startedStream = stream
  try {
    const result = await chatHistory(props.token, signal)
    if (signal.aborted) return
    const previousId = history.value?.conversation_id
    // A closure or terminal HTTP error can arrive while this snapshot is in flight.
    if (startedStream && !stream) return
    if (previousId !== result.conversation_id || !stream) {
      stopStream()
      if (previousId != null && previousId !== result.conversation_id) {
        draft.value = ''
        chatObject.value = null
        sendError.value = taskError.value = ''
        receipt.value = null
      }
      history.value = result
      cursor = result.event_cursor
      if (!streamStatus.value || (streamStatus.value === 404 && (manual || previousId !== result.conversation_id))) {
        subscribe(result.conversation_id)
      }
    } else if (result.event_cursor >= cursor) {
      history.value = result
      cursor = result.event_cursor
    } else {
      // The stream already delivered newer state. Read another snapshot for task_state.
      refreshQueued = true
    }
  } catch (cause) {
    if (!signal.aborted) readError.value = cause.message
  } finally {
    reading.value = false
    if (refreshQueued && !signal.aborted) void refresh(afterAction)
  }
}

async function send() {
  const text = draft.value.trim()
  if (!text || !history.value || sending.value || reading.value || taskBusy.value || signal.aborted) return
  sending.value = true
  sendError.value = ''
  try {
    await sendChatMessage(props.token, text, chatObject.value, signal)
    if (signal.aborted) return
    draft.value = ''
    chatObject.value = null
    await refresh()
  } catch (cause) {
    if (!signal.aborted) sendError.value = `未能确认发送成功。${cause.message}。请先刷新记录。`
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
  try {
    if (action === 'new') {
      await createChatConversation(props.token, signal)
      if (signal.aborted) return
      stopStream()
      history.value = null
      chatObject.value = null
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
  controller.abort()
  stopStream()
})
</script>

<template>
  <section class="panel">
    <h1>客服对话</h1>
    <p v-if="history" role="status">{{ modes[history.conversation_mode] ?? history.conversation_mode }}</p>
    <button :disabled="reading || sending || taskBusy" @click="refresh(false, true)">刷新记录</button>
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
    <p v-if="streamStatus" role="alert">{{ streamErrors[streamStatus] }}</p>
    <p v-if="reconnecting" role="status">正在重新连接客服消息…</p>
    <p v-if="history?.progress?.label" role="status">{{ history.progress.label }}</p>
    <p v-if="readError" role="alert">读取记录失败：{{ readError }}</p>
    <p v-if="reading" role="status">正在读取记录…</p>
    <p v-else-if="history && !messages.length">当前会话暂无消息</p>
    <ol v-if="messages.length" class="chat-messages" aria-label="当前会话消息">
      <li v-for="message in messages" :key="message.message_id">
        <strong>{{ roles[message.role] ?? message.role }}</strong>
        <div v-if="message.type === 'object'" class="chat-object">
          {{ objectKinds[message.content.object_type] }} #{{ message.content.object_id }}
        </div>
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
      <div v-if="chatObject" class="chat-object">
        <span>{{ objectKinds[chatObject.object_type] }} · {{ chatObject.title }}</span>
        <button type="button" :disabled="sending || taskBusy" @click="chatObject = null">移除卡片</button>
      </div>
      <input v-model="draft" aria-label="客服消息" placeholder="输入消息" :disabled="sending || taskBusy" />
      <button :disabled="sending || reading || taskBusy || !history || !draft.trim()">{{ sending ? '发送中…' : '发送' }}</button>
    </form>
    <p v-if="sendError" role="alert">{{ sendError }}</p>
  </section>
</template>

<style scoped>
.chat-messages { list-style: none; padding: 0; }
.chat-messages > li { background: #10242c; border-radius: 8px; margin: 8px 0; padding: 10px 14px; }
.chat-object { margin: 8px 0; padding: 8px 12px; border: 1px solid #45636d; border-radius: 8px; }
.chat-object button { margin-inline-start: 8px; }
.chat-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.chat-task { margin: 12px 0; padding: 12px 16px; background: #10242c; border-radius: 8px; }
.chat-task dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; }
.chat-task dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.chat-task button { margin: 4px; }
</style>
