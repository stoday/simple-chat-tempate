<script setup>
import { reactive, ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import apiClient from '../services/api'
import ContextBudget from '../components/ContextBudget.vue'
import { useAuthStore } from '../stores/auth'
import { useAppConfigStore } from '../stores/appConfig'

const router = useRouter()
const authStore = useAuthStore()
const appConfigStore = useAppConfigStore()
const { config } = storeToRefs(appConfigStore)

const isAdmin = computed(() => authStore.user?.role === 'admin')
const canEditDisplayName = computed(() => isAdmin.value)
const roleOptions = computed(() => {
  const roles = config.value?.roles?.allowed
  return Array.isArray(roles) && roles.length ? roles : ['admin', 'user']
})
const roleLabel = (role) => ({ admin: '管理員', user: '使用者' })[role] || role

const restrictions = ref([])
const selectedRole = ref('')
const activeRule = computed(() => restrictions.value.find(rule => rule.role === selectedRole.value))
const savingRule = ref(false)
const restrictionError = ref('')
const restrictionPath = '/admin/role-restrictions'

async function loadRestrictions() {
  restrictionError.value = ''
  try {
    const { data } = await apiClient.get(restrictionPath)
    restrictions.value = data.map(({ role, enabled, prompt, example }) => ({
      role, enabled, prompt, example, saved: { enabled, prompt },
    }))
    selectedRole.value = (data.find(rule => rule.role === 'user') || data[0])?.role
  } catch {
    restrictionError.value = '無法載入角色限制設定。'
  }
}

async function saveRestriction() {
  const rule = activeRule.value
  if (!rule || savingRule.value || (rule.enabled && !rule.prompt.trim())) return
  savingRule.value = true
  rule.notice = null
  try {
    const { data } = await apiClient.patch(restrictionPath, {
      role: rule.role, enabled: rule.enabled, prompt: rule.prompt.trim(),
    })
    Object.assign(rule, data)
    rule.saved = { enabled: data.enabled, prompt: data.prompt }
    rule.notice = { type: 'success', text: '已儲存，下一次提問生效。' }
  } catch {
    rule.notice = { type: 'error', text: '儲存失敗，請再試一次。' }
  } finally {
    savingRule.value = false
  }
}

const accountForm = reactive({
  email: '',
  displayName: '',
  password: '',
})

const accountStatus = ref(null)
const accountSaving = ref(false)

watch(
  () => authStore.user,
  (val) => {
    accountForm.email = val?.email || ''
    accountForm.displayName = val?.displayName || ''
    accountForm.password = ''
  },
  { immediate: true },
)

const submitAccount = async () => {
  if (!authStore.user) return
  const payload = {}
  if (accountForm.email && accountForm.email !== authStore.user.email) {
    payload.email = accountForm.email
  }
  if (canEditDisplayName.value && accountForm.displayName !== (authStore.user.displayName || '')) {
    payload.display_name = accountForm.displayName
  }
  if (accountForm.password) {
    payload.password = accountForm.password
  }
  if (Object.keys(payload).length === 0) {
    accountStatus.value = { type: 'info', text: '沒有需要儲存的變更。' }
    return
  }
  accountSaving.value = true
  accountStatus.value = null
  try {
    const { data } = await apiClient.patch(`/users/${authStore.user.id}`, payload)
    authStore.syncUserFromApi(data)
    accountStatus.value = { type: 'success', text: '帳號已更新。' }
    accountForm.password = ''
  } catch (err) {
    accountStatus.value = {
      type: 'error',
      text: err?.response?.data?.detail || '更新帳號失敗。',
    }
  } finally {
    accountSaving.value = false
  }
}

const users = ref([])
const usersLoading = ref(false)
const adminNotice = ref(null)
const showCreateUser = ref(false)
const creatingUser = ref(false)
const newUserForm = reactive({ email: '', display_name: '', password: '', role: 'user' })

const resetNewUser = () => {
  const defaultRole = config.value?.roles?.default_role || 'user'
  Object.assign(newUserForm, {
    email: '', display_name: '', password: '',
    role: roleOptions.value.includes(defaultRole) ? defaultRole : roleOptions.value[0],
  })
}

const openCreateUser = () => {
  resetNewUser()
  adminNotice.value = null
  showCreateUser.value = true
}

const cancelCreateUser = () => {
  showCreateUser.value = false
  resetNewUser()
}

const createUser = async () => {
  if (!isAdmin.value || creatingUser.value) return
  creatingUser.value = true
  adminNotice.value = null
  try {
    const { data } = await apiClient.post('/users', { ...newUserForm })
    users.value = [...users.value, data]
    cancelCreateUser()
    adminNotice.value = { type: 'success', text: '使用者已新增。' }
  } catch (err) {
    const detail = err?.response?.data?.detail
    const messages = {
      'Email already registered': '此 Email 已有帳號，請使用其他 Email。',
      'Invalid role': '角色無效，請重新選擇。',
      'password cannot be longer than 72 bytes': '密碼過長，請縮短後再試。',
    }
    adminNotice.value = {
      type: 'error',
      text: messages[detail] || (typeof detail === 'string' ? detail : '新增使用者失敗，請確認 Email 與密碼格式。'),
    }
  } finally {
    creatingUser.value = false
  }
}

const ragFiles = ref([])
const ragLoading = ref(false)
const ragNotice = ref(null)
const ragUploading = ref(false)
const ragDragActive = ref(false)
const ragIndexing = ref(false)
const ragIndexStatus = ref({ indexing: false, started_at: null, indexed_files: [] })
const mssqlNotice = ref(null)
const mssqlSaving = ref(false)
const mssqlTesting = ref(false)
const mssqlForm = reactive({
  server: '',
  database: '',
  username: '',
  password: '',
  useTrusted: false
})
const llmNotice = ref(null)
const llmSaving = ref(false)
const llmTestState = reactive({ llm: 'idle', embedding: 'idle' })
const llmTestNotice = reactive({ llm: null, embedding: null })
const llmForm = reactive({
  model_name: '',
  embedding_model: '',
  temperature: 0.7,
  max_input_tokens: 1048576,
  max_output_tokens: 8192,
  system_prompt: ''
})
const profiles = ref({})
const toolProfiles = ref({})
const context = ref({ context_window: 32768, auto_budget: true })
const isOllama = computed(() => /^ollama:/i.test(llmForm.model_name.trim()))
const budgetError = ref('')
const applyLlm = (data) => {
  profiles.value = data?.profiles || {}
  toolProfiles.value = data?.tool_profiles || {}
  const context_window = data?.context_window || 32768
  const values = {
    context_window, auto_budget: data?.auto_budget ?? true,
    auto_tool_budget: data?.auto_tool_budget ?? true,
    summary_enabled: data?.summary_enabled ?? true, summary_threshold: data?.summary_threshold ?? 80,
    summary_tokens: data?.summary_tokens ?? 4096, summary_keep_rounds: data?.summary_keep_rounds ?? 4
  }
  for (const key of Object.keys(profiles.value[context_window] || {})) {
    values[key] = data[key]
  }
  for (const key of Object.keys(toolProfiles.value[context_window] || {})) {
    values[key] = data[key]
  }
  context.value = values
  Object.assign(llmForm, {
    model_name: data?.model_name || '', embedding_model: data?.embedding_model || '',
    temperature: data?.temperature ?? 0.7, max_input_tokens: data?.max_input_tokens ?? 1048576,
    max_output_tokens: data?.max_output_tokens ?? 8192, system_prompt: data?.system_prompt || ''
  })
}
const editingUserId = ref(null)
const editForm = reactive({
  email: '',
  displayName: '',
  role: 'user',
  password: '',
})

const loadUsers = async () => {
  if (!isAdmin.value) return
  usersLoading.value = true
  adminNotice.value = null
  try {
    const { data } = await apiClient.get('/users')
    users.value = data
  } catch (err) {
    adminNotice.value = { type: 'error', text: err?.response?.data?.detail || '載入使用者失敗。' }
  } finally {
    usersLoading.value = false
  }
}

const loadRagFiles = async () => {
  if (!isAdmin.value) return
  ragLoading.value = true
  ragNotice.value = null
  try {
    const { data } = await apiClient.get('/admin/rag-files')
    ragFiles.value = Array.isArray(data) ? data : []
  } catch (err) {
    ragNotice.value = { type: 'error', text: err?.response?.data?.detail || '載入 RAG 檔案失敗。' }
  } finally {
    ragLoading.value = false
  }
}

const formatIndexTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-TW', {
    timeZone: 'Asia/Taipei',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false
  }).format(date)
}

