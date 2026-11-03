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

afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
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
    apiClient.get.mockResolvedValue({ data: [{ id: 2, email: 'delete@example.com', display_name: 'Delete Me', role: 'user' }] })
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
    apiClient.get.mockResolvedValue({ data: [{ id: 2, email: 'keep@example.com', role: 'user' }] })
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    await openSettings()
    await wrapper.get('button[aria-label="刪除使用者"]').trigger('click')
    await flushPromises()
    expect(apiClient.delete).not.toHaveBeenCalled()
    expect(wrapper.get('.users-table').text()).toContain('keep@example.com')
  })
})
