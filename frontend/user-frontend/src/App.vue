<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import ChatPanel from './ChatPanel.vue'
import { eduGet, listDemoUsers, login } from './api'

const tabs = { catalog: '课程目录', learning: '我的学习', orders: '我的订单', chat: '客服对话' }
const paths = { catalog: '/series', learning: '/me/cohorts', orders: '/orders' }
const users = ref([])
const account = ref('')
const token = ref('')
const chatObject = ref(null)
const tab = ref('catalog')
const draft = ref('')
const keyword = ref('')
const page = ref(null)
const detail = ref(null)
const cohort = ref(null)
const loading = ref(false)
const authLoading = ref(false)
const error = ref('')
const authError = ref('')
let authVersion = 0
let request
const pageCount = computed(() => Math.max(1, Math.ceil((page.value?.total ?? 0) / (page.value?.pageSize ?? 12))))
const status = (value) => ({ pending: '待支付', paid: '已支付', completed: '已完成', cancelled: '已取消', closed: '已关闭', refunded: '已退款', partial_refunded: '部分退款' })[value] ?? value ?? '—'
const money = (value) => value == null ? '—' : `¥${value}`
const id = encodeURIComponent
const progressFields = {
  attendance: ['考勤', { totalSessions: '总课次', presentCount: '出勤', absentCount: '缺勤' }],
  video: ['视频', { totalVideos: '总视频', playedVideos: '已观看', completedVideos: '已完成', watchedSeconds: '观看秒数' }],
  homework: ['作业', { totalHomeworks: '总作业', submittedCount: '已提交', correctedCount: '已批改', expiredUnsubmittedCount: '逾期未交' }],
  exam: ['考试', { totalExams: '总考试', submittedCount: '已提交', absentCount: '缺考', averageScore: '平均分' }],
}

function cancelRead() {
  request?.abort()
  request = null
  loading.value = false
  error.value = ''
}

async function read(fetchData, apply) {
  cancelRead()
  const current = new AbortController()
  request = current
  const get = (path) => eduGet(token.value, path, current.signal)
  loading.value = true
  try {
    const data = await fetchData(get)
    if (request === current) apply(data)
  } catch (cause) {
    if (request === current) error.value = cause.message
  } finally {
    if (request === current) loading.value = false
  }
}

async function authenticate() {
  const version = ++authVersion
  const selected = account.value
  cancelRead()
  token.value = ''
  chatObject.value = null
  page.value = detail.value = cohort.value = null
  draft.value = keyword.value = ''
  tab.value = 'catalog'
  authError.value = ''
  if (!selected) return
  authLoading.value = true
  try {
    const result = await login(selected)
    if (version !== authVersion) return
    if (result.user_id !== selected || result.role !== 'user' || !result.access_token) throw new Error('未取得该学员的演示凭据')
    token.value = result.access_token
    localStorage.setItem('edu_student_id', selected)
    loadPage()
  } catch (cause) {
    if (version === authVersion) authError.value = cause.message
  } finally {
    if (version === authVersion) authLoading.value = false
  }
}

async function loadUsers() {
  authError.value = ''
  try {
    users.value = (await listDemoUsers()).users.filter(({ role }) => role === 'user')
    const saved = localStorage.getItem('edu_student_id')
    account.value = users.value.find(({ id }) => id === saved)?.id ?? users.value[0]?.id ?? ''
    if (!account.value) throw new Error('没有可用的演示学员')
    await authenticate()
  } catch (cause) { authError.value = cause.message }
}