const getIndexedAt = (fileId) => {
  const indexed = ragIndexStatus.value?.indexed_files || []
  const targetId = Number(fileId)
  const match = indexed.find((item) => Number(item.file_id) === targetId)
  return match?.indexed_at || null
}

const getIndexStatus = (file) => file?.index_status || (getIndexedAt(file?.id) ? 'indexed' : 'pending')

const indexStatusLabel = (file) => {
  const labels = {
    pending: '等待建立',
    indexed: '已建立',
    rebuild_required: '需要重建',
    failed: '失敗',
  }
  return labels[getIndexStatus(file)] || '等待建立'
}

const loadRagIndexStatus = async () => {
  if (!isAdmin.value) return
  try {
    const { data } = await apiClient.get('/admin/rag-files/index/status')
    ragIndexStatus.value = {
      indexing: !!data?.indexing,
      started_at: data?.started_at || null,
      indexed_files: Array.isArray(data?.indexed_files) ? data.indexed_files : []
    }
  } catch (err) {
    ragIndexStatus.value = { indexing: false, started_at: null, indexed_files: [] }
  }
}

const buildRagIndex = async () => {
  if (!isAdmin.value) return
  ragIndexing.value = true
  ragNotice.value = null
  const startedAt = new Date().toISOString()
  ragIndexStatus.value = {
    indexing: true,
    started_at: startedAt,
    indexed_files: ragIndexStatus.value?.indexed_files || []
  }
  try {
    const payload = {
      file_ids: ragFiles.value.map((file) => file.id),
      rebuild: false,
    }
    const { data } = await apiClient.post('/admin/rag-files/index', payload)
    ragNotice.value = { type: 'success', text: data?.detail || '已接受建立索引的要求。' }
  } catch (err) {
    ragNotice.value = { type: 'error', text: err?.response?.data?.detail || '建立索引失敗。' }
  } finally {
    ragIndexing.value = false
    await loadRagIndexStatus()
  }
}

