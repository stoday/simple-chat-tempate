<script setup>
import { computed, ref, watch } from 'vue'
import api from '../services/api'

const props = defineProps({ profiles: Object, toolProfiles: Object, modelName: String })
const form = defineModel({ required: true })
const emit = defineEmits(['validation'])
const fmt = n => Number(n).toLocaleString('en-US')
const fields = [
  ['max_input_tokens', '最大輸入'], ['max_output_tokens', '最大輸出'],
  ['history_tokens', '歷史對話', 0], ['tool_tokens', '工具結果'],
  ['rag_tokens', 'RAG 檢索'], ['reserve_tokens', '安全預留', 0],
  ['history_rounds', '歷史輪數', 1, 100], ['agent_rounds', 'Agent 最大輪數', 1, 50]
]
const memoryFields = [
  ['summary_threshold', '啟動門檻（%）', 10, 100],
  ['summary_tokens', '摘要 Token 上限', 128, 16384],
  ['summary_keep_rounds', '優先保留原文輪數', 1, 100]
]
const toolFields = [
  ['sql_result_tokens', '單次 SQL 結果'], ['python_result_tokens', '單次 Python 輸出'],
  ['search_result_tokens', '單次搜尋結果'], ['sql_markdown_tokens', 'SQL Markdown 壓縮門檻'],
  ['sql_output_tokens', 'SQL Agent 輸出'], ['file_output_tokens', '檔案問答輸出'],
  ['sql_preview_rows', 'SQL 預覽筆數', 1, 100], ['sql_large_rows', 'SQL 大表判斷筆數', 1, 10000]
]
const suggested = computed(() => {
  const f = form.value
  const base = props.toolProfiles?.[f.context_window]
  if (!base) return null
  const single = Math.min(base.sql_result_tokens, Math.max(1, Math.floor(f.tool_tokens / 4)))
  const half = Math.max(1, Math.floor(single / 2))
  return {
    ...base, sql_result_tokens: single, python_result_tokens: single,
    search_result_tokens: half, sql_markdown_tokens: half,
    sql_output_tokens: Math.min(base.sql_output_tokens, f.max_output_tokens),
    file_output_tokens: Math.min(base.file_output_tokens, f.max_output_tokens, f.tool_tokens)
  }
})
function useSuggestions() {
  Object.assign(form.value, suggested.value)
}
watch([suggested, () => form.value.auto_tool_budget], ([values, auto]) => {
  if (values && auto) useSuggestions()
}, { immediate: true })
const summaryCap = computed(() => Math.min(form.value.summary_tokens,
  Math.floor(form.value.history_tokens / 4), form.value.max_output_tokens))
const preset = computed(() => props.profiles[form.value.context_window])
function setProfile(size, auto) {
  form.value = { ...form.value, ...(auto ? props.profiles[size] : {}),
    context_window: size, auto_budget: auto }
}
watch(preset, value => {
  if (value && form.value.auto_budget) setProfile(form.value.context_window, true)
}, { immediate: true })
const shared = computed(() => {
  const f = form.value
  return f.max_input_tokens - f.history_tokens - f.tool_tokens - f.rag_tokens
})
const free = computed(() => {
  const f = form.value
  return f.context_window - f.max_input_tokens - f.max_output_tokens - f.reserve_tokens
})
const error = computed(() => {
  if (!preset.value) return '無法取得容量設定，請重新載入。'
  const f = form.value
  const active = [...fields, ...(f.summary_enabled ? memoryFields : []),
    ...(suggested.value && !f.auto_tool_budget ? toolFields : [])]
  for (const [key, label, min = 1, max = 262144] of active) {
    const n = form.value[key]
    if (!Number.isInteger(n) || n < min || n > max) return label + ' 請輸入 ' + min + ' 至 ' + max + ' 的整數。'
  }
  if (free.value < 0) return '輸入、輸出與預留超出容量 ' + fmt(-free.value) + ' tokens。'
  if (shared.value <= 0) return '請為系統提示、Skill 及提問保留輸入空間。'
  if (suggested.value && !f.auto_tool_budget) {
    if (Math.max(f.sql_result_tokens, f.python_result_tokens, f.search_result_tokens, f.file_output_tokens) > f.tool_tokens)
      return '單次工具上限不可超過工具結果總預算。'
    if (f.sql_markdown_tokens > f.sql_result_tokens) return 'Markdown 壓縮門檻不可超過單次 SQL 結果上限。'
    if (f.sql_preview_rows > f.sql_large_rows) return 'SQL 預覽筆數不可超過大表判斷筆數。'
    if (Math.max(f.sql_output_tokens, f.file_output_tokens) > f.max_output_tokens)
      return 'SQL Agent 與檔案問答輸出不可超過模型最大輸出。'
  }
  return ''
})
watch(error, value => emit('validation', value), { immediate: true })
const parts = computed(() => {
  const f = form.value
  const system = Math.floor(shared.value / 2)
  return [
    ['系統與 Skill', system, '#60a5fa'], ['歷史對話', f.history_tokens, '#34d399'],
    ['提問與附件', shared.value - system, '#facc15'], ['RAG', f.rag_tokens, '#c084fc'],
    ['工具結果', f.tool_tokens, '#fb923c'], ['輸出', f.max_output_tokens, '#fb7185'],
    ['安全預留', f.reserve_tokens, '#94a3b8'], ...(free.value ? [['未分配', free.value, '#64748b']] : [])
  ]
})
const testing = ref(false)
const report = ref(null)
watch(() => [props.modelName, form.value.context_window], () => { report.value = null })
async function probe() {
  const model_name = props.modelName
  const context_window = form.value.context_window
  testing.value = true
  report.value = null
  let result
  try {
    const { data } = await api.post('/admin/llm-config/test-context', { model_name, context_window })
    result = data
  } catch {
    result = { ok: false, detail: '測試失敗，請確認連線與服務狀態。' }
  } finally {
    if (model_name === props.modelName && context_window === form.value.context_window) report.value = result
    testing.value = false
  }
}
</script>

