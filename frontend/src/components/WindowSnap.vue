<script setup lang="ts">
import { computed, watch, onMounted, onUnmounted, reactive, ref } from 'vue'
import HudIcon, { stripEmoji } from './HudIcon.vue'
import OvernightPlan from './OvernightPlan.vue'
import AgentTasks from './AgentTasks.vue'
import type {
  CompanionMemoryItem,
  CustomTriggerItem,
  DailyChronicleItem,
  MemoryCapsuleItem,
  SnapshotViewItem,
  TimelineEventItem,
} from '../composables/useTrailMateWs'

const props = defineProps<{
  imu: import('vue').UnwrapRef<ReturnType<typeof import('../composables/usePhoneImu').usePhoneImu>>
  tripId: string
  snapshot: {
    data_url: string
    filename: string
    altitude_m: number
    milestone_name: string
    size_kb: number
    camera_slot?: string
    used_onset_latch?: boolean
    all_views?: SnapshotViewItem[]
  } | null
  tripDay: number
  capsules: MemoryCapsuleItem[]
  chronicles: DailyChronicleItem[]
  companionMemories: CompanionMemoryItem[]
  timelineEvents: TimelineEventItem[]
  customTriggers: CustomTriggerItem[]
  canSimulate: boolean
  scenarios: Record<string, string>
  currentScenario: string
  forcedTier: string | null
}>()

const emit = defineEmits<{
  (e: 'snapAsk', slots?: string[]): void
  (e: 'refreshMemory'): void
}>()

const confirmClear = ref(false)
const panelOpen = ref(false)
watch(panelOpen, () => { confirmClear.value=false })
const driveSummary = ref('')
watch(() => [panelOpen.value, props.tripId, props.tripDay, props.timelineEvents[0]?.id], async (_, __, cleanup) => {
  driveSummary.value = ''
  if (!panelOpen.value) return
  const ctrl = new AbortController()
  cleanup(() => ctrl.abort())
  try {
    const r = await fetch('/api/driving/day', { signal: ctrl.signal, cache: 'no-store' })
    if (!r.ok) return
    const result = await r.json()
    if (!ctrl.signal.aborted && result.trip === props.tripId && result.day === props.tripDay) {
      driveSummary.value = result.summary
    }
  } catch { /* The timeline stays available offline. */ }
})
const panelMode = ref<'journal' | 'sim'>('journal')
const journalTab = ref<'timeline' | 'capsules' | 'triggers' | 'chronicles' | 'tasks'>('timeline')
const taskBadge = ref('')
let taskTimer = 0, taskGeneration = 0
async function refreshBadge() {
  const generation = ++taskGeneration
  const trip = props.tripId
  if (!trip || document.hidden) return
  try {
    const res = await fetch('/api/agent/diagnostics', {
      headers:{'X-Trip-ID':encodeURIComponent(trip)},cache:'no-store',signal:AbortSignal.timeout(4000),
    })
    if (!res.ok) return
    const {pending:p,mode} = await res.json()
    if (generation !== taskGeneration || trip !== props.tripId) return
    taskBadge.value = mode !== 'active' || !p ? '' : p.waiting_approval ? '待确认' :
      p.waiting_input ? '待补充' : p.running || p.queued ? '委托中' : p.waiting_network ? '等网络' : ''
  } catch { /* 保持最近状态，连接恢复后重新读取 */ }
}
function requestBadge() { void refreshBadge() }
watch(() => props.tripId, () => {
  taskBadge.value = ''
  requestBadge()
})
onMounted(() => {
  requestBadge()
  window.addEventListener('trailmate-agent', requestBadge)
  document.addEventListener('visibilitychange', requestBadge)
  taskTimer = window.setInterval(requestBadge,60000)
})
onUnmounted(() => {
  ++taskGeneration
  window.removeEventListener('trailmate-agent',requestBadge)
  document.removeEventListener('visibilitychange',requestBadge)
  window.clearInterval(taskTimer)
})
const selectedSpeed = ref(10)
const exportNote = ref('')
const simStatusNote = ref('')
const cognitionLines = ref<string[]>([])
const readingCognition = ref(false)
const sharing = ref<boolean>()
const pendingConsent = ref(false)
async function toggleSharing() {
  if (!pendingConsent.value) {
    pendingConsent.value = true
    return
  }
  pendingConsent.value = false
  readingCognition.value = true
  try {
    const res = await fetch('/api/proactive/interests', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !sharing.value }), signal: AbortSignal.timeout(5000),
    })
    if (!res.ok || !(await res.json()).ok) throw new Error()
    await inspectCognition(false)
  } catch {
    cognitionLines.value = ['偏好设置未同步，请刷新状态']
  } finally {
    readingCognition.value = false
  }
}
const attentionStatus: Record<string, string> = {
  watching: '关注中', dismissed: '已拒绝', muted: '已静音', resolved: '已结束', expired: '已过期',
}
async function inspectCognition(replay: boolean) {
  pendingConsent.value = false
  sharing.value = undefined
  readingCognition.value = true
  try {
    const response = await fetch('/api/proactive/cognition' + (replay ? '/replay' : ''), {
      cache: 'no-store', signal: AbortSignal.timeout(5000),
    })
    if (!response.ok) throw new Error()
    const data = await response.json()
    if (replay) {
      cognitionLines.value = data.steps.length
        ? ['离线示例 · 模拟次日午间的四个时刻，仅预览',
           ...data.steps.map((s: {stage: string; line: string}) => s.stage + ' · ' + s.line)]
        : ['请切换到模拟驾驶后再回放']
    } else {
      sharing.value = data.enabled ? data.shared : undefined
      cognitionLines.value = data.enabled ? [
        `当前会话已为对话让出推理 ${data.preemptions} 次`,
        ...Object.entries(data.weights ?? {}).map(([label, weight]) => `${label} · 兴趣权重 ${weight}`),
        `当前旅程 · ${data.ranking ? '模型排序中' : '本地观察中'} · 近一小时请求 ${data.calls} 次`,
        ...data.items.map((i: {day: number; label: string; status: string}) =>
          `第 ${i.day} 天 · ${i.label} · ${attentionStatus[i.status] || i.status}`),
        ...data.offers.map((o: {label: string; seconds: number}) => `候选 · ${o.label} · 剩余 ${o.seconds} 秒`),
        ...data.history.slice(0, 4),
      ] : ['慢脑主动关怀已关闭']
      const state = data.initiative
      if (state) {
        cognitionLines.value.unshift(
          `主动聊天 · ${state.reason}${state.hold_seconds ? ' · 还剩 ' + state.hold_seconds + ' 秒' : ''}`,
          `行驶状态 · ${state.driving || '未知'} · ${state.live_views?.length ? '近期画面 ' + state.live_views.join(' / ') : '暂无实时画面'}`,
          `慢脑已备选 ${state.prepared ?? 0} 条 · 近一小时话题 ${state.hour?.heard ?? 0} 次 · 45 秒内接话 ${state.hour?.reply ?? 0} 次 · 打断 ${state.hour?.interrupt ?? 0} 次`,
          ...(state.timeline ?? []).map((event: {ago: number; label: string}) => `距今 ${event.ago} 秒 · ${event.label}`),
          `沉默 ${state.silence} 分钟 · 破冰间隔 ${state.cooldown} 分钟 · 未接话 ${state.missed} 次`,
          `近十分钟主动播报约 ${state.airtime ?? 0} 秒 · ${state.pace > 1 ? "减少打扰" : state.pace < 1 ? "交流活跃" : "正常节奏"}`,
          ...state.ranking.map((row: {label: string; score: number}) => `上轮候选 · ${row.label} · ${row.score} 分`),
          ...state.recent.slice(0, 3),
          ...Object.entries(state.interests).map(([key, value]) => `本次旅程 · ${key} · 兴趣 ${value}`),
        )
      }
    }
  } catch {
    cognitionLines.value = ['暂时无法读取慢脑状态']
  } finally {
    readingCognition.value = false
  }
}
async function previewDriving() {
  readingCognition.value = true
  try {
    const response = await fetch('/api/proactive/motion-preview', { cache: 'no-store', signal: AbortSignal.timeout(5000) })
    if (!response.ok) throw new Error()
    const { steps } = await response.json()
    cognitionLines.value = [
      '模拟 80 秒 · 仅检查能否开口，不影响实际行程',
      ...steps.map((s: { stage: string; line: string }) => s.stage + ' · ' + s.line),
    ]
  } catch {
    cognitionLines.value = ['暂时无法预览行驶状态']
  } finally {
    readingCognition.value = false
  }
}
const scoutLoading = ref<string>('')