const loadMssqlConfig = async () => {
  if (!isAdmin.value) return
  mssqlNotice.value = null
  try {
    const { data } = await apiClient.get('/admin/mssql-config')
    mssqlForm.server = data?.server || ''
    mssqlForm.database = data?.database || ''
    mssqlForm.username = data?.username || ''
    mssqlForm.password = data?.password || ''
    mssqlForm.useTrusted = !!data?.use_trusted
  } catch (err) {
    mssqlNotice.value = { type: 'error', text: err?.response?.data?.detail || '載入 MSSQL 設定失敗。' }
  }
}

const loadLlmConfig = async () => {
  if (!isAdmin.value) return
  llmNotice.value = null
  try {
    const { data } = await apiClient.get('/admin/llm-config')
    applyLlm(data)
  } catch (err) {
    llmNotice.value = { type: 'error', text: err?.response?.data?.detail || '載入 LLM 設定失敗。' }
  }
}

onMounted(() => {
  if (isAdmin.value) {
    loadRestrictions()
    loadUsers()
    loadRagFiles()
    loadRagIndexStatus()
    loadMssqlConfig()
    loadLlmConfig()
  }
})

watch(isAdmin, (value) => {
  if (value) loadRestrictions()
  else restrictions.value = []
  if (value && users.value.length === 0) {
    loadUsers()
  }
  if (value && ragFiles.value.length === 0) {
    loadRagFiles()
    loadRagIndexStatus()
    loadMssqlConfig()
    loadLlmConfig()
  }
})

const startEditUser = (user) => {
  editingUserId.value = user.id
  editForm.email = user.email
  editForm.displayName = user.display_name || user.displayName || ''
  editForm.role = user.role
  editForm.password = ''
}

const cancelEditUser = () => {
  editingUserId.value = null
  editForm.email = ''
  editForm.displayName = ''
  editForm.role = 'user'
  editForm.password = ''
}

const saveUser = async () => {
  if (!editingUserId.value) return
  const original = users.value.find((u) => u.id === editingUserId.value)
  if (!original) return
  const payload = {}
  if (editForm.email !== original.email) payload.email = editForm.email
  if (editForm.displayName !== (original.display_name || original.displayName || '')) {
    payload.display_name = editForm.displayName
  }
  if (editForm.role !== original.role) payload.role = editForm.role
  if (editForm.password) payload.password = editForm.password
  if (Object.keys(payload).length === 0) {
    adminNotice.value = { type: 'info', text: '此使用者沒有需要儲存的變更。' }
    cancelEditUser()
    return
  }
  adminNotice.value = null
  try {
    const { data } = await apiClient.patch(`/users/${editingUserId.value}`, payload)
    users.value = users.value.map((u) => (u.id === data.id ? data : u))
    if (authStore.user && data.id === authStore.user.id) {
      authStore.syncUserFromApi(data)
      accountForm.email = authStore.user.email
      accountForm.displayName = authStore.user.displayName || ''
    }
    adminNotice.value = { type: 'success', text: '使用者已更新。' }
  } catch (err) {
    adminNotice.value = { type: 'error', text: err?.response?.data?.detail || '更新使用者失敗。' }
  } finally {
    cancelEditUser()
  }
}

const deleteUser = async (user) => {
  if (!window.confirm(`確定要刪除 ${user.email} 嗎？`)) return
  try {
    await apiClient.delete(`/users/${user.id}`)
    users.value = users.value.filter((u) => u.id !== user.id)
    adminNotice.value = { type: 'success', text: '使用者已刪除。' }
  } catch (err) {
    adminNotice.value = { type: 'error', text: err?.response?.data?.detail || '刪除使用者失敗。' }
  }
}

const formatBytes = (bytes = 0) => {
  if (!bytes || Number.isNaN(bytes)) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let size = bytes
  let unitIndex = 0
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024
    unitIndex += 1
  }
  return `${size.toFixed(size >= 10 || unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`
}

const uploadRagFiles = async (files) => {
  if (!files.length) return
  ragUploading.value = true
  ragNotice.value = null
  const formData = new FormData()
  files.forEach((file) => formData.append('files', file))
  try {
    await apiClient.post('/admin/rag-files', formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    })
    await loadRagFiles()
    ragNotice.value = { type: 'success', text: '檔案已上傳。' }
  } catch (err) {
    ragNotice.value = { type: 'error', text: err?.response?.data?.detail || '上傳檔案失敗。' }
  } finally {
    ragUploading.value = false
  }
}

const handleRagUpload = async (event) => {
  const files = Array.from(event.target.files || [])
  await uploadRagFiles(files)
  event.target.value = ''
}

const handleRagDrop = async (event) => {
  event.preventDefault()
  ragDragActive.value = false
  const files = Array.from(event.dataTransfer?.files || [])
  await uploadRagFiles(files)
}

const handleRagDragOver = (event) => {
  event.preventDefault()
  ragDragActive.value = true
}

const handleRagDragLeave = () => {
  ragDragActive.value = false
}

