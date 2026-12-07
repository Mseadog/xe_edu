<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { adminApi, createRealtimeConnection, listDemoUsers, login } from './api'

const section = ref('handoffs')
const account = ref('')
const accounts = ref([])
const session = reactive({ token: '', principal: null })
const reauthRequired = ref(false)
const accepting = ref(false)
const error = ref('')
const notice = ref('')
const handoffs = ref([])
const selectedHandoff = ref(null)
const conversation = ref(null)
const transcriptRef = ref(null)
const reply = ref('')
const runs = ref([])
const selectedRun = ref(null)
const knowledgeChunks = ref([])
const pdfFile = ref(null)
const uploading = ref(false)
const metrics = reactive({ service: {}, ai: {} })
let realtime
let generation = 0
let messageRequest = 0
let runRequest = 0

const isAdmin = computed(() => session.principal?.role === 'admin')
const canManageSelectedHandoff = computed(() => (
  selectedHandoff.value?.status === 'ACTIVE'
  && selectedHandoff.value.staff_id === session.principal?.user_id
))

function messageText(message) {
  const content = message.content || {}
  return content.text || content.blocks?.map((item) => item.content).join('\n\n') || '对象消息'
}

function isSystemNotice(message) {
  if (message.role !== 'HUMAN') return false
  const text = messageText(message)
  return text.includes('已经接入') || text.includes('已接入') || text.includes('由 AI')
}

function scrollToBottom() {
  nextTick(() => transcriptRef.value?.scrollTo({ top: transcriptRef.value.scrollHeight, behavior: 'smooth' }))
}

async function loadAccounts() {
  await execute(async () => {
    accounts.value = (await listDemoUsers()).users.filter(({ role }) => role === 'staff' || role === 'admin')
    const saved = localStorage.getItem('edu_staff_id')
    account.value = accounts.value.find(({ id }) => id === saved)?.id ?? accounts.value[0]?.id ?? ''
    if (!account.value) throw new Error('没有可用的后台演示账号')
    await authenticate()
  })
}

async function authenticate() {
  const current = ++generation
  reauthRequired.value = false
  const selected = accounts.value.find(({ id }) => id === account.value)
  realtime?.close()
  realtime = null
  session.token = ''
  session.principal = null
  handoffs.value = runs.value = knowledgeChunks.value = []
  selectedHandoff.value = conversation.value = selectedRun.value = pdfFile.value = null
  reply.value = notice.value = ''
  accepting.value = uploading.value = false
  metrics.service = metrics.ai = {}
  if (!selected) return
  await execute(async () => {
    const result = await login(selected.id)
    if (current !== generation) return
    if (result.user_id !== selected.id || result.role !== selected.role || !result.access_token) throw new Error('未取得该账号的演示凭据')
    session.token = result.access_token
    session.principal = result
    localStorage.setItem('edu_staff_id', selected.id)
    section.value = isAdmin.value ? 'observability' : 'handoffs'
    if (!isAdmin.value) {
      let connected = false
      realtime = createRealtimeConnection(session.token, {
        onState: (state) => {
          if (current !== generation) return
          if (state === 'reauthRequired') reauthRequired.value = true
          if (state !== 'connected') return
          if (connected) execute(loadHandoffs)
          connected = true
        },
        onEvent: (event) => {
          if (current !== generation || section.value !== 'handoffs') return
          if (event.role === 'USER' && selectedHandoff.value) {
            execute(() => openHandoff(selectedHandoff.value, false))
          } else {
            execute(loadHandoffs)
          }
        },
      })
    }
    await loadSection()
  })
}

function loadSection() {
  ++runRequest
  selectedRun.value = null
  if (section.value === 'handoffs') return execute(loadHandoffs)
  if (section.value === 'observability') return execute(loadObservability)
  if (section.value === 'knowledge') return execute(loadKnowledge)
}

async function loadKnowledge(current) {
  const chunks = await adminApi.knowledgeList(session.token)
  if (current === generation) knowledgeChunks.value = chunks
}

function onFileChange(event) {
  pdfFile.value = event.target.files?.[0] || null
}