<template>
  <section class="budget" aria-label="Ollama 上下文設定">
    <div class="line">
      <strong>上下文長度 · Context</strong>
      <span>{{ fmt(form.context_window) }} tokens</span>
    </div>
    <div class="choices" role="group" aria-label="上下文長度">
      <button v-for="size in Object.keys(profiles).map(Number)" :key="size" type="button"
        :aria-pressed="form.context_window === size" @click="setProfile(size, form.auto_budget)">
        {{ size / 1024 }}K
      </button>
    </div>
    <small>較大容量會增加顯存需求，可能觸發模型重新載入。請先測試再儲存。</small>
    <div class="line">
      <strong>Token 預算</strong>
      <label class="toggle"><input type="checkbox" :checked="form.auto_budget"
        @change="setProfile(form.context_window, $event.target.checked)" /> 自動分配預算</label>
    </div>
    <div v-if="!form.auto_budget" class="fields">
      <label v-for="[key, label, min = 1, max = 262144] in fields" :key="key">{{ label }}
        <input type="number" required :name="key" :min="min" :max="max" v-model.number="form[key]" />
      </label>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-else>
      <div class="line"><span>輸入 {{ fmt(form.max_input_tokens) }}</span><span>輸出 {{ fmt(form.max_output_tokens) }}</span></div>
      <div class="bar" aria-hidden="true">
        <div v-for="[label, count, color] in parts" :key="label" :style="{ flex: count, background: color }"></div>
      </div>
      <div class="legend">
        <div v-for="[label, count, color] in parts" :key="label">
          <i :style="{ background: color }"></i>{{ label }} <b>{{ fmt(count) }}</b>
          <span>{{ +(100 * count / form.context_window).toFixed(2) }}%</span>
        </div>
      </div>
      <small>系統與提問共用 {{ fmt(shared) }} tokens，圖中各占一半供參考。歷史與工具用量按文字長度估算。
        保留最近 {{ form.history_rounds }} 輪，Agent 最多 {{ form.agent_rounds }} 輪。</small>
    </template>
    <template v-if="suggested">
      <div class="line memory">
        <strong>工具預算設定</strong>
        <label class="toggle">
          <input type="checkbox" name="auto_tool_budget" v-model="form.auto_tool_budget" />
          自動套用建議值
        </label>
      </div>
      <div class="line">
        <small>每次回覆共用 {{ fmt(form.tool_tokens) }} tokens。單次上限不會預先扣除，實際可用量取決於剩餘預算。</small>
        <button v-if="!form.auto_tool_budget" class="restore" type="button" @click="useSuggestions">
          套用建議值
        </button>
      </div>
      <div class="fields tool-fields">
        <label v-for="[key, label, min = 1, max = 262144] in toolFields" :key="key">
          {{ label }}
          <span v-if="form.auto_tool_budget" class="suggestion">{{ fmt(suggested[key]) }}
            <small>{{ key.endsWith('_rows') ? '筆' : 'tokens' }}</small>
          </span>
          <template v-else>
            <input type="number" required :name="key" :min="min" :max="max" v-model.number="form[key]" />
            <small>建議 {{ fmt(suggested[key]) }} {{ key.endsWith('_rows') ? '筆' : 'tokens' }}</small>
          </template>
        </label>
      </div>
      <small>SQL 超過筆數或 Markdown 門檻時會暫存完整資料。欄位多或內容過長時也可能提前暫存或縮減預覽。SQL Agent 輸出控制查詢規劃與 SQL 生成。</small>
    </template>
    <div class="line memory">
      <strong>對話記憶</strong>
      <label class="toggle"><input type="checkbox" name="summary_enabled" v-model="form.summary_enabled" /> 自動摘要舊對話</label>
    </div>
    <template v-if="form.summary_enabled">
      <div class="fields">
        <label v-for="[key, label, min, max] in memoryFields" :key="key">{{ label }}
          <input type="number" required :name="key" :min="min" :max="max" v-model.number="form[key]" />
        </label>
      </div>
      <small v-if="form.history_tokens < 512">歷史預算少於 512 tokens，暫停自動摘要。</small>
      <small v-else-if="!error">
        歷史用量達約 {{ fmt(Math.ceil(form.history_tokens * form.summary_threshold / 100)) }} tokens
        或超過 {{ form.history_rounds }} 輪時，使用相同模型整理較舊的內容。
        摘要最多 {{ fmt(summaryCap) }} tokens，計入歷史預算。原始訊息仍可在本對話查看。
      </small>
    </template>
    <small v-else>只帶入最近的原文，暫停讀取和更新已存的摘要。</small>
    <div class="line">
      <button class="btn btn-ghost" type="button" :disabled="testing || !preset" @click="probe">
        <i class="ph ph-gauge"></i> {{ testing ? '測試中…' : '測試 Context 容量' }}
      </button>
      <small>使用短文測試載入，不儲存設定，也不代表長文壓力測試。</small>
    </div>
    <div v-if="report" class="report" role="status">
      <strong :class="{ warning: !report.ok }">{{ report.detail }}</strong>
      <div v-if="report.model" class="legend">
        <span>模型 {{ report.model }}</span>
        <span>請求 {{ fmt(report.requested) }}</span>
        <span>實際容量 {{ report.actual ? fmt(report.actual) : '未知' }}</span>
        <span>模型駐留 GPU {{ report.gpu_percent != null ? report.gpu_percent + '%' : '未知' }}</span>
        <span>載入 {{ report.load_seconds != null ? report.load_seconds + ' 秒' : '未知' }}</span>
        <span>生成 {{ report.tokens_per_second != null ? report.tokens_per_second + ' tokens/s' : '未知' }}</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.budget { display:grid; gap: .8rem; padding: 1rem; border: 1px solid #94a3b842; border-radius: 14px; background:#0f172a55; min-width:0; font-size:.9rem; }
.line,.toggle,.legend div { display:flex; align-items:center; gap:.5rem; flex-wrap:wrap; }
.line { justify-content:space-between; }
.choices,.fields,.legend { display:grid; gap:.75rem; grid-template-columns:repeat(auto-fit,minmax(min(100%, 155px),1fr)); }
.choices { grid-template-columns:repeat(4,minmax(0,1fr)); gap:.35rem; }
.choices button,.fields input { color:inherit; background:#0f172a88; border:1px solid #94a3b84d; border-radius:8px; padding:.65rem .25rem; }
.choices button { cursor:pointer; font-weight:600; }
.btn { display:inline-flex; align-items:center; gap:.4rem; border:1px solid #60a5fa66; color:#bfdbfe; background:#2563eb22; padding:.55rem .9rem; border-radius:8px; cursor:pointer; }
.btn:disabled { cursor:wait; opacity:.65; }
.btn:hover,.choices button:hover { background:#2563eb33; }
.choices button[aria-pressed=true] { background:#2563eb44; border-color:#60a5fa; color:#bfdbfe; }
.toggle input { accent-color:#60a5fa; width:auto; }
.fields label { display:grid; gap:.4rem; }
.memory { border-top:1px solid #94a3b842; padding-top:1rem; }
.tool-fields { grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr)); }
.suggestion { color:#bfdbfe; font-size:1.06rem; font-variant-numeric:tabular-nums; }
.suggestion small { font-size:.75rem; }
.restore { cursor:pointer; background:none; border:0; color:#93c5fd; text-decoration:underline; }
.fields input { min-width:0; padding-inline:.6rem; }
.bar { display:flex; height:14px; border-radius:5px; overflow:hidden; }
.legend { grid-template-columns:repeat(auto-fit,minmax(min(100%, 215px),1fr)); font-size:.82rem; font-variant-numeric:tabular-nums; }
.legend i { width:9px; height:9px; border-radius:3px; }
.legend b { margin-left:auto; }
small,.legend span { color:var(--text-secondary); line-height:1.5; }
.report { padding:.8rem; background:#0f172a77; border-radius:8px; overflow-wrap:anywhere; }
.report strong { display:block; margin-bottom:.5rem; color:#86efac; }
[role=alert],.report .warning { color:#fca5a5; }
</style>
