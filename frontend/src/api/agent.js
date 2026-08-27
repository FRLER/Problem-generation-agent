import request from '../utils/request'
import { getToken } from '../utils/auth'

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL || ''

export function analyseApi(data) {
  return request.post('/agent/analyse', data)
}

/** 原生 EventSource 不支持 POST；使用 fetch 读取带 JWT 的 SSE 响应。 */
export async function analyseStream(data, onEvent) {
  const response = await fetch(`${apiBaseUrl}/agent/analyse/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${getToken()}`
    },
    body: JSON.stringify(data)
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(error.detail || '流式请求失败')
  }
  if (!response.body) throw new Error('当前浏览器不支持流式响应')

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done })

    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const event = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      const payload = event.split('\n').find((line) => line.startsWith('data: '))?.slice(6)
      if (payload && payload !== '[DONE]') onEvent(JSON.parse(payload))
      boundary = buffer.indexOf('\n\n')
    }
    if (done) break
  }
}