async function submitKnowledgeUpload(event) {
  if (!pdfFile.value || uploading.value) return
  const form = event.currentTarget
  await execute(async (current) => {
    uploading.value = true
    try {
      const res = await adminApi.uploadKnowledge(session.token, pdfFile.value)
      if (current !== generation) return
      notice.value = `已上传 ${res.file_name}`
      pdfFile.value = null
      form.reset()
      await loadKnowledge(current)
    } finally {
      if (current === generation) uploading.value = false
    }
  })
}

async function loadHandoffs(current) {
  const items = await adminApi.handoffs(session.token)
  if (current !== generation) return
  handoffs.value = items
  if (!selectedHandoff.value) return
  const item = items.find(({ id }) => id === selectedHandoff.value.id)
  if (item) await openHandoff(item, false)
  else {
    ++messageRequest
    selectedHandoff.value = conversation.value = null
    reply.value = ''
  }
}

async function openHandoff(item, reset = true) {
  const current = generation
  const request = ++messageRequest
  if (reset) {
    conversation.value = null
    reply.value = ''
  }
  selectedHandoff.value = item
  try {
    const messages = await adminApi.messages(session.token, item.id)
    if (current !== generation || request !== messageRequest) return
    conversation.value = messages
    scrollToBottom()
  } catch (cause) {
    if (current === generation && request === messageRequest) throw cause
  }
}

async function acceptHandoff() {
  const id = selectedHandoff.value.id
  await execute(async (current) => {
    accepting.value = true
    try {
      await adminApi.accept(session.token, id)
      if (current === generation) await loadHandoffs(current)
    } catch (cause) {
      if (current !== generation) return
      if (cause.status !== 409) throw cause
      await loadHandoffs(current)
      if (current !== generation) return
      const handoff = handoffs.value.find((item) => item.id === id)
      notice.value = handoff?.staff_id ? `该工单已被客服 ${handoff.staff_id} 接入` : '该工单已被其他客服接入'
    } finally {
      if (current === generation) accepting.value = false
    }
  })
}

function handleReplyEnter(event) {
  if (event.isComposing) return
  event.preventDefault()
  event.currentTarget.form.requestSubmit()
}

async function sendReply() {
  const text = reply.value.trim()
  const item = selectedHandoff.value
  if (!text || !canManageSelectedHandoff.value) return
  await execute(async (current) => {
    await adminApi.reply(session.token, item.id, text)
    if (current !== generation || selectedHandoff.value?.id !== item.id) return
    if (reply.value.trim() === text) reply.value = ''
    await openHandoff(selectedHandoff.value, false)
  })
}

async function resolveHandoff() {
  if (!confirm('确认结束人工服务？')) return
  const id = selectedHandoff.value.id
  await execute(async (current) => {
    await adminApi.resolve(session.token, id)
    if (current !== generation) return
    if (selectedHandoff.value?.id === id) {
      ++messageRequest
      selectedHandoff.value = conversation.value = null
      reply.value = ''
    }
    notice.value = '人工服务已结束'
    await loadHandoffs(current)
  })
}

async function loadObservability(current) {
  await Promise.all([
    adminApi.runs(session.token).then(value => { if (current === generation) runs.value = value }),
    adminApi.serviceMetrics(session.token).then(value => { if (current === generation) metrics.service = value }),
    adminApi.aiMetrics(session.token).then(value => { if (current === generation) metrics.ai = value }),
  ])
}

async function inspectRun(run) {
  const request = ++runRequest
  selectedRun.value = null
  await execute(async (current) => {
    const result = await adminApi.run(session.token, run.id)
    if (current === generation && request === runRequest) selectedRun.value = result
  })
}

async function execute(action) {
  const current = generation
  error.value = ''
  try { await action(current) } catch (cause) { if (current === generation) error.value = cause.message }
}

onMounted(loadAccounts)
onBeforeUnmount(() => {
  ++generation
  realtime?.close()
})
</script>

