import { CUSTOMER_SERVICE_URL } from './api'

export async function readChatEvents(token, conversationId, cursor, signal, onEvent, onOpen) {
  const response = await fetch(`${CUSTOMER_SERVICE_URL}/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/events`, {
    signal,
    headers: { Authorization: `Bearer ${token}`, 'Last-Event-ID': String(cursor), Accept: 'text/event-stream' },
  })
  if (!response.ok) {
    const error = new Error(`无法读取客服事件（${response.status}）`)
    error.status = response.status
    throw error
  }
  if (!response.body) throw new Error('客服事件响应无内容')
  onOpen()
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let event = ''
  let id = null
  let data = []
  try {
    while (!signal.aborted) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let ending
      while ((ending = /\r\n|\n|\r(?!$)/.exec(buffer))) {
        const line = buffer.slice(0, ending.index)
        buffer = buffer.slice(ending.index + ending[0].length)
        if (!line) {
          if (data.length && (id !== null || event === 'conversation_closed')) onEvent(event, JSON.parse(data.join('\n')), id)
          event = ''
          id = null
          data = []
          continue
        }
        const separator = line.indexOf(':')
        if (separator < 1) continue
        const field = line.slice(0, separator)
        const value = line.slice(separator + 1).replace(/^ /, '')
        if (field === 'event') event = value
        if (field === 'data') data.push(value)
        if (field === 'id' && /^\d+$/.test(value)) id = Number(value)
      }
    }
  } finally {
    await reader.cancel()
  }
}