const deleteRagFile = async (file) => {
  if (!window.confirm(`確定要刪除 ${file.file_name} 嗎？`)) return
  ragNotice.value = null
  try {
    await apiClient.delete(`/admin/rag-files/${file.id}`)
    ragFiles.value = ragFiles.value.filter((item) => item.id !== file.id)
    ragNotice.value = { type: 'success', text: '檔案已刪除。' }
  } catch (err) {
    ragNotice.value = { type: 'error', text: err?.response?.data?.detail || '刪除檔案失敗。' }
  }
}

const downloadRagFile = async (file) => {
  ragNotice.value = null
  try {
    const response = await apiClient.get(`/admin/rag-files/${file.id}/download`, {
      responseType: 'blob'
    })
    const url = window.URL.createObjectURL(response.data)
    const link = document.createElement('a')
    link.href = url
    link.download = file.file_name || 'download'
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.URL.revokeObjectURL(url)
  } catch (err) {
    ragNotice.value = { type: 'error', text: err?.response?.data?.detail || '下載檔案失敗。' }
  }
}

const saveMssqlConfig = async () => {
  mssqlSaving.value = true
  mssqlNotice.value = null
  try {
    const payload = {
      server: mssqlForm.server || null,
      database: mssqlForm.database || null,
      username: mssqlForm.username || null,
      password: mssqlForm.password || null,
      use_trusted: mssqlForm.useTrusted
    }
    const { data } = await apiClient.put('/admin/mssql-config', payload)
    mssqlForm.server = data?.server || ''
    mssqlForm.database = data?.database || ''
    mssqlForm.username = data?.username || ''
    mssqlForm.password = data?.password || ''
    mssqlForm.useTrusted = !!data?.use_trusted
    mssqlNotice.value = { type: 'success', text: 'MSSQL 設定已儲存。' }
  } catch (err) {
    mssqlNotice.value = { type: 'error', text: err?.response?.data?.detail || '儲存 MSSQL 設定失敗。' }
  } finally {
    mssqlSaving.value = false
  }
}

const testMssqlConfig = async () => {
  mssqlTesting.value = true
  mssqlNotice.value = null
  try {
    const payload = {
      server: mssqlForm.server || null,
      database: mssqlForm.database || null,
      username: mssqlForm.username || null,
      password: mssqlForm.password || null,
      use_trusted: mssqlForm.useTrusted
    }
    const { data } = await apiClient.post('/admin/mssql-config/test', payload)
    if (data?.ok) {
      mssqlNotice.value = { type: 'success', text: data.detail || '連線成功。' }
    } else {
      mssqlNotice.value = { type: 'error', text: data?.detail || '連線失敗。' }
    }
  } catch (err) {
    mssqlNotice.value = { type: 'error', text: err?.response?.data?.detail || '連線失敗。' }
  } finally {
    mssqlTesting.value = false
  }
}

const saveLlmConfig = async () => {
  if (isOllama.value && budgetError.value) return
  llmSaving.value = true
  llmNotice.value = null
  try {
    const payload = {
      model_name: llmForm.model_name,
      embedding_model: llmForm.embedding_model,
      temperature: Number(llmForm.temperature),
      max_input_tokens: Number(llmForm.max_input_tokens),
      max_output_tokens: Number(llmForm.max_output_tokens),
      ...(isOllama.value ? context.value : {}),
      system_prompt: llmForm.system_prompt || null
    }
    const { data } = await apiClient.patch('/admin/llm-config', payload)
    applyLlm(data)
    llmNotice.value = { type: 'success', text: 'LLM 設定已儲存。' }
  } catch (err) {
    llmNotice.value = { type: 'error', text: err?.response?.data?.detail || '儲存 LLM 設定失敗。' }
  } finally {
    llmSaving.value = false
  }
}

const testLlmModel = async () => {
  llmTestState.llm = 'testing'
  llmTestNotice.llm = null
  try {
    const { data } = await apiClient.post('/admin/llm-config/test', {
      model_name: llmForm.model_name,
      ...(isOllama.value ? { context_window: context.value.context_window } : {}),
    })
    llmTestNotice.llm = { type: data?.ok ? 'success' : 'error', text: data?.detail || 'LLM 模型測試失敗。' }
  } catch (err) {
    llmTestNotice.llm = { type: 'error', text: err?.response?.data?.detail || 'LLM 模型測試失敗。' }
  } finally {
    llmTestState.llm = 'idle'
  }
}

const testEmbeddingModel = async () => {
  llmTestState.embedding = 'testing'
  llmTestNotice.embedding = null
  try {
    const { data } = await apiClient.post('/admin/embedding-config/test', {
      embedding_model: llmForm.embedding_model,
    })
    llmTestNotice.embedding = { type: data?.ok ? 'success' : 'error', text: data?.detail || 'Embedding 模型測試失敗。' }
  } catch (err) {
    llmTestNotice.embedding = { type: 'error', text: err?.response?.data?.detail || 'Embedding 模型測試失敗。' }
  } finally {
    llmTestState.embedding = 'idle'
  }
}
</script>

