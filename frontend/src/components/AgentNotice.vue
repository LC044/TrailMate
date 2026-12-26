<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'

const props = defineProps<{ tripId: string; connected: boolean }>()
const names: Record<string, string> = {
  quick_lookup: '途中查询', route_plan: '行程分析', guide_analysis: '攻略分析',
  artifact_job: '旅行报告', daily_review: '今日复盘',
}
const states: Record<string, string> = {
  scheduled: '已安排', queued: '已接单', running: '处理中', paused: '已暂停',
  waiting_network: '等待网络', waiting_input: '待补充', waiting_approval: '待核对',
  failed: '未完成', cancelled: '已取消', partial: '待核实', succeeded: '已完成',
  stale: '已失效', applying: '应用中', reconciling: '核对中',
}
const card = ref<{ title: string; label: string; detail: string; pending: boolean }>()
let request = 0
let timer: number | undefined
async function refresh() {
  const token = ++request
  const trip = props.tripId
  if (!trip || !props.connected) return
  try {
    const res = await fetch('/api/agent/hud', {
      headers: { 'X-Trip-Id': encodeURIComponent(trip) }, cache: 'no-store',
      signal: AbortSignal.timeout(2500),
    })
    const item = res.ok ? await res.json() : null
    if (request !== token || trip !== props.tripId) return
    clearTimeout(timer)
    if (!item || !names[item.kind] || !states[item.status]) { card.value = undefined; return }
    card.value = { title: names[item.kind], label: states[item.status], detail: item.detail,
      pending: ['running', 'queued'].includes(item.status) }
    if (card.value.pending) timer = window.setTimeout(refresh, 4000)
    else timer = window.setTimeout(() => { card.value = undefined }, 12000)
  } catch {
    if (token === request) card.value = undefined
  }
}
function update(event: Event) {
  const data = (event as CustomEvent).detail
  if (data?.trip_id === props.tripId && data.source === 'user') void refresh()
}
window.addEventListener('trailmate-agent', update)
watch(() => [props.tripId, props.connected], () => {
  clearTimeout(timer)
  card.value = undefined
  void refresh()
}, { immediate: true })
onUnmounted(() => {
  request++
  clearTimeout(timer)
  window.removeEventListener('trailmate-agent', update)
})
</script>

<template>
  <aside v-if="card" class="task-notice" role="status">
    <span :class="{ pending: card.pending }">{{ card.title }} · {{ card.label }}</span>
    <strong v-if="card.detail">{{ card.detail }}</strong>
  </aside>
</template>

<style scoped>
.task-notice {
  position: absolute; top: 8px; left: 10px; z-index: 4; pointer-events: none;
  max-width: min(88%, 25rem); padding: 9px 14px; border-radius: 14px;
  background: #090a0fee; border: 1px solid #35454e; color: #eff8fc;
  font-size: 15px; line-height: 1.45; text-align: left;
}
.task-notice span { color: #85e7d7; font-weight: 650; }
.task-notice .pending { color: #ffda92; }
.task-notice strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; font-size: 17px; }
</style>