// 行内零弹窗胶囊编辑与二次点击删除状态
const editingCapId = ref<number | null>(null)
const pendingDeleteCapId = ref<number | null>(null)
const pendingDeleteEvId = ref<number | null>(null)
const editDraft = reactive({
  nearest_milestone: '',
  user_raw_text: '',
  tags: '',
})

const quickTriggerText = ref('')
const quickTriggerMinutes = ref(20)

const latestCapsule = computed(() => props.capsules[0] || null)
const latestTimeline = computed(() => props.timelineEvents[0] || null)

const latestEventIcon = computed(() => {
  const t = latestTimeline.value?.event_type
  if (t === 'journal_snap') return 'camera' as const
  if (t === 'maneuver_highlight' || t?.startsWith('drive_')) return 'zap' as const
  if (t === 'route_change') return 'waypoint' as const
  return 'message' as const
})

const triggerTitle = computed(() => {
  const base = '旅途手账：今日时间轴 / 手账胶囊 / 条件提醒 / 编年史 / 拍窗外与仿真联调'
  return `Day${props.tripDay} · ${base}`
})

function togglePanel() {
  panelOpen.value = !panelOpen.value
  if (panelOpen.value) {
    if (taskBadge.value) {
      panelMode.value = 'journal'
      journalTab.value = 'tasks'
    }
    cognitionLines.value = []
    pendingConsent.value = false
    sharing.value = undefined
    emit('refreshMemory')
  }
}

function closePanel() {
  panelOpen.value = false
}

function toggleSim() {
  cognitionLines.value = []
  pendingConsent.value = false
  sharing.value = undefined
  panelMode.value = panelMode.value === 'sim' ? 'journal' : 'sim'
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && panelOpen.value) panelOpen.value = false
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))

