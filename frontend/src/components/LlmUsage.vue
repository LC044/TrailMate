<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'

type Counts = {
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
  input_cached_tokens: number | null
  input_uncached_tokens: number | null
  output_cached_tokens: number | null
  cache_write_tokens: number | null
  reasoning_tokens: number | null
}
type Source = { task: string; route: string; model: string; host: string }
type Summary = Counts & {
  calls: number
  errors: number
  cancelled: number
  reported_calls: number
  cache_hit_percent: number | null
  avg_duration_ms: number | null
  avg_first_token_ms: number | null
}
type RequestRow = Counts & Source & {
  id: number
  started_at_ms: number
  status: string
  error_type: string | null
  duration_ms: number
  first_token_ms: number | null
}
type Report = { summary: Summary; groups: (Summary & Source)[]; recent: RequestRow[] }

const days = ref(7)
const report = ref<Report>()
const loading = ref(false)
const failed = ref(false)
const tasks: Record<string, string> = {
  chat: '对话', vision: '看图', background: '后台提炼', scout: '观察哨', test: '连接测试',
}
const routes: Record<string, string> = { cloud: '云端', local: '本地', offline: '离线兜底' }
const statuses: Record<string, string> = { success: '成功', error: '失败', cancelled: '中断' }
const number = (v: number | null, suffix = '') => v == null ? '—' : v.toLocaleString('zh-CN') + suffix
const timestamp = (v: number) => new Date(v).toLocaleString('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})
const controller = new AbortController()

async function refresh() {
  loading.value = true
  failed.value = false
  try {
    const response = await fetch(`/api/llm/usage?days=${days.value}`, { signal: controller.signal })
    if (!response.ok) throw new Error()
    const data = await response.json()
    if (!data.ok) throw new Error()
    report.value = data
  } catch {
    report.value = undefined
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(refresh)
onUnmounted(() => controller.abort())
</script>

<template>
  <section class="usage" aria-label="大模型用量统计">
    <header>
      <h3>大模型用量统计</h3>
      <select v-model.number="days" aria-label="统计时段" :disabled="loading" @change="refresh">
        <option :value="1">近 24 小时</option>
        <option :value="7">近 7 天</option>
        <option :value="30">近 30 天</option>
        <option :value="0">全部时间</option>
      </select>
      <button type="button" :disabled="loading" @click="refresh">{{ loading ? '读取中…' : '刷新' }}</button>
    </header>
    <p v-if="failed" role="status">暂时无法读取统计，请稍后刷新。</p>
    <p v-else-if="report && !report.summary.calls">这段时间还没有模型调用记录。</p>
    <template v-else-if="report">
      <div class="metrics">
        <div>调用次数<strong>{{ number(report.summary.calls) }}</strong></div>
        <div>输入 Token<strong>{{ number(report.summary.input_tokens) }}</strong></div>
        <div>输出 Token<strong>{{ number(report.summary.output_tokens) }}</strong></div>
        <div>输入缓存命中率<strong>{{ number(report.summary.cache_hit_percent, '%') }}</strong></div>
      </div>
      <p>共 {{ number(report.summary.total_tokens) }} Token（{{ report.summary.reported_calls }} 次有用量数据） ·
        失败 {{ report.summary.errors }} 次 · 中断 {{ report.summary.cancelled }} 次</p>
      <details v-for="section in ['groups', 'recent'] as const" :key="section">
        <summary>{{ section === 'groups' ? '按模型和任务查看' : '最近 ' + report.recent.length + ' 次调用' }}</summary>
        <div class="scroll">
          <article v-for="(row, i) in report[section]" :key="i">
            <div class="source">
              <b>{{ row.model }}</b>
              <span>{{ tasks[row.task] }} · {{ routes[row.route] }} · {{ row.host }}</span>
            </div>
            <p v-if="'calls' in row">
              {{ number(row.calls) }} 次 · 失败 {{ row.errors }} 次 · 中断 {{ row.cancelled }} 次 ·
              输入缓存命中率 {{ number(row.cache_hit_percent, '%') }}
            </p>
            <p v-else>
              {{ timestamp(row.started_at_ms) }} ·
              <span :class="{ warning: row.status !== 'success' }">{{ statuses[row.status] }} {{ row.error_type }}</span>
            </p>
            <dl>
              <div><dt>输入</dt><dd>{{ number(row.input_tokens) }}</dd></div>
              <div><dt>输出</dt><dd>{{ number(row.output_tokens) }}</dd></div>
              <div><dt>总 Token</dt><dd>{{ number(row.total_tokens) }}</dd></div>
              <div><dt>输入缓存命中</dt><dd>{{ number(row.input_cached_tokens) }}</dd></div>
              <div><dt>输入未命中</dt><dd>{{ number(row.input_uncached_tokens) }}</dd></div>
              <div><dt>输出缓存命中</dt><dd>{{ number(row.output_cached_tokens) }}</dd></div>
              <div><dt>缓存写入</dt><dd>{{ number(row.cache_write_tokens) }}</dd></div>
              <div><dt>推理</dt><dd>{{ number(row.reasoning_tokens) }}</dd></div>
              <template v-if="'calls' in row">
                <div><dt>平均耗时</dt><dd>{{ number(row.avg_duration_ms, ' ms') }}</dd></div>
                <div><dt>平均首 Token</dt><dd>{{ number(row.avg_first_token_ms, ' ms') }}</dd></div>
              </template>
              <template v-else>
                <div><dt>耗时</dt><dd>{{ number(row.duration_ms, ' ms') }}</dd></div>
                <div><dt>首 Token</dt><dd>{{ number(row.first_token_ms, ' ms') }}</dd></div>
              </template>
            </dl>
          </article>
        </div>
      </details>
      <p>统计所有旅程，含连接测试和重试。— 表示未上报或不适用。命中率只统计有缓存数据的输入 Token。</p>
    </template>
  </section>
</template>

<style scoped>
.usage { min-width: 0; color: #afbed3; font-size: 13px; font-variant-numeric: tabular-nums; }
header { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
h3 { font-size: 15px; color: #f8fafc; margin-right: auto; }
button, select { font: inherit; padding: 8px 10px; border-radius: 8px; color: #dbeafe; background: #0a101c; border: 1px solid #354259; cursor: pointer; }
button, summary { color: #5eead4; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(116px, 1fr)); gap: 12px; }
strong { display: block; margin-top: 4px; font-size: 19px; color: #f8fafc; overflow-wrap: anywhere; }
.metrics div:last-child strong { color: #5eead4; }
p { line-height: 1.5; color: #9fadc2; }
details { min-width: 0; border-top: 1px solid #253146; }
summary { cursor: pointer; padding-top: 12px; font-weight: 600; }
.scroll { overflow: auto; max-height: 360px; margin-top: 10px; container-type: inline-size; }
article { padding: 12px; background: #0a101c; border-radius: 8px; overflow-wrap: anywhere; }
article + article { margin-top: 8px; }
.source { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; margin-bottom: 4px; }
b, dd { color: #f1f5f9; font-size: 14px; }
dl { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin: 12px 0 0; }
dd { margin: 3px 0 0; }
@container (max-width: 540px) {
  dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.warning { color: #fbbf24; }
</style>
