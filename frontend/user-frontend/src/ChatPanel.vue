<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { chatHistory, sendChatText } from './api'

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
const replyWaitExpired = ref(false)
const pollInterval = 2000
const replyWaitWindow = 130_000
const controller = new AbortController()
const { signal } = controller
let timer
let pendingReply

async function refresh() {
  if (reading.value || signal.aborted) return
  clearTimeout(timer)
  reading.value = true
  readError.value = ''
  try {
    const result = await chatHistory(props.token, signal)
    if (signal.aborted) return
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
  if (!text || sending.value || reading.value || signal.aborted) return
  sending.value = true
  sendError.value = ''
  try {
    const snapshot = await refresh()
    if (!snapshot || signal.aborted) return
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
    <button :disabled="reading || sending" @click="refresh()">刷新记录</button>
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
      <input v-model="draft" aria-label="客服消息" placeholder="输入消息" :disabled="sending" />
      <button :disabled="sending || reading || !draft.trim()">{{ sending ? '发送中…' : '发送' }}</button>
    </form>
    <p v-if="sendError" role="alert">{{ sendError }}</p>
  </section>
</template>

<style scoped>
.chat-messages { list-style: none; padding: 0; }
.chat-messages > li { background: #10242c; border-radius: 8px; margin: 8px 0; padding: 10px 14px; }
.chat-text { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
