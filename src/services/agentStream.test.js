import { describe, expect, it, vi } from 'vitest'

import {
  applyAgentEvent,
  hydrateAgentEventState,
  readSseEvents,
  streamAgentEvents
} from './agentStream'


const responseWithByteCuts = (text, cuts) => {
  const bytes = new TextEncoder().encode(text)
  const chunks = []
  let start = 0
  for (const end of cuts) {
    chunks.push(bytes.slice(start, end))
    start = end
  }
  chunks.push(bytes.slice(start))
  return new Response(
    new ReadableStream({
      start(controller) {
        chunks.forEach((chunk) => controller.enqueue(chunk))
        controller.close()
      }
    }),
    { headers: { 'Content-Type': 'text/event-stream' } }
  )
}


const workflowEvent = (sequence, payload) => ({
  version: 1,
  type: 'workflow_stage',
  message_id: '11',
  sequence,
  timestamp: `2026-08-24T00:00:0${sequence}.000Z`,
  payload
})


describe('readSseEvents', () => {
  it('discards truncated data until the server replays a full event', async () => {
    const stream = readSseEvents(new Response(': keep-alive\n\ndata: {"version":1,'))
    expect((await stream.next()).done).toBe(true)
  })

  it('ignores heartbeat comments and cancels stalled reads', async () => {
    vi.useFakeTimers()
    try {
      const cancel = vi.fn()
      const body = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(': keep-alive\n\n'))
        },
        cancel
      })
      const check = expect(readSseEvents(new Response(body)).next()).rejects.toThrow('逾時')
      await vi.advanceTimersByTimeAsync(299999)
      expect(cancel).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(2)
      await check
      expect(cancel).toHaveBeenCalledOnce()
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not retry failed authentication', async () => {
    await expect(readSseEvents(new Response('', { status: 401 })).next())
      .rejects.toMatchObject({ permanent: true })
  })

  it('parses versioned events across arbitrary UTF-8 network chunks', async () => {
    const body = [
      'id: 1\r\ndata: {"version":1,"type":"thinking","message_id":7,"sequence":1,"timestamp":"2026-08-18T00:00:00.000Z","payload":{"kind":"stage","text":"分析資料"}}\r\n\r\n',
      'id: 2\ndata: {"version":1,"type":"answer_delta","message_id":7,"sequence":2,"timestamp":"2026-08-18T00:00:01.000Z","payload":{"delta":"完成"}}\n\n'
    ].join('')
    const response = responseWithByteCuts(body, [1, 9, 57, 131, 166, 205])

    const events = []
    for await (const event of readSseEvents(response)) {
      events.push(event)
    }

    expect(events.map((event) => event.type)).toEqual(['thinking', 'answer_delta'])
    expect(events.map((event) => event.sequence)).toEqual([1, 2])
    expect(events[0].payload.text).toBe('分析資料')
    expect(events[1].payload.delta).toBe('完成')
  })
})


