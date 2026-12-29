const FRAME_BOUNDARY = /\r?\n\r?\n/
const TERMINAL_TYPES = new Set(['done', 'error', 'stopped'])


export class AgentStreamGapError extends Error {
  constructor(expected, received) {
    super(`Agent stream 序號不連續：預期 ${expected}，收到 ${received}`)
    this.name = 'AgentStreamGapError'
    this.expected = expected
    this.received = received
  }
}


export const applyAgentEvent = (message, event) => {
  if (String(event.message_id) !== String(message.id)) return message
  const lastSequence = message.lastSequence || 0
  if (message.streamTerminal || event.sequence <= lastSequence) return message
  if (event.sequence !== lastSequence + 1) {
    throw new AgentStreamGapError(lastSequence + 1, event.sequence)
  }

  const next = {
    ...message,
    lastSequence: event.sequence,
    executionEvents: [...(message.executionEvents || [])]
  }
  if (event.type === 'answer_delta') {
    const prefix = event.payload?.replace ? '' : (message.content || '')
    next.content = prefix + (event.payload?.delta || '')
  } else if (event.type === 'thinking') {
    next.thinkingStatus = event.payload?.text || ''
    next.executionEvents.push(event)
  } else if (event.type === 'tool_call' || event.type === 'tool_result') {
    next.executionEvents.push(event)
  } else if (event.type === 'workflow_stage') {
    next.executionEvents.push(event)
  } else if (event.type === 'done') {
    next.status = 'completed'
    next.streamTerminal = true
  } else if (event.type === 'stopped') {
    next.status = 'stopped'
    next.stoppedAt = event.timestamp
    next.streamTerminal = true
  } else if (event.type === 'error') {
    next.status = 'error'
    next.streamError = event.payload
    next.streamTerminal = true
  }
  if (TERMINAL_TYPES.has(event.type)) next.thinkingStatus = ''
  return next
}


export const hydrateAgentEventState = (message, events = []) => {
  const ordered = [...events]
    .filter((event) => String(event.message_id) === String(message.id))
    .sort((left, right) => left.sequence - right.sequence)
  const executionEvents = ordered.filter((event) => (
    event.type === 'thinking' || event.type === 'tool_call' || event.type === 'tool_result' || event.type === 'workflow_stage'
  ))
  const terminal = [...ordered].reverse().find((event) => TERMINAL_TYPES.has(event.type))
  const latestThinking = [...ordered].reverse().find((event) => event.type === 'thinking')
  const error = terminal?.type === 'error' ? terminal.payload : null

  return {
    ...message,
    lastSequence: ordered.at(-1)?.sequence || 0,
    executionEvents,
    thinkingStatus: terminal ? '' : (latestThinking?.payload?.text || ''),
    streamTerminal: Boolean(terminal),
    streamError: error
  }
}


const parseFrame = (frame) => {
  const dataLines = []
  for (const line of frame.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue
    const separator = line.indexOf(':')
    const field = separator === -1 ? line : line.slice(0, separator)
    const rawValue = separator === -1 ? '' : line.slice(separator + 1)
    const value = rawValue.startsWith(' ') ? rawValue.slice(1) : rawValue
    if (field === 'data') dataLines.push(value)
  }
  if (!dataLines.length) return null
  const event = JSON.parse(dataLines.join('\n'))
  if (event.version !== 1) {
    throw new Error(`不支援的 Agent stream 版本：${event.version}`)
  }
  return event
}


export async function* readSseEvents(response) {
  if (!response.ok) {
    const error = new Error(`Agent stream 要求失敗，狀態碼：${response.status}`)
    error.permanent = [400, 401, 403, 404, 410, 422].includes(response.status)
    throw error
  }
  if (!response.body) {
    throw new Error('Agent stream 回應沒有可讀取的內容。')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    while (true) {
      const { value, done } = await readWithTimeout(reader)
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done })

      let boundary = FRAME_BOUNDARY.exec(buffer)
      while (boundary) {
        const frame = buffer.slice(0, boundary.index)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        const event = parseFrame(frame)
        if (event) yield event
        boundary = FRAME_BOUNDARY.exec(buffer)
      }

      if (done) break
    }
  } finally {
    // A sequence gap or early return must release the previous subscription.
    reader.cancel().catch(() => {})
    reader.releaseLock()
  }
  // Discard partial frames on EOF. Resume from the last complete SSE event.
}


const STREAM_TIMEOUT_MS = 5 * 60 * 1000

async function readWithTimeout(reader) {
  let timer
  try {
    return await Promise.race([
      reader.read(),
      new Promise((_, reject) => {
        timer = setTimeout(() => {
          reject(new Error('串流連線逾時。'))
        }, STREAM_TIMEOUT_MS)
      })
    ])
  } finally {
    clearTimeout(timer)
  }
}

export async function* streamAgentEvents({
  url,
  token,
  afterSequence = 0,
  signal,
  fetchImpl = fetch
}) {
  const separator = url.includes('?') ? '&' : '?'
  const requestUrl = `${url}${separator}after_sequence=${Math.max(0, afterSequence)}`
  const request = new AbortController()
  const stop = () => request.abort()
  if (signal?.aborted) return
  signal?.addEventListener('abort', stop, { once: true })
  const timer = setTimeout(stop, STREAM_TIMEOUT_MS)
  try {
    const response = await fetchImpl(requestUrl, {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: 'text/event-stream'
      },
      signal: request.signal
    })
    clearTimeout(timer)
    yield* readSseEvents(response)
  } catch (error) {
    if (request.signal.aborted && !signal?.aborted) throw new Error('串流連線逾時。')
    throw error
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', stop)
  }
}
