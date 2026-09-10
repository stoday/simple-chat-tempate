<script setup>
import { ref } from 'vue'

defineProps({
  msg: String,
})

const count = ref(0)
</script>

<template>
  <h1>{{ msg }}</h1>

  <div class="card">
    <button type="button" @click="count++">計數：{{ count }}</button>
    <p>
      編輯 <code>components/HelloWorld.vue</code> 以測試 HMR
    </p>
  </div>

  <p>
    查看
    <a href="https://vuejs.org/guide/quick-start.html#local" target="_blank"
      >create-vue</a
    >，這是官方的 Vue + Vite 起始範本
  </p>
  <p>
    在
    <a
      href="https://vuejs.org/guide/scaling-up/tooling.html#ide-support"
      target="_blank"
      >Vue 文件的擴充指南</a
    >中進一步了解 Vue 的 IDE 支援。
  </p>
  <p class="read-the-docs">點選 Vite 與 Vue 標誌以深入了解</p>
</template>

<style scoped>
.read-the-docs {
  color: #888;
}
</style>
