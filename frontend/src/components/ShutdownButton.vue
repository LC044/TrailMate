<script setup lang="ts">
import { onUnmounted, ref } from 'vue'

const armed = ref(false)
const busy = ref(false)
const error = ref('')
let timer: number | undefined
onUnmounted(() => clearTimeout(timer))

async function shutdown() {
  if (busy.value) return
  error.value = ''
  if (!armed.value) {
    armed.value = true
    timer = window.setTimeout(() => { armed.value = false }, 6000)
    return
  }
  clearTimeout(timer)
  armed.value = false
  busy.value = true
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 5000)
  try {
    const response = await fetch('/api/system/shutdown', {
      method: 'POST',
      headers: { 'X-TrailMate-Confirm': 'shutdown' },
      signal: controller.signal,
    })
    const data = await response.json()
    if (response.ok && data.ok) {
      window.dispatchEvent(new Event('tc-shutdown'))
    } else {
      error.value = data.detail || '停机失败，请重试'
    }
  } catch {
    error.value = '未收到停机回执，请检查连接'
  } finally {
    clearTimeout(timeout)
    busy.value = false
  }
}
</script>

<template>
  <button type="button" class="power" :class="{ armed }" :disabled="busy" @click="shutdown">
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
      <path d="M12 2v10M6 5a9 9 0 1 0 12 0" />
    </svg>
    <span aria-live="polite">{{ busy ? '正在请求停机…' : armed ? '再次点击确认停机' : '停机' }}
      <small v-if="error">{{ error }}</small>
    </span>
  </button>
</template>

<style scoped>
.power {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px;
  flex: none;
  text-align: left;
  border-radius: 12px;
  border: 1px solid transparent;
  color: #fda4a4;
  background: transparent;
  cursor: pointer;
  font-size: 14px;
}
.power:hover, .armed { background: #371c24; border-color: #994650; }
small { display: block; margin-top: 4px; max-width: 150px; }
</style>
