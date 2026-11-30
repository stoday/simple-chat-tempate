// @vitest-environment jsdom

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import ChatMessage from './ChatMessage.vue'


describe('ChatMessage agent execution details', () => {
  it('shows thinking, correlates tool activity, and keeps details collapsed', async () => {
    const message = {
      id: '11',
      role: 'assistant',
      content: '部分回答',
      status: 'pending',
      thinkingStatus: '正在查詢資料',
      files: [],
      executionEvents: [
        {
          type: 'tool_call',
          sequence: 2,
          payload: { call_id: 'call-1', name: 'lookup_customer', status: 'started', arguments: { id: 7 } }
        },
        {
          type: 'tool_result',
          sequence: 3,
          payload: { call_id: 'call-1', name: 'lookup_customer', status: 'success', result: { count: 2 } }
        }
      ]
    }
    const wrapper = mount(ChatMessage, { props: { message } })

    expect(wrapper.text()).toContain('部分回答')
    expect(wrapper.text()).toContain('正在查詢資料')
    const details = wrapper.get('[data-testid="execution-details"]')
    expect(details.attributes('open')).toBeUndefined()
    expect(details.text()).toContain('執行詳情')
    expect(details.text()).toContain('lookup_customer')
    expect(details.text()).toContain('call-1')
    expect(details.text()).toContain('count')

    await wrapper.setProps({ message: { ...message, status: 'stopped', thinkingStatus: '' } })
    expect(wrapper.text()).toContain('已停止生成')
  })

  it('shows the safe stream error while preserving partial content', () => {
    const wrapper = mount(ChatMessage, { props: { message: {
      id: '12',
      role: 'assistant',
      content: '可保留的部分',
      status: 'error',
      streamError: { message: 'Response generation failed.' },
      files: [],
      executionEvents: []
    } } })

    expect(wrapper.text()).toContain('可保留的部分')
    expect(wrapper.text()).toContain('Response generation failed.')
  })

  it('renders SQL workflow stages with readable labels and statuses', () => {
    const wrapper = mount(ChatMessage, { props: { message: {
      id: '13',
      role: 'assistant',
      content: '查詢完成',
      status: 'completed',
      files: [],
      executionEvents: [
        {
          type: 'workflow_stage',
          sequence: 1,
          payload: { stage: 'planning', status: 'completed' }
        },
        {
          type: 'workflow_stage',
          sequence: 2,
          payload: { stage: 'repair', status: 'started', attempt: 1 }
        }
      ]
    } } })

    expect(wrapper.text()).toContain('分析查詢需求')
    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).toContain('修復 SQL')
    expect(wrapper.text()).toContain('第 1 次')
    expect(wrapper.text()).not.toContain('workflow_stage')
  })

  it('uses the saved attachment for a generated chart mentioned at a legacy root URL', () => {
    const name = 'monthly_sales_trend_2025_r32.png'
    const legacyUrl = `/chat_uploads/${name}`
    const attachmentUrl = `/chat_uploads/user_2/generated_reply/tool_output/${name}`
    const previousImageUrl = '/chat_uploads/user_2/previous.png'
    const wrapper = mount(ChatMessage, { props: { message: {
      id: '14',
      role: 'assistant',
      status: 'completed',
      content: `![本次繪圖](${legacyUrl})\n[下載本次繪圖](${legacyUrl})\n![先前圖片](${previousImageUrl})`,
      files: [{ name, url: attachmentUrl, size: 1024 }]
    } } })

    expect(wrapper.findAll('.inline-image').map((image) => image.attributes('src')))
      .toEqual([attachmentUrl, previousImageUrl])
    expect(wrapper.findAll('.inline-image-download').map((link) => link.attributes('href')))
      .toEqual([attachmentUrl, previousImageUrl])
    expect(wrapper.get('.message-content a').attributes('href')).toBe(attachmentUrl)
  })
})


describe('ChatMessage code copy', () => {
  const source = 'if True:\n    print("繁體中文")\n'
  let wrapper

  const mountCode = () => {
    wrapper = mount(ChatMessage, {
      attachTo: document.body,
      props: { message: {
        id: '15',
        role: 'assistant',
        status: 'completed',
        content: '```python\n' + source + '```',
        files: []
      } }
    })
    return flushPromises()
  }

  afterEach(() => {
    wrapper?.unmount()
    document.getSelection().removeAllRanges()
    delete document.execCommand
    vi.unstubAllGlobals()
  })

  it('renders one copy button and copies the original source', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    await mountCode()

    expect(wrapper.findAll('.message-content pre')).toHaveLength(1)
    expect(wrapper.findAll('.copy-btn')).toHaveLength(1)
    await wrapper.get('.copy-btn').trigger('click')
    expect(writeText).toHaveBeenCalledWith(source)
    expect(wrapper.get('.copy-btn').text()).toBe('已複製')
  })

  it.each([undefined, new DOMException('Denied', 'NotAllowedError')])(
    'copies the selected source when the clipboard API is unavailable or denied (%s)',
    async (error) => {
      const clipboard = error ? { writeText: vi.fn().mockRejectedValue(error) } : undefined
      vi.stubGlobal('navigator', { clipboard })
      document.execCommand = vi.fn(() => {
        expect(document.getSelection().toString()).toBe(source)
        return true
      })
      await mountCode()

      await wrapper.get('.code-block-details .copy-btn').trigger('click')
      expect(document.execCommand).toHaveBeenCalledWith('copy')
      expect(wrapper.get('.copy-btn').text()).toBe('已複製')
    }
  )

  it('leaves the source selected with a manual copy message when copying is blocked', async () => {
    vi.stubGlobal('navigator', { clipboard: undefined })
    document.execCommand = vi.fn(() => false)
    await mountCode()

    await wrapper.get('.code-block-details .copy-btn').trigger('click')
    expect(document.getSelection().toString()).toBe(source)
    expect(wrapper.get('.copy-btn').text()).toBe('請手動複製')
  })
})
