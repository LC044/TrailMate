<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{ trip: string; day: number }>()
type Choice = {
  name: string
  index: number
  eta: string
  margin: number | null
  delay: number | null
  hotels: string[]
  source: string
}
type Preview = {
  token: string
  note: string
  stop: string
  as_of: string
  options: Choice[]
  today: string[]
  later: string[]
}

const plan = ref<Preview>()
const busy = ref(false)
const pending = ref<number>()
const message = ref('')
async function request(action: 'preview' | 'confirm' | 'clear', index?: number) {
  if (busy.value) return
  if (action !== 'preview' && pending.value !== index) {
    pending.value = index
    return
  }
  pending.value = undefined
  busy.value = true
  message.value = ''
  try {
    const response = await fetch('/api/proactive/overnight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: AbortSignal.timeout(12000),
      body: JSON.stringify({ trip: props.trip, day: props.day, action, index, token: plan.value?.token }),
    })
    if (!response.ok) throw new Error()
    const data: Preview = await response.json()
    plan.value = data.options ? data : undefined
    message.value = data.note || (!data.options?.length && !data.stop ? '暂无可核实的前方城镇' : '')
  } catch {
    message.value = '暂时无法同步，请刷新确认当前安排'
    plan.value = undefined
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="overnight" aria-label="今晚落脚">
    <header>
      <strong>{{ plan?.stop ? '今晚 · ' + plan.stop : '今晚落脚' }}</strong>
      <button type="button" :disabled="busy" @click="request('preview')">
        {{ busy ? '查询中…' : plan ? '刷新方案' : '查看沿途住宿' }}
      </button>
    </header>
    <div v-if="plan?.stop" class="detail">
      <div>
        <p>今日前方 · {{ plan.today.join(' → ') }}</p>
        <p v-if="plan.later.length">明日接续 · {{ plan.later.join(' → ') }}</p>
        <p>全程路线保留，未预订酒店</p>
      </div>
      <button type="button" :disabled="busy" @click="request('clear', -1)">
        {{ pending === -1 ? '确认撤销' : '撤销安排' }}
      </button>
    </div>
    <template v-if="plan?.options.length">
      <p>{{ plan.as_of }} 查询 · 地图地点及路书仅供参考，余房待确认</p>
      <article v-for="row in plan.options" :key="row.index">
        <header>
          <strong>{{ row.name }}</strong>
          <button type="button" :disabled="busy" @click="request('confirm', row.index)">
            {{ pending === row.index ? '确认在此落脚' : '选作今日终点' }}
          </button>
        </header>
        <p>
          {{ row.eta ? '高德预计 ' + row.eta + ' 到达' : '车程待核实' }}
          <span v-if="row.margin !== null" :class="{late: row.margin < 30}">
            · 天黑{{ row.margin > 0 ? '前' : '后' }}约 {{ Math.abs(row.margin) }} 分钟
          </span>
          <span v-if="row.delay !== null && row.delay >= 10"> · 比首次估计晚 {{ row.delay }} 分钟</span>
        </p>
        <p>{{ row.hotels.length ? row.source + ' · ' + row.hotels.join('、') : '暂无住宿地点资料' }}</p>
      </article>
    </template>
    <p v-if="message" role="status">{{ message }}</p>
    <button v-if="pending !== undefined" type="button" @click="pending = undefined">取消</button>
  </section>
</template>

<style scoped>
.overnight { background: #090a0f; border: 1px solid #2e3948; border-radius: 12px; padding: 12px; color: #e3edf5; }
header, .detail { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
article { border-top: 1px solid #263240; margin-top: 10px; padding-top: 10px; }
p, .detail { color: #afc2d6; font-size: 14px; line-height: 1.5; margin: 6px 0 0; }
.late { color: #f0b97b; }
button { border: 1px solid #33555c; color: #abe8dc; background: #122126; font-size: 14px; border-radius: 9px; padding: 8px 12px; cursor: pointer; }
button:disabled { opacity: .6; }
</style>
