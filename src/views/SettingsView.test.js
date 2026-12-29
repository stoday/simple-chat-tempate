// @vitest-environment jsdom

import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '../stores/auth'
import { useAppConfigStore } from '../stores/appConfig'
import SettingsView from './SettingsView.vue'

const { apiClient } = vi.hoisted(() => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() }
}))
vi.mock('../services/api', () => ({ default: apiClient }))
vi.mock('../router', () => ({ default: { push: vi.fn() } }))

let wrapper
let pinia
let auth

const openSettings = async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: SettingsView }] })
  wrapper = mount(SettingsView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return wrapper
}

const fillNewUser = async () => {
  await wrapper.get('[data-testid="open-create-user"]').trigger('click')
  const form = wrapper.get('form[aria-label="新增使用者"]')
  await form.get('input[name="email"]').setValue('new@example.com')
  await form.get('input[name="display_name"]').setValue('New User')
  await form.get('input[name="password"]').setValue('initialpassword123')
  await form.get('select[name="role"]').setValue('user')
  return form
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
  auth = useAuthStore()
  auth.user = { id: 1, email: 'admin@example.com', displayName: 'Admin', role: 'admin' }
  auth.token = 'admin-session'
  const appConfig = useAppConfigStore()
  appConfig.config = { ...appConfig.config, roles: { allowed: ['admin', 'user'], default_role: 'user' } }
  apiClient.get.mockResolvedValue({ data: [] })
})

it('keeps drafts separate, restores examples and saves only the selected role', async () => {
  const data = ['user', 'sale'].map(role => ({ role, enabled: false, prompt: role, example: role }))
  apiClient.get.mockImplementation(async url => ({ data: url === '/admin/role-restrictions' ? data : [] }))
  apiClient.patch.mockImplementation(async (_, payload) => ({ data: payload }))
  await openSettings()
  const form = wrapper.get('form[aria-label="角色限制設定"]')
  const prompt = form.get('textarea')
  expect(prompt.element.value).toBe('user')
  await prompt.setValue('draft')
  await form.get('select').setValue('sale')
  expect(prompt.element.value).toBe('sale')
  await form.get('input').setValue(true)
  await prompt.setValue('   ')
  expect(form.get('[type=submit]').element.disabled).toBe(true)
  await prompt.setValue('禁止查詢成本')
  await form.trigger('submit')
  await flushPromises()
  expect(apiClient.patch).toHaveBeenCalledWith('/admin/role-restrictions',
    { role: 'sale', enabled: true, prompt: '禁止查詢成本' })
  await form.findAll('button')[0].trigger('click')
  expect(prompt.element.value).toBe('sale')
  await form.findAll('button')[1].trigger('click')
  expect(prompt.element.value).toBe('禁止查詢成本')
  await form.get('select').setValue('user')
  expect(prompt.element.value).toBe('draft')
})

it('preserves the draft when saving fails and allows retrying', async () => {
  const rule = { role: 'user', prompt: '原設定', example: '範例', enabled: true }
  apiClient.get.mockImplementation(async url => ({ data: url === '/admin/role-restrictions' ? [rule] : [] }))
  apiClient.patch.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: { ...rule, prompt: '新設定' } })
  await openSettings()
  const form = wrapper.get('form[aria-label="角色限制設定"]')
  await form.get('textarea').setValue('新設定')
  await form.trigger('submit')
  await flushPromises()
  expect(form.text()).toContain('儲存失敗')
  expect(form.get('textarea').element.value).toBe('新設定')
  await form.trigger('submit')
  await flushPromises()
  expect(form.text()).toContain('已儲存')
})

it('does not fetch role restrictions for regular users', async () => {
  auth.user.role = 'user'
  await openSettings()
  expect(wrapper.text()).not.toContain('角色限制設定')
  expect(apiClient.get).not.toHaveBeenCalledWith('/admin/role-restrictions')
})

afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
})

