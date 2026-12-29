<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import hljs from 'highlight.js'
import { copyCode } from './copyCode'

const props = defineProps(['value'])
const code = ref(null)
const showJson = ref(false)
const formatted = ref('')
const copied = ref(false)
let timer

const sqlStart = /^(?:;?\s*WITH\s+.+?\s+AS\s*\(|SELECT\s+|DECLARE\s+@|EXEC(?:UTE)?\s+|INSERT\s+INTO\s+|UPDATE\s+\S+\s+SET\s+|DELETE\s+FROM\s+)/is

function sqlText(value, key = '') {
  if (typeof value !== 'string') return ''
  const text = value.trim()
  const fenced = text.match(/^```(?:sql|tsql|transactsql)\s*\n([\s\S]*?)\n?```$/i)
  if (fenced) return fenced[1].trim()
  if (/^(?:sql|sql_query|sql_statement|generated_sql)$/i.test(key) && text !== '[REDACTED]') return text
  return sqlStart.test(text) ? text : ''
}

const display = computed(() => {
  let data = props.value
  if (typeof data === 'string') {
    const text = data.trim().replace(/^```json\s*\n([\s\S]*?)\n?```$/i, '$1')
    if (/^[{\[]/.test(text)) {
      try { data = JSON.parse(text) } catch { /* Keep partial previews as text. */ }
    }
  }
  if (!data || typeof data !== 'object') {
    return { sql: sqlText(data), text: String(data ?? '') }
  }

  // Keep the JSON intact. The SQL view is a separate reading aid.
  const queries = []
  const json = JSON.stringify(data, (key, value) => {
    if (key && (/sql/i.test(key) || /^(query|statement|content)$/i.test(key))) {
      const sql = sqlText(value, key)
      if (sql) queries.push(sql)
    }
    return value
  }, 2)
  return { sql: queries.join('\n\n'), json }
})

watch(display, async ({ sql }, _, onCleanup) => {
  showJson.value = false
  formatted.value = ''
  if (!sql) return
  let stale = false
  onCleanup(() => { stale = true })
  try {
    const { formatDialect, transactsql } = await import('sql-formatter')
    if (!stale) formatted.value = formatDialect(sql, { dialect: transactsql, tabWidth: 2 })
  } catch {
    // Unsupported dialects and incomplete statements keep their original whitespace.
  }
}, { immediate: true })

const language = computed(() => {
  if (display.value.sql && !showJson.value) return 'sql'
  return display.value.json ? 'json' : ''
})
const source = computed(() => language.value === 'sql'
  ? formatted.value || display.value.sql
  : display.value.json)
const markup = computed(() => hljs.highlight(source.value, { language: language.value }).value)

watch(source, () => { copied.value = false })
async function copy() {
  copied.value = await copyCode(code.value)
  clearTimeout(timer)
  timer = setTimeout(() => { copied.value = false }, 1800)
}
onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <div v-if="language" class="tool-code">
    <div class="toolbar">
      <template v-if="display.sql && display.json">
        <button type="button" :aria-pressed="!showJson" @click="showJson = false">SQL</button>
        <button type="button" :aria-pressed="showJson" @click="showJson = true">完整 JSON</button>
      </template>
      <span v-else>{{ language.toUpperCase() }}</span>
      <button type="button" class="copy" @click="copy">
        <i :class="copied ? 'ph ph-check' : 'ph ph-copy'"></i>
        {{ copied ? '已複製' : '複製' }}
      </button>
    </div>
    <pre tabindex="0" :aria-label="language.toUpperCase()"><code ref="code" class="hljs" v-html="markup"></code></pre>
  </div>
  <pre v-else-if="display.text" class="tool-text">{{ display.text }}</pre>
</template>

<style scoped>
.tool-code {
  margin-top: var(--space-2);
  background: #151b26;
  border: 1px solid var(--border-light);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  background: #202938;
  padding: 0.3rem 0.5rem;
  color: #bac7dc;
  font-size: 0.75rem;
  font-weight: 600;
}
.toolbar > span { padding-inline: 0.4rem; }
.toolbar button {
  background: transparent;
  color: inherit;
  font: inherit;
  padding: 0.25rem 0.45rem;
  border: none;
  border-radius: 4px;
  cursor: pointer;
}
.toolbar button:hover, button[aria-pressed="true"] {
  background: #34445c;
  color: #fff;
}
.copy { margin-left: auto; }
pre {
  margin: 0;
  max-height: 26rem;
  overflow: auto;
  white-space: pre;
  text-align: left;
  tab-size: 2;
}
pre code.hljs, .tool-text {
  font: 0.8rem/1.65 Consolas, 'SFMono-Regular', monospace;
}
pre code.hljs {
  background: transparent;
  overflow: visible;
  padding: 0.75rem 1rem;
  white-space: inherit;
}
.tool-text {
  margin-top: var(--space-2);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--text-secondary);
}
</style>
