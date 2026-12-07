export const CUSTOMER_SERVICE_URL = import.meta.env.VITE_CUSTOMER_SERVICE_URL || 'http://127.0.0.1:8100'

async function request(path, options) {
  const response = await fetch(`${CUSTOMER_SERVICE_URL}/api/v1${path}`, options)
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new Error((typeof body?.detail === 'string' ? body.detail : body?.detail?.message) || body?.message || `请求失败（${response.status}）`)
  if (body === null) throw new Error('服务未返回有效数据')
  return body
}

export const listDemoUsers = () => request('/demo/users')
export const login = (userId) => request('/auth/demo-token', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ user_id: userId }),
})
export const eduGet = (token, path, signal) => request(`/edu${path}`, {
  signal, headers: { Authorization: `Bearer ${token}` },
})