describe('Ollama context settings', () => {
  it('previews an unsaved profile, rejects overflow and saves custom budgets', async () => {
    const base = { max_input_tokens: 24576, max_output_tokens: 6144, reserve_tokens: 2048,
      history_tokens: 6144, tool_tokens: 8192, rag_tokens: 3000, history_rounds: 10, agent_rounds: 10 }
    const tools = { sql_result_tokens: 2048, python_result_tokens: 2048, search_result_tokens: 1024,
      sql_markdown_tokens: 1024, sql_preview_rows: 3, sql_large_rows: 25, sql_output_tokens: 4096,
      file_output_tokens: 3072 }
    const config = { model_name: 'ollama:gemma4:26b', context_window: 32768, auto_budget: true,
      auto_tool_budget: true, ...tools, tool_profiles: { 32768: tools,
        65536: { ...tools, sql_result_tokens: 4096, sql_preview_rows: 5, sql_large_rows: 50 } },
      ...base, profiles: { 32768: base, 65536: { ...base, max_input_tokens: 53248,
        max_output_tokens: 8192, reserve_tokens: 4096, tool_tokens: 24576 } } }
    apiClient.get.mockImplementation(async url => ({ data: url === '/admin/llm-config' ? config : [] }))
    apiClient.post.mockResolvedValue({ data: { ok: true, detail: '載入容量達標。' } })
    apiClient.patch.mockImplementation(async (_, payload) => ({ data: { ...config, ...payload } }))
    await openSettings()
    const panel = wrapper.get('.budget')
    expect(panel.get('.tool-fields').text()).toContain('2,048')
    await panel.findAll('.choices button')[1].trigger('click')
    expect(panel.get('.tool-fields').text()).toContain('4,096')
    expect(panel.text()).toContain('53,248')
    await panel.get('.btn').trigger('click')
    await flushPromises()
    expect(apiClient.post).toHaveBeenCalledWith('/admin/llm-config/test-context',
      { model_name: config.model_name, context_window: 65536 })
    expect(panel.text()).toContain('載入容量達標')
    expect(apiClient.patch).not.toHaveBeenCalled()
    expect(panel.get('[name=summary_enabled]').element.checked).toBe(true)
    await panel.get('[name=summary_threshold]').setValue(75)
    await panel.get('[name=summary_tokens]').setValue(2048)
    await panel.get('[name=summary_keep_rounds]').setValue(3)
    await panel.get('input[type=checkbox]').setValue(false)
    const input = panel.get('[name=max_input_tokens]')
    await input.setValue(60000)
    expect(panel.get('[role=alert]').text()).toContain('超出容量')
    const form = wrapper.get('.llm-config-form')
    expect(form.get('button[type=submit]').element.disabled).toBe(true)
    await input.setValue(52000)
    await panel.get('[name=tool_tokens]').setValue(8000)
    expect(panel.get('.tool-fields').text()).toContain('2,000')
    await panel.get('[name=auto_tool_budget]').setValue(false)
    await panel.get('[name=sql_preview_rows]').setValue(80)
    expect(form.get('button[type=submit]').element.disabled).toBe(true)
    await panel.get('.restore').trigger('click')
    expect(panel.get('[name=sql_preview_rows]').element.value).toBe('5')
    await panel.get('[name=sql_preview_rows]').setValue(8)
    await form.trigger('submit')
    await flushPromises()
    expect(apiClient.patch).toHaveBeenCalledWith('/admin/llm-config', expect.objectContaining({
      context_window: 65536, auto_budget: false, max_input_tokens: 52000,
      auto_tool_budget: false, sql_result_tokens: 2000, sql_preview_rows: 8,
      summary_enabled: true, summary_threshold: 75, summary_tokens: 2048, summary_keep_rounds: 3
    }))
    expect(panel.get('[name=max_input_tokens]').element.value).toBe('52000')
    expect(panel.get('[name=sql_preview_rows]').element.value).toBe('8')
    await panel.findAll('.choices button')[0].trigger('click')
    expect(panel.get('[name=sql_preview_rows]').element.value).toBe('8')
    await panel.get('[name=auto_tool_budget]').setValue(true)
    expect(panel.get('.tool-fields').text()).toContain('3 筆')
    expect(panel.text()).not.toContain('載入容量達標')
  })
})