function loadPage(pageNo = 1) {
  detail.value = cohort.value = null
  const query = new URLSearchParams({ pageNo, pageSize: 12 })
  if (tab.value === 'catalog') query.set('keyword', keyword.value)
  return read(get => get(`${paths[tab.value]}?${query}`), data => { page.value = data })
}
function changeTab(next) {
  if (next === 'chat') {
    cancelRead()
    detail.value = cohort.value = null
  }
  if (next !== 'chat') chatObject.value = null
  tab.value = next
  page.value = null
  if (next !== 'chat') loadPage()
}
function askAbout(object_type, value, title) {
  const object_id = Number(value)
  if (!Number.isSafeInteger(object_id) || object_id <= 0) throw new Error('详情缺少有效的教育数据库ID')
  chatObject.value = { object_type, object_id, title }
  changeTab('chat')
}
function search() {
  keyword.value = draft.value.trim()
  page.value = null
  loadPage()
}
function openItem(item) {
  detail.value = cohort.value = null
  if (tab.value === 'catalog') {
    const path = `/series/${id(item.seriesId)}`
    return read(get => Promise.all([get(path), get(`${path}/cohorts`)]), ([series, cohorts]) => {
      detail.value = { series, cohorts: Array.isArray(cohorts) ? cohorts : cohorts.list }
    })
  }
  if (tab.value === 'learning') {
    return read(get => get(`/me/cohorts/${id(item.cohortId)}/progress`), progress => { detail.value = { item, progress } })
  }
  return read(get => get(`/orders/${id(item.orderId)}`), order => { detail.value = { order, orderId: item.orderId } })
}
function openCohort(item) {
  return read(get => get(`/cohorts/${id(item.cohortId)}`), data => { cohort.value = { ...item, ...data } })
}
function back() {
  cancelRead()
  if (cohort.value) cohort.value = null
  else detail.value = null
}
onMounted(loadUsers)
onBeforeUnmount(() => { ++authVersion; cancelRead() })
</script>