<template>
  <div class="settings-page">
    <header class="settings-header">
      <button class="btn btn-ghost" @click="router.push('/')">
        <i class="ph ph-arrow-left"></i>
        返回對話
      </button>
      <div>
        <h1>設定</h1>
        <p>管理帳號偏好與工作空間使用者。</p>
        <span class="app-version">前端版本 {{ config?.app?.version || 'dev' }}</span>
      </div>
    </header>

    <section class="card">
      <h2>我的帳號</h2>
      <p>在此編輯您的帳號資料。</p>

      <form class="form-grid" @submit.prevent="submitAccount">
        <label>
          Email
          <input type="email" v-model="accountForm.email" required />
        </label>
        <label v-if="canEditDisplayName">
          顯示名稱
          <input type="text" v-model="accountForm.displayName" />
        </label>
        <label>
          新密碼
          <input type="password" v-model="accountForm.password" placeholder="留白以保留目前密碼" />
        </label>
        <div class="actions">
          <button class="btn btn-primary" type="submit" :disabled="accountSaving">
            <i class="ph ph-floppy-disk"></i>
            儲存變更
          </button>
        </div>
      </form>

      <p v-if="accountStatus" :class="['status', accountStatus.type]">
        {{ accountStatus.text }}
      </p>
    </section>

    <section v-if="isAdmin" class="card">
      <div class="section-header">
        <div>
          <h2>使用者管理</h2>
          <p>管理員可以新增使用者、更新角色，或從工作空間移除使用者。</p>
        </div>
        <div class="edit-actions">
          <button v-if="!showCreateUser" class="btn btn-primary" type="button" data-testid="open-create-user" @click="openCreateUser">
            <i class="ph ph-user-plus"></i>
            新增使用者
          </button>
          <button class="btn btn-secondary" @click="loadUsers" :disabled="usersLoading || creatingUser">
            <i class="ph ph-arrows-clockwise"></i>
            重新整理
          </button>
        </div>
      </div>

      <form v-if="showCreateUser" class="form-grid" aria-label="新增使用者" @submit.prevent="createUser">
        <label>
          Email
          <input name="email" type="email" v-model="newUserForm.email" autocomplete="off" required :disabled="creatingUser" />
        </label>
        <label>
          顯示名稱
          <input name="display_name" type="text" v-model="newUserForm.display_name" maxlength="120" :disabled="creatingUser" />
        </label>
        <label>
          初始密碼
          <input name="password" type="password" v-model="newUserForm.password" autocomplete="new-password" minlength="8" maxlength="128" required :disabled="creatingUser" />
          <small class="field-help">至少 8 個字元。建立後請將初始密碼另行提供給使用者。</small>
        </label>
        <label>
          角色
          <select name="role" v-model="newUserForm.role" required :disabled="creatingUser">
            <option v-for="role in roleOptions" :key="role" :value="role">{{ roleLabel(role) }}</option>
          </select>
        </label>
        <div class="actions edit-actions">
          <button class="btn btn-ghost" type="button" :disabled="creatingUser" @click="cancelCreateUser">取消</button>
          <button class="btn btn-primary" type="submit" :disabled="creatingUser || usersLoading">
            {{ creatingUser ? '正在新增...' : '建立帳號' }}
          </button>
        </div>
      </form>

      <p v-if="adminNotice" :class="['status', adminNotice.type]">
        {{ adminNotice.text }}
      </p>

      <div v-if="usersLoading" class="loading-state">
        正在載入使用者...
      </div>

      <table v-else class="users-table">
        <thead>
          <tr>
            <th>Email</th>
            <th>名稱</th>
            <th>角色</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="user in users" :key="user.id">
            <td>
              <div v-if="editingUserId === user.id">
                <input type="email" v-model="editForm.email" />
              </div>
              <div v-else>
                {{ user.email }}
              </div>
            </td>
            <td>
              <div v-if="editingUserId === user.id">
                <input type="text" v-model="editForm.displayName" />
              </div>
              <div v-else>
                {{ user.display_name || user.displayName || '未命名' }}
              </div>
            </td>
            <td>
              <div v-if="editingUserId === user.id">
                <select v-model="editForm.role">
                  <option v-for="role in roleOptions" :key="role" :value="role">
                    {{ roleLabel(role) }}
                  </option>
                </select>
              </div>
              <div v-else>
                <span class="role-chip" :class="user.role">{{ roleLabel(user.role) }}</span>
              </div>
            </td>
            <td class="row-actions">
              <div v-if="editingUserId === user.id" class="edit-actions">
                <input type="password" v-model="editForm.password" placeholder="留白以保留目前密碼" />
                <button class="btn btn-primary" type="button" @click="saveUser">
                  儲存
                </button>
                <button class="btn btn-ghost" type="button" @click="cancelEditUser">
                  取消
                </button>
              </div>
              <div v-else>
                <button class="icon-btn" type="button" @click="startEditUser(user)" title="編輯使用者" aria-label="編輯使用者">
                  <i class="ph ph-pencil-simple"></i>
                </button>
                <button class="icon-btn danger" type="button" @click="deleteUser(user)" :disabled="authStore.user?.id === user.id" title="刪除使用者" aria-label="刪除使用者">
                  <i class="ph ph-trash"></i>
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="isAdmin" class="card">
      <div class="section-header">
        <div>
          <h2>角色限制設定</h2>
          <p>範例只限制 ERP 資料的使用。啟用並儲存後生效，已儲存的規則可按「載入範例」更新。</p>
        </div>
      </div>
      <p v-if="restrictionError" class="status error" role="alert">
        {{ restrictionError }}
        <button class="btn btn-ghost" @click="loadRestrictions">重新載入</button>
      </p>
      <form v-else-if="activeRule" class="form-grid" aria-label="角色限制設定" @submit.prevent="saveRestriction">
        <label>選擇角色
          <select v-model="selectedRole" :disabled="savingRule">
            <option v-for="rule in restrictions" :key="rule.role" :value="rule.role">
              {{ roleLabel(rule.role) }} · {{ rule.saved.enabled ? '已啟用' : '未啟用' }}
              {{ rule.enabled !== rule.saved.enabled || rule.prompt !== rule.saved.prompt ? '（未儲存）' : '' }}
            </option>
          </select>
        </label>
        <label class="rule-toggle">
          <input type="checkbox" v-model="activeRule.enabled" :disabled="savingRule" @change="activeRule.notice = null" />
          啟用角色限制
        </label>
        <label class="full-width">限制說明
          <textarea v-model="activeRule.prompt" rows="5" maxlength="2000" :disabled="savingRule"
            @input="activeRule.notice = null" placeholder="請說明限制的資料來源與事項，例如禁止用 ERP 資料計算毛利率"></textarea>
          <span class="field-help">{{ activeRule.prompt.length }} / 2000 字 · 未指定資料來源時，限制適用所有來源。提示詞無法保證阻擋所有行為，敏感資料仍需存取權限保護。</span>
          <span v-if="activeRule.enabled && !activeRule.prompt.trim()" role="alert">啟用時請填寫限制說明。</span>
        </label>
        <div class="full-width rule-actions">
          <button type="button" class="btn btn-ghost" :disabled="savingRule"
            @click="activeRule.prompt = activeRule.example; activeRule.notice = null">載入範例</button>
          <button type="button" class="btn btn-ghost" :disabled="savingRule"
            @click="Object.assign(activeRule, activeRule.saved); activeRule.notice = null">取消變更</button>
          <button class="btn btn-primary" type="submit" :disabled="savingRule || (activeRule.enabled && !activeRule.prompt.trim())">
            {{ savingRule ? '儲存中…' : '儲存角色限制' }}
          </button>
          <span v-if="activeRule.notice" role="status" :class="['status', activeRule.notice.type]">{{ activeRule.notice.text }}</span>
        </div>
      </form>
      <p v-else class="field-help">{{ selectedRole === undefined ? '尚未設定角色。' : '載入中…' }}</p>
    </section>

    <section v-if="isAdmin" class="card">
      <div class="section-header">
        <div>
          <h2>RAG 檔案庫</h2>
          <p>上傳供檢索使用的知識檔案，並管理現有資源。</p>
        </div>
        <div class="section-actions">
          <button
            class="btn btn-primary"
            @click="buildRagIndex"
            :disabled="ragLoading || ragUploading || ragIndexing || !ragFiles.length"
          >
            <i class="ph ph-graph"></i>
            {{ ragIndexing ? '正在建立索引...' : '建立向量索引' }}
          </button>
          <button class="btn btn-secondary" @click="loadRagFiles" :disabled="ragLoading">
            <i class="ph ph-arrows-clockwise"></i>
            重新整理
          </button>
        </div>
      </div>

      <p v-if="ragNotice" :class="['status', ragNotice.type]">
        {{ ragNotice.text }}
      </p>
      <p class="status info">
        索引狀態：{{ ragIndexStatus.indexing ? '正在建立' : '閒置' }}
        <span v-if="ragIndexStatus.started_at">・開始時間 {{ formatIndexTime(ragIndexStatus.started_at) }}</span>
      </p>

      <div
        class="upload-row upload-dropzone"
        :class="{ active: ragDragActive }"
        @dragover="handleRagDragOver"
        @dragleave="handleRagDragLeave"
        @drop="handleRagDrop"
      >
        <label class="upload-pill">
          <input
            type="file"
            class="upload-input"
            multiple
            accept=".pdf,.doc,.docx,.md,.csv,.txt,.xls,.xlsx,.ppt,.pptx"
            @change="handleRagUpload"
            :disabled="ragUploading"
          />
          <i class="ph ph-upload-simple"></i>
          {{ ragUploading ? '上傳中...' : '新增檔案' }}
        </label>
        <span class="hint">將檔案拖放到這裡，或點選「新增檔案」。</span>
        <span class="hint">支援格式：PDF、DOC、DOCX、MD、CSV、TXT、XLS、XLSX、PPT、PPTX。</span>
      </div>

      <div v-if="ragLoading" class="loading-state">
        正在載入檔案...
      </div>

      <table v-else class="users-table">
        <thead>
          <tr>
            <th>檔案</th>
            <th>大小</th>
            <th>上傳時間</th>
            <th>索引</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="file in ragFiles" :key="file.id">
            <td>{{ file.file_name }}</td>
            <td>{{ formatBytes(file.size_bytes) }}</td>
            <td>{{ file.created_at }}</td>
            <td>
              <span>{{ indexStatusLabel(file) }}</span>
              <small v-if="file.indexed_at"> ({{ formatIndexTime(file.indexed_at) }})</small>
              <small v-if="file.index_error" class="field-help">{{ file.index_error }}</small>
            </td>
            <td>
              <button class="btn btn-ghost" type="button" @click="downloadRagFile(file)">
                <i class="ph ph-download-simple"></i>
                下載
              </button>
              <button class="btn btn-ghost danger" type="button" @click="deleteRagFile(file)">
                <i class="ph ph-trash"></i>
                移除
              </button>
            </td>
          </tr>
          <tr v-if="!ragFiles.length">
            <td colspan="5">尚未上傳任何檔案。</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="isAdmin" class="card">
      <div class="section-header">
        <div>
          <h2>MSSQL 連線</h2>
          <p>設定查詢工具使用的資料庫連線。</p>
        </div>
      </div>

      <p v-if="mssqlNotice" :class="['status', mssqlNotice.type]">
        {{ mssqlNotice.text }}
      </p>

      <form class="form-grid" @submit.prevent="saveMssqlConfig">
        <label>
          伺服器 (host:port)
          <input type="text" v-model="mssqlForm.server" placeholder="localhost,1433" />
        </label>
        <label>
          資料庫
          <input type="text" v-model="mssqlForm.database" placeholder="master" />
        </label>
        <label>
          使用者名稱
          <input type="text" v-model="mssqlForm.username" />
        </label>
        <label>
          密碼
          <input type="password" v-model="mssqlForm.password" />
        </label>
        <label class="checkbox-row">
          <input type="checkbox" v-model="mssqlForm.useTrusted" />
          使用 Windows 整合驗證
        </label>
        <div class="actions">
          <button class="btn btn-primary" type="submit" :disabled="mssqlSaving">
            <i class="ph ph-floppy-disk"></i>
            儲存連線
          </button>
          <button class="btn btn-ghost" type="button" :disabled="mssqlTesting" @click="testMssqlConfig">
            <i class="ph ph-plug"></i>
            {{ mssqlTesting ? '測試中...' : '測試連線' }}
          </button>
        </div>
      </form>
    </section>

    <section v-if="isAdmin" class="card">
      <div class="section-header">
        <div>
          <h2>LLM 設定</h2>
          <p>調整助理行為與模型設定。</p>
        </div>
      </div>

      <p v-if="llmNotice" :class="['status', llmNotice.type]">
        {{ llmNotice.text }}
      </p>

      <form class="form-grid llm-config-form" :class="{ ollama: isOllama }" @submit.prevent="saveLlmConfig">
        <label>
          模型名稱
          <input type="text" v-model="llmForm.model_name" placeholder="ollama:http://127.0.0.1:11434@gemma4:26b" />
          <small class="field-help">範例：gemini:gemini-2.5-flash、openai:gpt-4o、ollama:http://127.0.0.1:11434@gemma4:26b</small>
          <button class="btn btn-ghost test-model-btn" type="button" :disabled="llmTestState.llm === 'testing'" @click="testLlmModel">
            <i :class="['ph', llmTestState.llm === 'testing' ? 'ph-circle-notch spinning' : 'ph-play']"></i>
            {{ llmTestState.llm === 'testing' ? '測試中...' : '測試 LLM 模型' }}
          </button>
          <small v-if="llmTestNotice.llm" :class="['test-result', llmTestNotice.llm.type]">{{ llmTestNotice.llm.text }}</small>
        </label>
        <label>
          Temperature ({{ llmForm.temperature }})
          <input type="range" v-model="llmForm.temperature" min="0" max="1" step="0.1" />
        </label>
        <label v-if="!isOllama">
          輸入 Token 上限
          <input type="number" min="1" v-model="llmForm.max_input_tokens" />
        </label>
        <label v-if="!isOllama">
          輸出 Token 上限
          <input type="number" min="1" v-model="llmForm.max_output_tokens" />
        </label>
        <ContextBudget v-if="isOllama" v-model="context" class="full-width"
          :profiles="profiles" :tool-profiles="toolProfiles" :model-name="llmForm.model_name"
          @validation="budgetError = $event" />
        <label class="full-width">
          Embedding 模型
          <input type="text" v-model="llmForm.embedding_model" placeholder="gemini:gemini-embedding-001" />
          <small class="field-help">範例：gemini:gemini-embedding-001 或 openai:text-embedding-3-small</small>
          <button class="btn btn-ghost test-model-btn" type="button" :disabled="llmTestState.embedding === 'testing'" @click="testEmbeddingModel">
            <i :class="['ph', llmTestState.embedding === 'testing' ? 'ph-circle-notch spinning' : 'ph-play']"></i>
            {{ llmTestState.embedding === 'testing' ? '測試中...' : '測試 Embedding 模型' }}
          </button>
          <small v-if="llmTestNotice.embedding" :class="['test-result', llmTestNotice.embedding.type]">{{ llmTestNotice.embedding.text }}</small>
        </label>
        <label class="full-width">
          System Prompt
          <textarea v-model="llmForm.system_prompt" rows="4" placeholder="設定助理的人設..."></textarea>
        </label>
        <div class="actions">
          <button class="btn btn-primary" type="submit" :disabled="llmSaving || (isOllama && !!budgetError)">
            <i class="ph ph-floppy-disk"></i>
            儲存 LLM 設定
          </button>
        </div>
      </form>
    </section>
  </div>