describe('settings user management', () => {
  it('creates a user in the list while keeping the admin signed in', async () => {
    apiClient.post.mockResolvedValue({ data: { id: 2, email: 'new@example.com', display_name: 'New User', role: 'user' } })
    await openSettings()
    const form = await fillNewUser()
    await form.trigger('submit')
    await flushPromises()

    expect(apiClient.post).toHaveBeenCalledWith('/users', {
      email: 'new@example.com', display_name: 'New User', password: 'initialpassword123', role: 'user'
    })
    expect(wrapper.get('.users-table').text()).toContain('new@example.com')
    expect(wrapper.text()).toContain('使用者已新增。')
    expect(wrapper.find('form[aria-label="新增使用者"]').exists()).toBe(false)
    expect(auth.user.id).toBe(1)
    expect(auth.token).toBe('admin-session')
    await wrapper.get('[data-testid="open-create-user"]').trigger('click')
    expect(wrapper.get('input[name="password"]').element.value).toBe('')
  })

  it('shows configured roles and sends the selected role', async () => {
    useAppConfigStore().config.roles = { allowed: ['admin', 'user', 'engineer'], default_role: 'engineer' }
    apiClient.post.mockResolvedValue({ data: { id: 2, email: 'new@example.com', display_name: 'New User', role: 'engineer' } })
    await openSettings()
    await wrapper.get('[data-testid="open-create-user"]').trigger('click')
    const form = wrapper.get('form[aria-label="新增使用者"]')
    expect(form.get('select[name="role"]').element.value).toBe('engineer')
    await form.get('input[name="email"]').setValue('new@example.com')
    await form.get('input[name="password"]').setValue('initialpassword123')
    await form.trigger('submit')
    await flushPromises()
    expect(apiClient.post).toHaveBeenCalledWith('/users', expect.objectContaining({ role: 'engineer' }))
    expect(wrapper.get('.users-table').text()).toContain('engineer')
  })

  it('keeps the form open and shows a duplicate email error', async () => {
    apiClient.post.mockRejectedValue({ response: { data: { detail: 'Email already registered' } } })
    await openSettings()
    const form = await fillNewUser()
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('此 Email 已有帳號')
    expect(form.get('input[name="email"]').element.value).toBe('new@example.com')
    expect(wrapper.get('.users-table').text()).not.toContain('new@example.com')
    expect(form.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
  })

  it('clears the initial password when creation is cancelled', async () => {
    await openSettings()
    const form = await fillNewUser()
    await form.get('button[type="button"]').trigger('click')
    expect(apiClient.post).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="open-create-user"]').trigger('click')
    expect(wrapper.get('input[name="password"]').element.value).toBe('')
  })

  it('prevents duplicate submissions while creation is pending', async () => {
    let complete
    apiClient.post.mockImplementation(() => new Promise((resolve) => { complete = resolve }))
    await openSettings()
    const form = await fillNewUser()
    await form.trigger('submit')
    expect(form.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    await form.trigger('submit')
    expect(apiClient.post).toHaveBeenCalledTimes(1)
    complete({ data: { id: 2, email: 'new@example.com', display_name: 'New User', role: 'user' } })
    await flushPromises()
    expect(wrapper.text()).toContain('使用者已新增。')
  })

  it('hides user management from ordinary users', async () => {
    auth.user = { id: 2, email: 'user@example.com', role: 'user' }
    await openSettings()
    expect(wrapper.find('[data-testid="open-create-user"]').exists()).toBe(false)
    expect(wrapper.find('.users-table').exists()).toBe(false)
    expect(apiClient.get).not.toHaveBeenCalled()
  })

  it('removes a user from the list after a confirmed deletion', async () => {
    apiClient.get.mockImplementation(async url => ({ data: url === '/users' ? [{ id: 2, email: 'delete@example.com', display_name: 'Delete Me', role: 'user' }] : [] }))
    apiClient.delete.mockResolvedValue({ data: { detail: 'User deleted' } })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    await openSettings()
    await wrapper.get('button[aria-label="刪除使用者"]').trigger('click')
    await flushPromises()
    expect(apiClient.delete).toHaveBeenCalledWith('/users/2')
    expect(wrapper.get('.users-table').text()).not.toContain('delete@example.com')
    expect(wrapper.text()).toContain('使用者已刪除。')
  })

  it('keeps the user when deletion is cancelled', async () => {
    apiClient.get.mockImplementation(async url => ({ data: url === '/users' ? [{ id: 2, email: 'keep@example.com', role: 'user' }] : [] }))
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    await openSettings()
    await wrapper.get('button[aria-label="刪除使用者"]').trigger('click')
    await flushPromises()
    expect(apiClient.delete).not.toHaveBeenCalled()
    expect(wrapper.get('.users-table').text()).toContain('keep@example.com')
  })
})