function downloadJournalZip() {
  exportNote.value = '正在打包图文手账+时间轴+GPX...'
  const link = document.createElement('a')
  link.href = '/api/journal/download_zip'
  link.setAttribute('download', `roadtrip_journal_day${props.tripDay}.zip`)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  setTimeout(() => {
    exportNote.value = '📦 已开始下载 .zip 轨迹手账包'
    setTimeout(() => (exportNote.value = ''), 3500)
  }, 400)
}

function beginEditCapsule(cap: MemoryCapsuleItem) {
  editingCapId.value = cap.id
  pendingDeleteCapId.value = null
  editDraft.nearest_milestone = cap.nearest_milestone || ''
  editDraft.user_raw_text = cap.user_raw_text || cap.ai_reflection || ''
  editDraft.tags = cap.tags || ''
}

async function saveEditCapsule(capId: number) {
  try {
    const res = await fetch(`/api/capsules/${capId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nearest_milestone: editDraft.nearest_milestone,
        user_raw_text: editDraft.user_raw_text,
        tags: editDraft.tags,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      editingCapId.value = null
      emit('refreshMemory')
    }
  } catch {}
}

async function confirmDeleteCapsule(capId: number) {
  try {
    await fetch(`/api/capsules/${capId}`, { method: 'DELETE' })
    pendingDeleteCapId.value = null
    emit('refreshMemory')
  } catch {}
}

async function confirmDeleteTimelineEvent(evId: number) {
  try {
    await fetch(`/api/timeline/${evId}`, { method: 'DELETE' })
    pendingDeleteEvId.value = null
    emit('refreshMemory')
  } catch {}
}

async function addQuickReminder() {
  const msg = quickTriggerText.value.trim() || '休息活动喝口水'
  try {
    const res = await fetch('/api/triggers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        trigger_kind: 'delay_minutes',
        delay_minutes: Number(quickTriggerMinutes.value || 15),
        remind_message: msg,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      quickTriggerText.value = ''
      emit('refreshMemory')
    }
  } catch {}
}

async function removeTrigger(tid: number) {
  try {
    await fetch(`/api/triggers/${tid}`, { method: 'DELETE' })
    emit('refreshMemory')
  } catch {}
}

async function simulateParking(seconds: number) {
  try {
    const r = await fetch(`/api/sim/parking?seconds=${seconds}`, { method: 'POST' })
    const data = await r.json()
    simStatusNote.value = data.ok ? (seconds ? '仿真已停车，可继续增加停留时间' : '已恢复仿真行驶') : data.note
  } catch {
    simStatusNote.value = '停车仿真暂不可用'
  }
}

async function switchScenario(key: string, tier: string | null = props.forcedTier, syncDay = false) {
  await fetch('/api/sim/control', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      scenario: key,
      speed_multiplier: selectedSpeed.value,
      forced_network_tier: tier,
      sync_default_day: syncDay,
    }),
  }).catch(() => {})
}

async function advanceNextDay() {
  simStatusNote.value = `正在归纳 Day ${props.tripDay} 编年史...`
  try {
    const res = await fetch('/api/trip/advance_day', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    })
    const data = await res.json()
    if (data.ok) {
      simStatusNote.value = `已进入 Day ${data.new_day}`
      emit('refreshMemory')
    }
  } catch {
    simStatusNote.value = ''
  }
  setTimeout(() => (simStatusNote.value = ''), 3500)
}

async function exportMarkdownJournal() {
  exportNote.value = '正在导出...'
  try {
    const res = await fetch('/api/journal/export', { method: 'POST' })
    const data = await res.json()
    exportNote.value = data.ok ? '已导出 .md 至 data/trips/journals/' : '导出完成'
  } catch {
    exportNote.value = ''
  }
  setTimeout(() => (exportNote.value = ''), 4000)
}

async function triggerProactive(kind: string) {
  await fetch('/api/proactive/demo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind }),
  }).catch(() => {})
}

async function triggerVisionScoutDemo(kind: 'slow_car' | 'overtake' | 'hard_brake' | 'scenic_discover') {
  scoutLoading.value = kind
  simStatusNote.value = '👁️ 正在调视觉观察哨看图研判...'
  try {
    const res = await fetch('/api/scout/demo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind }),
    })
    const data = await res.json()
    const latMs = data.scout?._scout_latency_ms
    const mdl = data.scout?._scout_model || 'scout'
    simStatusNote.value = latMs ? `✅ ${mdl} 看图完成 (${latMs}ms)` : `✅ 已触发 ${data.event || kind}`
    emit('refreshMemory')
  } catch {
    simStatusNote.value = '观察哨请求完成'
  } finally {
    scoutLoading.value = ''
    setTimeout(() => (simStatusNote.value = ''), 4200)
  }
}

function formatHHMM(ts: string): string {
  if (!ts) return '--:--'
  return ts.length >= 16 ? ts.slice(11, 16) : ts
}
</script>

<template>
  <!-- 顶栏小按钮：点击呼出悬浮《旅途手账》面板，不再常驻占用右屏底部卡片空间 -->
  <button
    class="hud-action journal-trigger"
    :aria-label="`手账 ${capsules.length} 条，待触发提醒 ${customTriggers.length} 条 ${taskBadge}`"
    :aria-expanded="panelOpen"
    :class="{ active: panelOpen }"
    :title="triggerTitle"
    type="button"
    @click="togglePanel"
  >
    <HudIcon name="book" :size="20" />
    <span v-if="taskBadge" class="task-badge">{{ taskBadge }}</span>
    <em v-else-if="capsules.length > 0" class="hud-counter">{{ capsules.length > 99 ? '99+' : capsules.length }}</em>
    <i v-if="customTriggers.length > 0" class="jt-dot" :title="`${customTriggers.length} 条待触发提醒`"></i>
  </button>

  <Teleport to="body">
    <div v-if="panelOpen" class="jp-scrim" @click="closePanel"></div>

    <aside
      v-if="panelOpen"
      class="journal-panel"
      role="dialog"
      aria-label="旅途手账"
    >
      <header class="jp-head">
        <div class="jp-head-left">
          <div class="jp-snap" title="点击抓拍车窗画面" @click="emit('snapAsk', ['front'])">
            <img v-if="snapshot" :src="snapshot.data_url" alt="车窗画面" class="jp-snap-img" />
            <HudIcon v-else name="camera" :size="16" />
          </div>
          <div class="jp-titles">
            <div class="jp-title-row">
              <strong class="jp-title">旅途手账</strong>
              <span class="jp-counts tabular-nums">
                Day{{ tripDay }} · {{ capsules.length }} 手账 · {{ timelineEvents.length }} 动态
              </span>
            </div>
            <div class="jp-latest">
              <template v-if="latestTimeline">
                <span class="hl-time tabular-nums">{{ formatHHMM(latestTimeline.event_time) }}</span>
                <HudIcon :name="latestEventIcon" :size="13" class="hl-icon" />
                <span class="hl-text">{{ stripEmoji(latestTimeline.title) }}</span>
              </template>
              <template v-else-if="latestCapsule">
                <HudIcon name="book" :size="13" class="hl-icon" />
                <span class="hl-text">{{ latestCapsule.nearest_milestone }} · 已记手账</span>
              </template>
              <template v-else>
                <HudIcon name="book" :size="13" class="hl-icon" />
                <span class="hl-text">旅途手账就绪</span>
              </template>
            </div>
          </div>
        </div>
        <button class="jp-close" title="关闭 (Esc)" type="button" @click="closePanel">
          <HudIcon name="close" :size="16" />
        </button>
      </header>

      <div class="jp-actions">
        <button class="jp-btn primary" type="button" @click="emit('snapAsk', ['front'])">
          <HudIcon name="camera" :size="15" />
          <span>拍窗外</span>
        </button>
        <button
          class="jp-btn"
          :class="{ active: panelMode === 'sim' }"
          title="桌面仿真路线、弱网与超车/跟车视觉观察哨联调台"
          type="button"
          @click="toggleSim"
        >
          <HudIcon name="sliders" :size="14" />
          <span>仿真 · IMU</span>
        </button>
        <button class="jp-btn amber" type="button" @click="downloadJournalZip">
          <HudIcon name="download" :size="14" />
          <span>下载轨迹包 (.zip)</span>
        </button>
        <span v-if="exportNote" class="status-inline">{{ stripEmoji(exportNote) }}</span>
      </div>

      <!-- 手账视图：今日时间轴 / 手账胶囊 / 条件提醒 / 编年史 -->
      <template v-if="panelMode === 'journal'">
        <nav class="jp-tabs">
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'timeline' }"
            type="button"
            @click="journalTab = 'timeline'"
          >
            今日时间轴 ({{ timelineEvents.length }})
          </button>
          <button class="sub-tab" type="button" :class="{ active: journalTab === 'tasks' }"
                  @click="journalTab = 'tasks'">旅伴委托</button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'capsules' }"
            type="button"
            @click="journalTab = 'capsules'"
          >
            手账胶囊 ({{ capsules.length }})
          </button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'triggers' }"
            type="button"
            @click="journalTab = 'triggers'"
          >
            条件提醒 ({{ customTriggers.length }})
          </button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'chronicles' }"
            type="button"
            @click="journalTab = 'chronicles'"
          >
            编年史 ({{ chronicles.length }})
          </button>
        </nav>

        <div class="jp-body">
          <!-- 1. 今日事件时间轴视图 -->
          <AgentTasks v-if="journalTab === 'tasks'" :key="tripId" :trip-id="tripId" />
          <template v-else-if="journalTab === 'timeline'">
            <div v-if="driveSummary" class="drive-summary"><strong>今日行驶</strong> {{ driveSummary }}</div>
            <OvernightPlan :key="tripDay" :trip="tripId" :day="tripDay" />
            <div v-if="timelineEvents.length === 0" class="empty-tip">
              今日暂无事件锚点（有意义的对话、随手记、动态改道或超车高光将自动记入时间轴，可随时让 AI 回溯）
            </div>
            <div v-for="ev in timelineEvents" :key="ev.id" class="tl-item">
              <img v-if="ev.thumb_data_url" :src="ev.thumb_data_url" alt="事件底片" class="tl-thumb" />
              <div class="tl-body">
                <div class="tl-top">
                  <span class="tl-time tabular-nums">{{ formatHHMM(ev.event_time) }}</span>
                  <strong class="tl-title">{{ stripEmoji(ev.title) }}</strong>
                  <span class="cap-badge">@{{ ev.location_name }} · {{ ev.altitude_m }}m</span>
                  <div class="item-ops">
                    <button
                      v-if="pendingDeleteEvId !== ev.id"
                      class="mini-op"
                      title="移除该时间轴锚点"
                      type="button"
                      @click="pendingDeleteEvId = ev.id"
                    >
                      <HudIcon name="trash" :size="12" />
                    </button>
                    <template v-else>
                      <button class="mini-op danger" type="button" @click="confirmDeleteTimelineEvent(ev.id)">确认删</button>
                      <button class="mini-op" type="button" @click="pendingDeleteEvId = null">取消</button>
                    </template>
                  </div>
                </div>
                <div class="tl-sum">{{ ev.summary }}</div>
              </div>
            </div>
          </template>

          <!-- 2. 手账胶囊在线编辑与删除视图 -->
          <template v-else-if="journalTab === 'capsules'">
            <div v-if="capsules.length === 0" class="empty-tip">暂无手账胶囊，说“拍一下窗外，记一句…”即可创建</div>
            <div v-for="cap in capsules" :key="cap.id" class="cap-card">
              <template v-if="editingCapId === cap.id">
                <div class="cap-edit-grid">
                  <input v-model.trim="editDraft.nearest_milestone" class="dark-mini-input" placeholder="地标名" />
                  <input v-model.trim="editDraft.tags" class="dark-mini-input" placeholder="标签(逗号分隔)" />
                  <input
                    v-model="editDraft.user_raw_text"
                    class="dark-mini-input full"
                    placeholder="修改随手记内容…"
                  />
                </div>
                <div class="item-ops">
                  <button class="mini-op save" type="button" @click="saveEditCapsule(cap.id)">保存</button>
                  <button class="mini-op" type="button" @click="editingCapId = null">取消</button>
                </div>
              </template>

              <template v-else>
                <div class="cap-item cap-card-row">
                  <span class="cap-badge">Day{{ cap.trip_day }} · {{ cap.altitude_m }}m</span>
                  <strong class="cap-mile">{{ cap.nearest_milestone }}：</strong>
                  <span v-if="cap.tags" class="tag-pill">{{ cap.tags }}</span>
                  <div class="item-ops">
                    <button class="mini-op" type="button" @click="beginEditCapsule(cap)">编辑</button>
                    <button
                      v-if="pendingDeleteCapId !== cap.id"
                      class="mini-op"
                      type="button"
                      @click="pendingDeleteCapId = cap.id"
                    >
                      删除
                    </button>
                    <template v-else>
                      <button class="mini-op danger" type="button" @click="confirmDeleteCapsule(cap.id)">确认删</button>
                      <button class="mini-op" type="button" @click="pendingDeleteCapId = null">取消</button>
                    </template>
                  </div>
                  <p class="cap-txt cap-full">「{{ cap.user_raw_text || cap.ai_reflection }}」</p>
                </div>
              </template>
            </div>
          </template>

          <!-- 3. 口头/手动条件触发器视图 -->
          <template v-else-if="journalTab === 'triggers'">
            <div class="trigger-add-row">
              <input
                v-model.number="quickTriggerMinutes"
                type="number"
                min="1"
                max="360"
                class="dark-mini-input num"
              />
              <span class="sim-label">分钟后提醒：</span>
              <input
                v-model="quickTriggerText"
                class="dark-mini-input flex1"
                placeholder="如：服务区休息喝水（亦可直接语音跟AI说：距汉中15公里叫我）"
              />
              <button class="sim-chip accent" type="button" @click="addQuickReminder">添加</button>
            </div>
            <div v-if="customTriggers.length === 0" class="empty-tip">
              当前无待触发提醒；可直接对 AI 说“20分钟后叫我”“16:30提醒我找酒店”或“海拔超过4000米提醒我”
            </div>
            <div v-for="tr in customTriggers" :key="tr.id" class="cap-item">
              <span class="cap-badge">{{ tr.label }}</span>
              <span class="cap-txt">{{ tr.remind_message }}</span>
              <div class="item-ops">
                <button class="mini-op danger" type="button" @click="removeTrigger(tr.id)">移除</button>
              </div>
            </div>
          </template>

          <!-- 4. 跨天共同编年史与专属梗视图 -->
          <template v-else>
            <div class="jp-body-tools">
              <button class="sim-chip" type="button" @click="exportMarkdownJournal">落盘 .md 手账至本地目录</button>
            </div>
            <div v-if="chronicles.length === 0" class="empty-tip">首日行程进行中，跨天后将自动生成《Day N 共同经历编年史》</div>
            <div v-for="ch in chronicles" :key="ch.trip_day" class="chron-item">{{ ch.summary_text }}</div>
            <div v-if="companionMemories.length > 0" class="joke-row">
              <span v-for="m in companionMemories" :key="m.mem_key" class="joke-pill">
                Day{{ m.origin_day }} · {{ m.content }}
              </span>
            </div>
          </template>
        </div>
      </template>

      <!-- 仿真联调视图 (含任务5视觉观察哨跟车/超车/急刹/看景仿真) -->
      <div v-else class="jp-body">
        <section class="imu-box">
          <strong>手机体感 · {{ imu.note }} {{ imu.hz ? imu.hz+' Hz' : '' }} {{ imu.link }}</strong>
          <p>{{ imu.meters || '停车时固定手机，屏幕朝车尾，保持静止 5 秒。横竖屏均可。' }}</p>
          <div class="sim-group">
            <button class="sim-chip active" v-if="!imu.preview" :disabled="imu.moving()" @click="imu.begin()">{{ imu.active ? '重新校准' : '启用并校准' }}</button>
            <button class="sim-chip" v-if="imu.active" @click="imu.stop()">关闭体感</button>
            <button class="sim-chip" v-if="imu.preview" @click="imu.endPreview()">停止预演</button>
            <template v-if="!imu.active && !imu.preview">
              <button class="sim-chip" :disabled="imu.moving()" @click="imu.play(true); closePanel()">动作预演</button>
              <button class="sim-chip" :disabled="imu.moving() || !imu.count" @click="imu.play(false); closePanel()">回放记录</button>
            </template>
          </div>
          <label v-if="imu.ready"><input type="checkbox" v-model="imu.record"> 本机记录最近 60 秒，含定位和速度</label>
          <div v-if="imu.count" class="sim-group">
            <span>本机 {{ imu.count }} 帧</span>
            <button class="sim-chip" @click="imu.download()">导出 JSON</button>
            <button v-if="!imu.record" class="sim-chip" @click="confirmClear ? (imu.clear(), confirmClear=false) : confirmClear=true">{{ confirmClear ? '再次点击清空' : '清空' }}</button>
          </div>
          <span v-if="imu.storage">{{ imu.storage }}</span>
        </section>
        <p v-if="!canSimulate" class="status-inline">真实模式已禁用路线仿真，可在发车自检中切换。</p>
        <div class="sim-group">
          <span class="sim-label">主动聊天与关怀</span>
          <button class="sim-chip" type="button" :disabled="readingCognition" @click="inspectCognition(false)">刷新状态</button>
          <button class="sim-chip" type="button" :disabled="readingCognition" @click="previewDriving">路况预演</button>
          <button v-if="canSimulate" class="sim-chip" type="button" :disabled="readingCognition" @click="inspectCognition(true)">离线回放</button>
        </div>
        <div v-if="cognitionLines.length" class="cognition-preview" aria-live="polite">
          <div v-for="(line, index) in cognitionLines" :key="index">{{ line }}</div>
          <template v-if="sharing !== undefined">
            <p>跨旅程兴趣学习 · {{ sharing ? '已开启' : '已关闭' }}。仅在本机共享摄影、饮食、落脚三项权重，关闭即清除。</p>
            <button class="sim-chip" type="button" :disabled="readingCognition" @click="toggleSharing">
              {{ pendingConsent ? '确认' : '' }}{{ sharing ? '关闭并清除' : '开启兴趣学习' }}
            </button>
            <button v-if="pendingConsent" class="sim-chip" type="button" @click="pendingConsent = false">取消</button>
          </template>
        </div>
        <div v-if="canSimulate" class="sim-group">
          <span class="sim-label">停留仿真</span>
          <button v-for="s in [30,180,1200,3600,28800,0]" :key="s" class="sim-chip" type="button"
            @click="simulateParking(s)">{{ s === 0 ? '继续行驶' : s === 30 ? '+30 秒' : '+' + s / 60 + ' 分' }}</button>
        </div>
        <div class="sim-group">
          <span class="sim-label">视觉观察哨:</span>
          <button
            class="sim-chip scout"
            :disabled="Boolean(scoutLoading)"
            type="button"
            @click="triggerVisionScoutDemo('slow_car')"
          >
            跟慢车吐槽
          </button>
          <button
            class="sim-chip scout"
            :disabled="Boolean(scoutLoading)"
            type="button"
            @click="triggerVisionScoutDemo('overtake')"
          >
            超车双帧夸赞
          </button>
          <button
            class="sim-chip scout"
            :disabled="Boolean(scoutLoading)"
            type="button"
            @click="triggerVisionScoutDemo('hard_brake')"
          >
            急刹看图关怀
          </button>
          <button
            class="sim-chip scout"
            :disabled="Boolean(scoutLoading)"
            type="button"
            @click="triggerVisionScoutDemo('scenic_discover')"
          >
            视觉巡检找话题
          </button>
        </div>
        <div v-if="canSimulate" class="sim-group">
          <span class="sim-label">路线仿真:</span>
          <button
            v-for="(title, key) in scenarios"
            :key="key"
            class="sim-chip"
            :class="{ active: currentScenario === key }"
            :title="title"
            type="button"
            @click="switchScenario(String(key))"
          >
            {{ key === 'highway' ? '白天高速巡航与减速' : title.replace(/^Day\d+\s+/, '').split(' (')[0] }}
          </button>
        </div>
        <div class="sim-group">
          <template v-if="canSimulate">
          <span class="sim-label">网况/跨天:</span>
          <button class="sim-chip" :class="{ active: forcedTier === null }" type="button" @click="switchScenario(currentScenario, null)">自动</button>
          <button class="sim-chip" :class="{ active: forcedTier === 'L1' }" type="button" @click="switchScenario(currentScenario, 'L1')">L1</button>
          <button class="sim-chip" :class="{ active: forcedTier === 'L2' }" type="button" @click="switchScenario(currentScenario, 'L2')">L2弱网</button>
          <button class="sim-chip" :class="{ active: forcedTier === 'L3' }" type="button" @click="switchScenario(currentScenario, 'L3')">L3断网</button>
          </template>
          <button class="sim-chip accent" type="button" @click="advanceNextDay">+1天结算</button>
          <button class="sim-chip accent" type="button" @click="triggerProactive('geofence')">测垭口预警</button>
          <button class="sim-chip accent" type="button" @click="triggerProactive('night_pass')">测禁夜翻预警</button>
        </div>
        <span v-if="simStatusNote" class="status-inline">{{ stripEmoji(simStatusNote) }}</span>
      </div>
    </aside>
  </Teleport>
</template>

<style scoped>
/* ==================== 顶栏手账小按钮（与顶栏胶囊按钮同高同语言） ==================== */
.task-badge { position:absolute; top:85%; white-space:nowrap; background:#132422; color:#97dfca; border-radius:1em; padding:2px 7px; font-size:13px }
.jt-dot {
  position: absolute;
  bottom: 6px;
  right: 6px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #fbbf24;
  box-shadow: 0 0 6px rgba(251, 191, 36, 0.85);
  flex-shrink: 0;
}

/* ==================== 悬浮手账面板 ==================== */
.jp-scrim {
  position: fixed;
  inset: 0;
  z-index: 64;
  background: rgba(4, 6, 11, 0.34);
}

.journal-panel {
  position: fixed;
  top: 62px;
  right: 18px;
  z-index: 66;
  width: min(440px, calc(100vw - 24px));
  max-height: min(720px, calc(100dvh - 80px));
  display: flex;
  flex-direction: column;
  background: #0b0f17;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 18px;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.68);
  color: #f1f5f9;
  overflow: hidden;
}

.jp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 13px 14px 12px 16px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  flex-shrink: 0;
}

.jp-head-left {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
  flex: 1;
}

.jp-snap {
  width: 68px;
  height: 42px;
  border-radius: 10px;
  overflow: hidden;
  background: #060911;
  border: 1px solid var(--border-subtle);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary);
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.jp-snap:hover {
  border-color: rgba(45, 212, 191, 0.5);
}

.jp-snap-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.jp-titles {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.jp-title-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.jp-title {
  font-size: 15px;
  font-weight: 800;
  color: #f8fafc;
  flex-shrink: 0;
}

.jp-counts {
  font-size: 11.5px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.jp-latest {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.hl-time {
  font-size: 12px;
  font-weight: 800;
  color: var(--accent-cyan);
  flex-shrink: 0;
}

.hl-icon {
  color: #94a3b8;
}

.hl-text {
  font-size: 13px;
  font-weight: 700;
  color: #e2e8f0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.jp-close {
  width: 32px;
  height: 32px;
  border-radius: 10px;
  background: var(--bg-panel-elevated);
  border: 1px solid var(--border-subtle);
  color: #94a3b8;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: all 0.15s ease;
}

.jp-close:hover {
  color: #f8fafc;
  border-color: rgba(148, 163, 184, 0.42);
}

.jp-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  padding: 10px 16px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  flex-shrink: 0;
}

.jp-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 13px;
  border-radius: 11px;
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.jp-btn:hover {
  border-color: rgba(148, 163, 184, 0.42);
  color: #f8fafc;
}

.jp-btn.primary {
  background: rgba(45, 212, 191, 0.16);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.48);
  font-weight: 800;
}

.jp-btn.primary:hover {
  background: rgba(45, 212, 191, 0.28);
  color: #ffffff;
}

.jp-btn.amber {
  border-color: rgba(251, 191, 36, 0.38);
  color: #fde68a;
}

.jp-btn.active {
  background: rgba(56, 189, 248, 0.18);
  border-color: var(--accent-blue);
  color: #bae6fd;
}

.status-inline {
  font-size: 11.5px;
  color: #6ee7b7;
}

.jp-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 10px 16px 0;
  overflow-x: auto;
  flex-shrink: 0;
  scrollbar-width: none;
}

.jp-tabs::-webkit-scrollbar {
  display: none;
}

.sub-tab {
  font-size: 12px;
  font-weight: 700;
  padding: 6px 11px;
  border-radius: 9px;
  background: rgba(15, 23, 42, 0.85);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.2);
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
  transition: all 0.15s ease;
}

.sub-tab:hover {
  color: #e2e8f0;
  border-color: rgba(148, 163, 184, 0.4);
}

.sub-tab.active {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.52);
}

.jp-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  touch-action: pan-y;
  -webkit-overflow-scrolling: touch;
  padding: 10px 16px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.28) transparent;
}

.jp-body-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tl-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  background: var(--bg-panel-elevated);
  border-left: 2px solid #2dd4bf;
  padding: 8px 10px;
  border-radius: 10px;
}

.tl-thumb {
  width: 86px;
  height: 52px;
  object-fit: cover;
  border-radius: 7px;
  flex-shrink: 0;
  border: 1px solid rgba(148, 163, 184, 0.25);
}

.tl-body {
  flex: 1;
  min-width: 0;
}

.tl-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tl-time {
  font-size: 12px;
  font-weight: 800;
  color: #5eead4;
}

.tl-title {
  font-size: 13.5px;
  color: #f1f5f9;
}

.tl-sum {
  font-size: 12.5px;
  color: #94a3b8;
  margin-top: 3px;
  line-height: 1.5;
}

.chron-item {
  font-size: 13px;
  line-height: 1.55;
  color: #fde68a;
  background: rgba(251, 191, 36, 0.08);
  border-left: 2px solid var(--accent-amber);
  padding: 8px 10px;
  border-radius: 8px;
}

.joke-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.joke-pill {
  font-size: 12px;
  background: rgba(45, 212, 191, 0.12);
  color: #99f6e4;
  padding: 3px 9px;
  border-radius: 7px;
}

.cap-card {
  background: var(--bg-panel-elevated);
  padding: 8px 10px;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.cap-item {
  font-size: 13px;
  line-height: 1.5;
  color: #cbd5e1;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cap-card .cap-item {
  align-items: center;
}

.cap-mile {
  color: #f1f5f9;
}

.cap-txt {
  flex: 1;
  min-width: 120px;
}

.cap-card-row {
  align-items: center;
}

.cap-full {
  flex: 1 0 100%;
  min-width: 0;
  margin: 0;
  color: #e2e8f0;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.tag-pill {
  font-size: 11px;
  color: #a7f3d0;
  background: rgba(16, 185, 129, 0.14);
  padding: 1px 7px;
  border-radius: 6px;
}

.cap-edit-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.dark-mini-input {
  background: rgba(9, 12, 20, 0.92);
  color: #f1f5f9;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 8px;
  padding: 6px 9px;
  font-size: 12.5px;
  outline: none;
}

.dark-mini-input:focus {
  border-color: rgba(45, 212, 191, 0.55);
}

.dark-mini-input.full {
  grid-column: 1 / -1;
}

.dark-mini-input.num {
  width: 64px;
}

.dark-mini-input.flex1 {
  flex: 1;
  min-width: 160px;
}

.trigger-add-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.item-ops {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.mini-op {
  background: rgba(15, 23, 42, 0.85);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 11.5px;
  cursor: pointer;
}

.mini-op:hover {
  border-color: rgba(148, 163, 184, 0.45);
  color: #f8fafc;
}

.mini-op.save {
  color: #a7f3d0;
  border-color: rgba(52, 211, 153, 0.5);
}

.mini-op.danger {
  color: #fecaca;
  border-color: rgba(248, 113, 113, 0.55);
  background: rgba(185, 28, 28, 0.28);
}

.cap-badge {
  font-size: 11px;
  color: var(--accent-blue);
  background: rgba(56, 189, 248, 0.14);
  padding: 1px 7px;
  border-radius: 6px;
  white-space: nowrap;
}

.empty-tip {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-secondary);
}

.imu-box {
  background: #10141b;
  padding: 12px;
  border: 1px solid #293642;
  border-radius: 12px;
  font-size: 13px;
  color: #cbd5e1;
  font-variant-numeric: tabular-nums;
}
.imu-box strong { color: #84e3ce; }
.imu-box p { margin: 6px 0; }
.imu-box .sim-group { margin: 7px 0; }

.sim-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.sim-label {
  font-size: 12.5px;
  color: var(--text-secondary);
}

.drive-summary {
  color: #c7d5e4; background: #101922; border-radius: 10px; padding: 10px 14px;
  margin-bottom: 10px; font-size: 14px; line-height: 1.7;
}
.drive-summary strong { color: #78e8ce; margin-right: 8px; }
.cognition-preview {
  background: #090a0f;
  color: #d1e0ed;
  font-size: 14px;
  line-height: 1.7;
  border-radius: 10px;
  padding: 10px 14px;
}

.sim-chip {
  font-size: 12.5px;
  padding: 6px 11px;
  border-radius: 9px;
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  cursor: pointer;
  transition: all 0.15s ease;
}

.sim-chip:hover {
  border-color: rgba(148, 163, 184, 0.42);
  color: #f8fafc;
}

.sim-chip:disabled {
  opacity: 0.55;
  cursor: default;
}

.sim-chip.active {
  background: #0d9488;
  color: #ffffff;
  border-color: #14b8a6;
}

.sim-chip.accent {
  border-color: rgba(251, 191, 36, 0.4);
  color: #fde68a;
}

.sim-chip.scout {
  border-color: rgba(45, 212, 191, 0.45);
  color: #99f6e4;
  background: rgba(13, 148, 136, 0.16);
}

@media (max-width: 860px) {
  .journal-panel {
    top: 58px;
    right: 10px;
    left: 10px;
    width: auto;
    max-height: calc(100dvh - 72px);
    border-radius: 16px;
  }
  .jp-head {
    padding: 11px 12px 10px;
  }
  .jp-actions {
    padding: 9px 12px;
  }
  .jp-tabs {
    padding: 9px 12px 0;
    -webkit-overflow-scrolling: touch;
  }
  .jp-body {
    padding: 10px 12px 14px;
  }
  .jp-close {
    width: 40px;
    height: 40px;
  }
  .mini-op {
    padding: 5px 9px;
    font-size: 12px;
  }
  .sub-tab {
    padding: 7px 11px;
  }
  .jp-btn {
    height: 38px;
  }
  .dark-mini-input {
    font-size: 16px;
    padding: 8px 10px;
  }
  .dark-mini-input.flex1 {
    min-width: 120px;
    flex: 1 1 160px;
  }
}
</style>