<template>
  <div class="admin-shell">
    <header class="topbar">
      <div class="logo"><span>小满</span><div><strong>客服后台</strong><small>CONTROL CENTER</small></div></div>
      <nav v-if="session.token" aria-label="后台主导航">
        <button v-if="!isAdmin" :class="{ active: section === 'handoffs' }" :aria-current="section === 'handoffs' ? 'page' : undefined" @click="section = 'handoffs'; loadSection()">人工工作台</button>
        <button v-if="isAdmin" :class="{ active: section === 'observability' }" :aria-current="section === 'observability' ? 'page' : undefined" @click="section = 'observability'; loadSection()">运行记录</button>
        <button v-if="isAdmin" :class="{ active: section === 'knowledge' }" :aria-current="section === 'knowledge' ? 'page' : undefined" @click="section = 'knowledge'; loadSection()">知识库</button>
      </nav>
      <div class="account">
        <select v-model="account" aria-label="切换后台账号" @change="authenticate"><option v-if="!accounts.length" value="">无可选账号</option><option v-for="item in accounts" :key="item.id" :value="item.id">{{ item.name }}</option></select>
        <small>{{ session.principal?.role || '未登录' }}</small>
      </div>
    </header>

    <main class="admin-main">
      <div v-if="reauthRequired" class="alert error" role="alert">
        实时连接已关闭，请刷新页面或重新选择账号登录。<button @click="authenticate">重新登录当前账号</button>
      </div>
      <div v-else-if="error" class="alert error" role="alert">{{ error }} <button aria-label="关闭错误提示" @click="error = ''">×</button></div>
      <div v-if="notice && !reauthRequired" class="alert success" role="status">{{ notice }} <button aria-label="关闭成功提示" @click="notice = ''">×</button></div>

      <p v-if="!session.token"><button v-if="error" @click="accounts.length ? authenticate() : loadAccounts()">重试</button><span v-else role="status">正在登录…</span></p>
      <section v-else-if="section === 'handoffs'" class="workspace">
        <div class="queue panel">
          <div class="panel-title"><h2>待处理会话</h2><span>{{ handoffs.length }}</span></div>
          <div class="queue-scroll">
            <button v-for="item in handoffs" :key="item.id" :class="['queue-item', { active: selectedHandoff?.id === item.id }]" @click="execute(() => openHandoff(item))">
              <span class="customer-avatar">{{ item.user_id.slice(-2) }}</span><span><strong>{{ item.user_id }}</strong><small>{{ item.summary }}</small></span><b>{{ item.status === 'ACTIVE' ? `处理中 · ${item.staff_id}` : '等待' }}</b>
            </button>
            <div v-if="!handoffs.length" class="empty"><strong>队列已清空</strong><span>当前没有需要人工介入的会话</span></div>
          </div>
        </div>
        <div class="conversation panel">
          <template v-if="selectedHandoff && conversation">
            <div class="conversation-head">
              <div><strong>{{ selectedHandoff.user_id }}</strong><small>{{ selectedHandoff.summary }}</small></div>
              <div>
                <button v-if="selectedHandoff.status === 'WAITING'" :disabled="accepting" @click="acceptHandoff">{{ accepting ? '接入中…' : '接入会话' }}</button>
                <button v-else-if="canManageSelectedHandoff" class="ghost" @click="resolveHandoff">结束服务</button>
                <template v-else>
                  <small>由 {{ selectedHandoff.staff_id }} 处理中</small>
                </template>
              </div>
            </div>
            <div ref="transcriptRef" class="transcript" aria-label="会话记录" aria-live="polite">
              <template v-for="(message, index) in conversation.messages" :key="index">
                <div v-if="isSystemNotice(message)" class="system-notice"><span>{{ messageText(message) }}</span></div>
                <article v-else :class="message.role.toLowerCase()"><small>{{ message.role }}</small><p>{{ messageText(message) }}</p></article>
              </template>
            </div>
            <form class="reply-box" @submit.prevent="sendReply"><textarea v-model="reply" rows="2" @keydown.enter.exact="handleReplyEnter" aria-label="回复用户" :disabled="!canManageSelectedHandoff" :placeholder="canManageSelectedHandoff ? '回复用户' : selectedHandoff.status === 'WAITING' ? '接入后回复用户' : `由 ${selectedHandoff.staff_id} 处理中`" /><button :disabled="!canManageSelectedHandoff || !reply.trim()">发送</button></form>
          </template>
          <div v-else class="empty large"><strong>选择一条会话</strong><span>查看上下文并接入人工服务</span></div>
        </div>
      </section>

      <section v-else-if="section === 'knowledge'" class="knowledge-layout">
        <form class="panel upload" @submit.prevent="submitKnowledgeUpload">
          <p>RAG KNOWLEDGE</p>
          <div><h2>上传规则 PDF</h2><small>自动提取文本、分段切块并写入向量</small></div>
          <label>选择 PDF 文档<input type="file" accept=".pdf" @change="onFileChange" /></label>
          <button :disabled="!pdfFile || uploading">{{ uploading ? '向量化入库中…' : '上传并构建索引' }}</button>
        </form>
        <div class="panel documents">
          <div class="panel-title"><h2>已入库知识切片</h2><span>{{ knowledgeChunks.length }}</span></div>
          <div class="document-scroll">
            <table v-if="knowledgeChunks.length">
              <thead><tr><th>来源文件 / ID</th><th>切片内容</th></tr></thead>
              <tbody>
                <tr v-for="chunk in knowledgeChunks" :key="chunk.id">
                  <td><strong>{{ chunk.file_name }}</strong><small>{{ chunk.id }}</small></td>
                  <td>{{ chunk.content }}</td>
                </tr>
              </tbody>
            </table>
            <div v-else class="empty large"><strong>暂无知识切片</strong><span>请在左侧上传平台规则 PDF 文档</span></div>
          </div>
        </div>
      </section>

      <section v-else class="observability-layout">
        <div v-if="isAdmin" class="metrics"><article><span>AI Runs</span><strong>{{ metrics.ai.agent_runs || 0 }}</strong><small>平均 {{ metrics.ai.average_latency_ms || 0 }} ms</small></article><article><span>Token 用量</span><strong>{{ (metrics.ai.input_tokens || 0) + (metrics.ai.output_tokens || 0) }}</strong><small>输入 {{ metrics.ai.input_tokens || 0 }} · 输出 {{ metrics.ai.output_tokens || 0 }}</small></article><article><span>会话</span><strong>{{ metrics.service.conversations || 0 }}</strong><small>{{ metrics.service.queued || 0 }} 个排队</small></article><article><span>人工介入</span><strong>{{ metrics.service.handoffs || 0 }}</strong><small>{{ metrics.service.human || 0 }} 个进行中</small></article></div>
        <div class="audit-grid">
          <div class="panel runs"><div class="panel-title"><h2>最近运行</h2><span>{{ runs.length }}</span></div><button v-for="run in runs" :key="run.id" class="run-row" @click="inspectRun(run)"><span><strong>{{ run.id }}</strong><small>{{ run.conversation_id }} · {{ run.model_name }}</small></span><span :class="['state', run.state.toLowerCase()]">{{ run.state }}</span><b>{{ run.latency_ms || 0 }} ms</b></button></div>
          <div class="panel inspection">
            <template v-if="selectedRun">
              <div class="panel-title"><h2>Run 详情</h2><span>{{ selectedRun.run.state }}</span></div>
              <dl>
                <dt>轮次 ID</dt><dd>{{ selectedRun.run.turn_id ?? '未记录' }}</dd>
                <dt>尝试</dt><dd>{{ selectedRun.run.turn_attempt ?? '未记录' }}</dd>
                <dt>Prompt</dt><dd>{{ selectedRun.run.prompt_version }}</dd>
                <dt>Tokens</dt><dd>输入 {{ selectedRun.run.input_tokens || 0 }} · 输出 {{ selectedRun.run.output_tokens || 0 }}</dd>
                <dt>Outcome</dt><dd><pre>{{ JSON.stringify(selectedRun.run.outcome, null, 2) }}</pre></dd>
              </dl>
              <h3>工具调用</h3>
              <article v-for="call in selectedRun.tool_calls" :key="call.tool_call_id" class="tool-call">
                <strong>{{ call.tool_name }}</strong><small>{{ call.latency_ms }} ms</small>
                <div>结果：{{ call.success === true ? '成功' : call.success === false ? '失败' : '未记录' }}<span v-if="call.code != null"> · 代码：{{ call.code }}</span></div>
                <pre>{{ JSON.stringify(call.arguments, null, 2) }}</pre>
                <div v-if="call.evidence != null">证据<pre>{{ JSON.stringify(call.evidence, null, 2) }}</pre></div>
              </article>
            </template>
            <div v-else class="empty large"><strong>选择一次 Run</strong><span>查看最终结果与只读工具调用审计</span></div>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>