describe('applyAgentEvent', () => {
  it('replaces a provisional tool preamble and resumes without duplicate text', () => {
    let message = { id: '7', status: 'pending', content: '', lastSequence: 0 }
    const send = (sequence, delta, replace = false) => {
      message = applyAgentEvent(message, {
        version: 1, message_id: 7, type: 'answer_delta', sequence, payload: { delta, replace }
      })
    }
    send(1, '查詢中')
    expect(message.content).toBe('查詢中')
    send(2, '', true)
    expect(message.content).toBe('')
    send(3, '第一段')
    send(3, '第一段')
    expect(message.content).toBe('第一段')
    send(4, '第二段')
    expect(message.content).toBe('第一段第二段')
  })

  it('deduplicates ordered events and preserves execution details with partial text', () => {
    const base = {
      id: '7',
      content: '',
      status: 'pending',
      lastSequence: 0,
      executionEvents: []
    }
    const envelope = (sequence, type, payload) => ({
      version: 1,
      type,
      message_id: 7,
      sequence,
      timestamp: `2026-08-18T00:00:0${sequence}.000Z`,
      payload
    })

    let message = applyAgentEvent(
      base,
      envelope(1, 'thinking', { kind: 'stage', text: '分析資料' })
    )
    message = applyAgentEvent(
      message,
      envelope(2, 'tool_call', { call_id: 'call-1', name: 'lookup', status: 'started' })
    )
    message = applyAgentEvent(
      message,
      envelope(3, 'tool_result', { call_id: 'call-1', name: 'lookup', status: 'success' })
    )
    message = applyAgentEvent(message, envelope(4, 'answer_delta', { delta: '完成' }))
    message = applyAgentEvent(message, envelope(4, 'answer_delta', { delta: '完成' }))
    message = applyAgentEvent(message, envelope(5, 'stopped', { reason: 'user_requested' }))
    message = applyAgentEvent(message, envelope(6, 'answer_delta', { delta: '不應出現' }))

    expect(message.content).toBe('完成')
    expect(message.status).toBe('stopped')
    expect(message.lastSequence).toBe(5)
    expect(message.thinkingStatus).toBe('')
    expect(message.executionEvents.map((event) => event.type)).toEqual([
      'thinking',
      'tool_call',
      'tool_result'
    ])
  })

  it('keeps workflow stage events in the message execution timeline', () => {
    const message = {
      id: '11',
      content: '',
      lastSequence: 0,
      executionEvents: [],
      streamTerminal: false,
      thinkingStatus: ''
    }
    const event = workflowEvent(1, { stage: 'planning', status: 'completed' })

    const next = applyAgentEvent(message, event)

    expect(next.executionEvents).toEqual([event])
    expect(next.lastSequence).toBe(1)
  })
})


describe('hydrateAgentEventState', () => {
  it('restores persisted execution details without appending answer text twice', () => {
    const events = [
      { version: 1, type: 'thinking', message_id: 7, sequence: 1, timestamp: 'one', payload: { text: 'Checking' } },
      { version: 1, type: 'answer_delta', message_id: 7, sequence: 2, timestamp: 'two', payload: { delta: 'partial' } }
    ]

    const hydrated = hydrateAgentEventState({
      id: '7',
      content: 'partial',
      status: 'pending'
    }, events)

    expect(hydrated.content).toBe('partial')
    expect(hydrated.lastSequence).toBe(2)
    expect(hydrated.thinkingStatus).toBe('Checking')
    expect(hydrated.executionEvents).toEqual([events[0]])
  })

  it('hydrates persisted workflow stage events after reload', () => {
    const events = [
      workflowEvent(1, { stage: 'planning', status: 'completed' }),
      { version: 1, type: 'done', message_id: '11', sequence: 2, timestamp: 'two', payload: {} }
    ]

    const hydrated = hydrateAgentEventState({
      id: '11',
      content: '',
      status: 'pending'
    }, events)

    expect(hydrated.executionEvents).toEqual([events[0]])
    expect(hydrated.streamTerminal).toBe(true)
  })
})


describe('streamAgentEvents', () => {
  it('times out connection setup without aborting future retries', async () => {
    vi.useFakeTimers()
    try {
      const controller = new AbortController()
      const fetchImpl = (_, { signal }) => new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason))
      })
      const stream = streamAgentEvents({ url: '/events', signal: controller.signal, fetchImpl })
      const check = expect(stream.next()).rejects.toThrow('逾時')
      await vi.advanceTimersByTimeAsync(300001)
      await check
      expect(controller.signal.aborted).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('authenticates with a bearer header and resumes by sequence without a URL token', async () => {
    const body = 'id: 4\ndata: {"version":1,"type":"done","message_id":7,"sequence":4,"timestamp":"2026-08-18T00:00:04.000Z","payload":{}}\n\n'
    const fetchImpl = vi.fn(async () => responseWithByteCuts(body, [11, 49]))
    const controller = new AbortController()

    const events = []
    for await (const event of streamAgentEvents({
      url: '/api/messages/7/stream',
      token: 'browser-secret',
      afterSequence: 3,
      signal: controller.signal,
      fetchImpl
    })) {
      events.push(event)
    }

    expect(events).toHaveLength(1)
    expect(fetchImpl).toHaveBeenCalledWith(
      '/api/messages/7/stream?after_sequence=3',
      expect.objectContaining({
        headers: { Authorization: 'Bearer browser-secret', Accept: 'text/event-stream' },
        signal: expect.any(AbortSignal)
      })
    )
    expect(fetchImpl.mock.calls[0][0]).not.toContain('browser-secret')
  })
})