<template>
  <header class="top"><div><strong>小满 · 学员门户</strong><small>教育服务</small></div>
    <label>演示学员 <select v-model="account" :disabled="!users.length" @change="authenticate">
      <option v-if="!users.length" value="">无可选账号</option>
      <option v-for="user in users" :key="user.id" :value="user.id">{{ user.name }}（{{ user.id }}）</option>
    </select></label>
  </header>
  <main>
    <p v-if="authLoading" role="status">正在登录…</p>
    <p v-if="authError" role="alert">{{ authError }} <button @click="users.length ? authenticate() : loadUsers()">重试</button></p>
    <template v-if="token">
      <nav aria-label="学员导航"><button v-for="(title, key) in tabs" :key="key" :aria-current="tab === key ? 'page' : undefined" @click="changeTab(key)">{{ title }}</button></nav>
      <p v-if="loading" role="status">正在读取…</p>
      <p v-if="error" class="error" role="alert">{{ error }} <button v-if="!page" @click="loadPage()">重试</button></p>
      <button v-if="detail" @click="back">{{ cohort ? '返回课程详情' : '返回列表' }}</button>
      <ChatPanel v-if="tab === 'chat'" :key="account" :token="token" v-model:chat-object="chatObject" />
      <section v-else-if="cohort" class="panel">
        <h1>{{ cohort.cohortName }}</h1>
        <button @click="askAbout('cohort', cohort.cohortId, cohort.cohortName)">咨询班次</button>
        <p>售价 {{ money(cohort.salePrice) }} · {{ cohort.startDate ?? '—' }} 至 {{ cohort.endDate ?? '—' }}</p>
        <p>班主任：{{ cohort.headTeacherName ?? '—' }} · 校区：{{ cohort.campusName ?? '—' }} · 班额：{{ cohort.currentStudentCount ?? '—' }}/{{ cohort.maxStudentCount ?? '—' }}</p>
        <h2>课程模块</h2><ul><li v-for="module in cohort.modules" :key="module.cohortCourseId">{{ module.moduleName }} · 第{{ module.stageNo }}阶段 · {{ module.lessonCount }}课时</li></ul>
        <p v-if="!cohort.modules?.length">暂无模块</p>
        <h2>上课安排</h2><ul><li v-for="session in cohort.sessions" :key="session.sessionId">{{ session.sessionTitle }} · {{ session.teachingDate }} {{ session.startTime }}–{{ session.endTime }}</li></ul>
        <p v-if="!cohort.sessions?.length">暂无排课</p>
      </section>
      <section v-else-if="detail?.series" class="panel">
        <h1>{{ detail.series.seriesName }}</h1><p>{{ detail.series.description || '暂无课程简介' }}</p>
        <p>授课方式：{{ detail.series.deliveryModeCode }} · 评分：{{ detail.series.avgScore }}（{{ detail.series.reviewCount }}条评价）</p>
        <h2>在售班次</h2>
        <button v-for="item in detail.cohorts" :key="item.cohortId" class="row" :disabled="loading" @click="openCohort(item)">
          <strong>{{ item.cohortName }}</strong><span>{{ item.startDate }} · {{ money(item.salePrice) }} →</span>
        </button><p v-if="!detail.cohorts.length">暂无在售班次</p>
      </section>
      <section v-else-if="detail?.progress" class="panel">
        <h1>{{ detail.item.cohortName }} · 学习进度</h1>
        <button @click="askAbout('cohort', detail.item.cohortId, detail.item.cohortName)">咨询班次</button>
        <div class="grid"><article v-for="([title, fields], group) in progressFields" :key="group">
          <h2>{{ title }}</h2><dl><template v-for="(label, field) in fields" :key="field"><dt>{{ label }}</dt><dd>{{ detail.progress[group]?.[field] ?? '—' }}</dd></template></dl>
        </article></div>
      </section>
      <section v-else-if="detail?.order" class="panel">
        <h1>订单 {{ detail.order.orderNo }}</h1>
        <button @click="askAbout('order', detail.orderId, detail.order.orderNo)">咨询订单</button><p>订单状态：{{ status(detail.order.orderStatusCode) }}</p>
        <p>原价 {{ money(detail.order.totalAmount) }} · 优惠 {{ money(detail.order.discountAmount) }} · 应付 {{ money(detail.order.payableAmount) }} · 实付 {{ money(detail.order.paidAmount) }}</p>
        <h2>订单明细</h2><ul><li v-for="(item, index) in detail.order.items" :key="item.orderItemId ?? index">
          {{ [item.seriesName, item.cohortName].filter(Boolean).join(' · ') || item.itemName || `明细 #${item.orderItemId ?? index + 1}` }}
          · {{ money(item.payableAmount ?? item.itemAmount ?? item.salePrice) }}<span v-if="item.quantity != null"> × {{ item.quantity }}</span>
        </li></ul><p v-if="!detail.order.items?.length">暂无明细</p>
        <h2>支付信息</h2><p>状态：{{ status(detail.order.paymentSummary?.paymentStatusCode) }} · 支付时间：{{ detail.order.paymentSummary?.paidAt ?? '—' }}</p>
        <p v-if="detail.order.paymentSummary?.paymentMethodCode">支付方式：{{ detail.order.paymentSummary.paymentMethodCode }}</p>
      </section>
      <section v-else class="panel">
        <h1>{{ tabs[tab] }}</h1>
        <form v-if="tab === 'catalog'" @submit.prevent="search"><input v-model="draft" aria-label="课程关键词" placeholder="输入课程关键词" /><button>搜索</button></form>
        <button v-for="item in page?.list" :key="item.seriesId ?? item.cohortId ?? item.orderId" class="row" :disabled="loading" @click="openItem(item)">
          <strong>{{ tab === 'catalog' ? item.seriesName : tab === 'learning' ? item.cohortName : item.orderNo }}</strong>
          <span v-if="tab === 'catalog'">{{ item.deliveryModeCode }} · {{ item.avgScore }}分 →</span>
          <span v-else-if="tab === 'learning'">{{ item.seriesName }} · 查看进度 →</span>
          <span v-else>{{ status(item.orderStatusCode) }} · 实付 {{ money(item.paidAmount) }} · {{ item.createdAt }} →</span>
        </button>
        <p v-if="page && !page.list.length && !loading">暂无记录</p>
        <div v-if="page" class="pages"><button :disabled="loading || page.pageNo <= 1" @click="loadPage(page.pageNo - 1)">上一页</button><span>第{{ page.pageNo }} / {{ pageCount }}页 · 共{{ page.total }}条</span><button :disabled="loading || page.pageNo >= pageCount" @click="loadPage(page.pageNo + 1)">下一页</button></div>
      </section>
    </template>
  </main>
</template>
