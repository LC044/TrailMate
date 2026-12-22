<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import App from '../App.vue'

const state = ref<'checking' | 'running' | 'starting' | 'stopping' | 'stopped'>('checking')
const error = ref('')
let timer: number | undefined
let current: AbortController | undefined

async function sync(start = false) {
  clearTimeout(timer)
  current?.abort()
  const request = new AbortController()
  current = request
  const timeout = window.setTimeout(() => request.abort(), 5000)
  if (start) {
    state.value = 'starting'
    error.value = ''
  }
  try {
    const response = await fetch(start ? '/api/system/startup' : '/api/system/status', {
      method: start ? 'POST' : 'GET',
      headers: start ? { 'X-TrailMate-Confirm': 'startup' } : {},
      signal: request.signal,
      cache: 'no-store',
    })
    if (response.status === 401) {
      // App hosts the login screen and reloads after successful authentication.
      state.value = 'running'
      window.dispatchEvent(new Event('tc-auth-required'))
      return
    }
    const data = await response.json()
    if (request !== current) return
    if (!response.ok) {
      if (start) state.value = 'stopped'
      error.value = data.detail || '无法获取座舱状态'
    } else {
      state.value = data.state
      error.value = data.detail || ''
    }
  } catch {
    if (request === current) error.value = '暂时无法连接主控，正在重试…'
  } finally {
    clearTimeout(timeout)
    if (request === current && state.value !== 'running') {
      timer = window.setTimeout(() => sync(), state.value === 'stopped' ? 3000 : 1000)
    }
  }
}

function onShutdown() {
  if (state.value !== 'running') return
  state.value = 'stopping'
  void sync()
}

onMounted(() => {
  window.addEventListener('tc-shutdown', onShutdown)
  void sync()
})
onUnmounted(() => {
  window.removeEventListener('tc-shutdown', onShutdown)
  clearTimeout(timer)
  current?.abort()
  current = undefined
})
</script>

<template>
  <App v-if="state === 'running'" />
  <main v-else class="standby" role="status">
    <img src="/brand/trailmate.svg" alt="TrailMate" width="84" height="60" />
    <h1>{{ state === 'stopped' ? '座舱已停机' : state === 'starting' ? '正在启动座舱…' : state === 'stopping' ? '正在停机…' : '正在连接主控…' }}</h1>
    <p v-if="error">{{ error }}</p>
    <p v-else-if="state === 'stopped'">语音、定位和摄像头已停止。启动后将继续当前旅程。</p>
    <button v-if="state === 'stopped'" type="button" @click="sync(true)">启动座舱</button>
  </main>
</template>

<style scoped>
.standby {
  min-height: 100dvh;
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 16px;
  padding: 20px;
  text-align: center;
  background: #090a0f;
  color: #e2e8f0;
}
p { color: #94a3b8; }
button { padding: 14px 36px; border-radius: 28px; border: 1px solid #277b68; background: #103731; color: #a7f3d0; cursor: pointer; font-size: 18px; }
</style>