</template>

<style scoped>
.settings-page {
  padding: 2rem;
  color: var(--text-primary);
  min-height: 100vh;
  background: radial-gradient(circle at top right, #1e293b 0%, var(--bg-primary) 100%);
}

.settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1.5rem;
  margin-bottom: 2rem;
}

.settings-header h1 {
  margin: 0;
  font-size: 1.5rem;
}

.card {
  background: rgba(15, 23, 42, 0.7);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 1rem;
  padding: 1.5rem;
  margin-bottom: 2rem;
  box-shadow: 0 20px 25px -5px rgb(0 0 0 / 0.2);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 1rem;
  margin-top: 1rem;
}

.llm-config-form {
  grid-template-columns: 2fr repeat(3, minmax(0, 1fr));
}

.llm-config-form.ollama {
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
}

@media (max-width: 640px) {
  .llm-config-form.ollama { grid-template-columns: minmax(0, 1fr); }
}

.llm-config-form label { min-width: 0; overflow-wrap: anywhere; }

.full-width {
  grid-column: 1 / -1;
}

.rule-toggle, .rule-actions {
  display: flex;
  flex-flow: row wrap;
  align-items: center;
  gap: 0.75rem;
}

.rule-toggle input { width: auto; }
.rule-toggle { align-self: end; min-height: 2.5rem; }

