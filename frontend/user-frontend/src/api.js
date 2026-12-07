export const CUSTOMER_SERVICE_URL = import.meta.env.VITE_CUSTOMER_SERVICE_URL || 'http://127.0.0.1:8100'

async function request(path, options, expectedStatus, allowEmpty = false) {
  const response = await fetch(`${CUSTOMER_SERVICE_URL}/api/v1${path}`, options)
  if (response.status === expectedStatus) return
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error((typeof body?.detail === 'string' ? body.detail : body?.detail?.message) || body?.message || `请求失败（${response.status}）`)
  if (expectedStatus) throw new Error(`服务返回非预期状态（${response.status}）`)
  if (body === null && !allowEmpty) throw new Error('服务未返回有效数据')
  return body
}

export const listDemoUsers = () => request('/demo/users')
export const login = (userId) => request('/auth/demo-token', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ user_id: userId }),
})
export const eduGet = (token, path, signal) => request(`/edu${path}`, {
  signal, headers: { Authorization: `Bearer ${token}` },
})

export const chatHistory = (token, signal) => request('/chat/history', {
  signal, headers: { Authorization: `Bearer ${token}` },
})

export const sendChatMessage = (token, text, object, signal) => request('/chat/messages', {
  method: 'POST',
  signal,
  headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
  body: JSON.stringify({ message_id: crypto.randomUUID(), type: object ? 'object' : 'text', content: object
    ? { object_type: object.object_type, object_id: object.object_id, text } : { text } }),
}, 204)

function postChat(token, path, signal, payload, allowEmpty) {
  const headers = { Authorization: `Bearer ${token}` }
  if (payload !== undefined) headers['Content-Type'] = 'application/json'
  return request(path, { method: 'POST', signal, headers, body: JSON.stringify(payload) }, undefined, allowEmpty)
}

export const createChatConversation = (token, signal) => postChat(token, '/chat/conversations', signal, undefined, true)
export const chatTaskAction = (token, id, action, signal, payload) =>
  postChat(token, `/chat/tasks/${encodeURIComponent(id)}/${action}`, signal, payload, action !== 'confirm')