.app-version {
  display: inline-block;
  margin-top: 0.35rem;
  font-size: 0.8rem;
  color: var(--text-tertiary);
}

label {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  font-size: 0.9rem;
  color: var(--text-secondary);
}

.field-help {
  font-size: 0.8rem;
  color: var(--text-secondary);
}

.test-model-btn {
  align-self: flex-start;
  margin-top: 0.25rem;
}

.test-result {
  font-size: 0.8rem;
}

.test-result.success {
  color: #86efac;
}

.test-result.error {
  color: #fca5a5;
}

.spinning {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 900px) {
  .llm-config-form {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

input,
select {
  background: rgba(15, 23, 42, 0.8);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 0.5rem;
  padding: 0.6rem 0.75rem;
  color: var(--text-primary);
  font-size: 0.95rem;
}

.actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
}

.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  border: none;
  border-radius: 0.5rem;
  padding: 0.5rem 1rem;
  cursor: pointer;
  font-weight: 500;
}

.btn-primary {
  background: var(--primary);
  color: #fff;
}

.btn-secondary {
  background: rgba(148, 163, 184, 0.2);
  color: var(--text-primary);
}

.btn-ghost {
  background: transparent;
  border: 1px solid rgba(148, 163, 184, 0.2);
  color: var(--text-primary);
}

.btn-ghost.danger {
  border-color: rgba(239, 68, 68, 0.4);
  color: #ef4444;
}

.status {
  margin-top: 1rem;
  padding: 0.75rem;
  border-radius: 0.5rem;
}

.status.success {
  background: rgba(34, 197, 94, 0.1);
  color: #22c55e;
}

.status.error {
  background: rgba(239, 68, 68, 0.1);
  color: #ef4444;
}

.status.info {
  background: rgba(59, 130, 246, 0.1);
  color: #3b82f6;
}

.section-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  margin-bottom: 1rem;
}

.section-actions {
  display: flex;
  align-items: center;
  gap: 0.75rem;
}

.users-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}

.users-table th,
.users-table td {
  padding: 0.75rem;
  border-bottom: 1px solid rgba(148, 163, 184, 0.15);
  text-align: left;
}

.role-chip {
  padding: 0.2rem 0.6rem;
  border-radius: 999px;
  text-transform: capitalize;
  font-size: 0.8rem;
  background: rgba(148, 163, 184, 0.2);
}

.role-chip.admin {
  background: rgba(59, 130, 246, 0.2);
  color: #3b82f6;
}

.row-actions {
  min-width: 160px;
}

.icon-btn {
  border: none;
  background: transparent;
  color: var(--text-primary);
  cursor: pointer;
  padding: 0.25rem;
  font-size: 1.1rem;
}

.icon-btn.danger {
  color: #ef4444;
}

.edit-actions {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.loading-state {
  padding: 1rem 0;
  color: var(--text-secondary);
}

.upload-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  margin-bottom: 1rem;
}

.upload-dropzone {
  padding: 0.75rem;
  border-radius: 0.75rem;
  border: 1px dashed rgba(148, 163, 184, 0.35);
  background: rgba(148, 163, 184, 0.06);
}

.upload-dropzone.active {
  border-color: rgba(59, 130, 246, 0.6);
  box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.2);
}

.upload-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  border-radius: 999px;
  border: 1px dashed rgba(148, 163, 184, 0.4);
  padding: 0.45rem 0.9rem;
  cursor: pointer;
  color: var(--text-primary);
  background: rgba(148, 163, 184, 0.08);
}

.upload-input {
  display: none;
}

.hint {
  font-size: 0.8rem;
  color: var(--text-secondary);
}

.checkbox-row {
  flex-direction: row;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.5rem;
}

@media (max-width: 768px) {
  .settings-page {
    padding: 1rem;
  }

  .settings-header {
    flex-direction: column;
    align-items: flex-start;
  }

  .users-table {
    display: block;
    overflow-x: auto;
  }
}
</style>
