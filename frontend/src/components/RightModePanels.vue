<script setup lang="ts">
/**
 * 数字人右侧面板扩展模式视图组 (RightModePanels)：
 * 与左侧实时语音 3D/Live2D 数字人同屏并列，支持一键切换：
 * - `footprint`: 🗺️ 实时足迹地图模式（高密轨迹、海拔/车速着色、剖面曲线 + 下一站速览）
 * - `events`: ⏱️ 事件时间轴模式（分类筛选、超车前后对比图、点击展开当刻逐字对话原话、一键让副驾语音回溯）
 * - `gallery`: 📸 影像手账墙模式（手账照片网格、后台静默延时胶片带一键收藏进手账、跨天编年史与 .zip 下载）
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import FootprintMapCard, {
  type MapEventPin,
  type RouteGeometryData,
  type RouteNodeItem,
  type TrackPointItem,
} from './FootprintMapCard.vue'
import type {
  CompanionMemoryItem,
  CustomTriggerItem,
  DailyChronicleItem,
  MemoryCapsuleItem,
  MilestoneItem,
} from '../composables/useTrailMateWs'

export interface TimelapseFrameItem {
  id: number
  trip_day: number
  captured_at: string
  camera_slot: string
  lat: number
  lng: number
  altitude_m: number
  speed_kmh: number
  nearest_place: string
  file_size_kb: number
  image_url: string
}

const props = defineProps<{
  mode: 'footprint' | 'events' | 'gallery'
  tripDay: number
  daily?: boolean
  currentPos: {
    lat: number
    lng: number
    altitude_m: number
    speed_kmh: number
    heading_deg: number
    section_name?: string
  }
  aheadMilestones: MilestoneItem[]
  capsules: MemoryCapsuleItem[]
  chronicles: DailyChronicleItem[]
  companionMemories: CompanionMemoryItem[]
  customTriggers: CustomTriggerItem[]
}>()

const emit = defineEmits<{
  (e: 'askAiRecall', promptText: string): void
  (e: 'snapAsk', slots?: string[]): void
  (e: 'refreshMemory'): void
  (e: 'openFullDashboard'): void
}>()

const loading = ref(false)
const trackPoints = ref<TrackPointItem[]>([])
const routeNodes = ref<RouteNodeItem[]>([])
const routeGeometry = ref<RouteGeometryData | null>(null)
const allEvents = ref<any[]>([])
const timelapseFrames = ref<TimelapseFrameItem[]>([])
const timelapseVideos = ref<any[]>([])
const ledgerSummary = reactive<any>({
  total_cny: 0,
  expense_count: 0,
  daily_avg_cny: 0,
  by_category: [],
  items: [],
  range_status: {
    configured: false,
    live_remaining_range_km: 0,
    full_range_km: 600,
    range_pct: 0,
    next_supply_km: null,
    next_supply_name: '',
    is_alert: false,
    low_range_warning: '',
  },
})
const kpis = reactive({
  driven_km: 0,
  raw_gps_points: 0,
  elevation_gain_m: 0,
  max_altitude_m: 0,
  max_speed_kmh: 0,
  avg_moving_speed_kmh: 0,
  total_events: 0,
  maneuver_highlights: 0,
})

// 事件时间轴模式筛选与下钻状态
const eventFilter = ref<'all' | 'dialogue' | 'maneuver' | 'snap' | 'route'>('all')
const expandedEventId = ref<number | null>(null)
const eventVerbatimMap = reactive<Record<number, Array<{ created_at: string; role: string; spoken_text: string }>>>({})
const scoutActionNote = ref('')

// 影像手账墙子标签与非阻塞大图预览
const galleryTab = ref<'capsules' | 'timelapse' | 'ledger' | 'chronicles'>('capsules')
const previewImage = ref<{ url: string; caption: string } | null>(null)
const starredFrameIds = reactive<Set<number>>(new Set())
const editingCapId = ref<number | null>(null)
const pendingDeleteCapId = ref<number | null>(null)
const editDraft = reactive({
  nearest_milestone: '',
  user_raw_text: '',
  tags: '',
})

// 延时 MP4 合成、外部相机大片导入、账本续航交互状态
const synthesizingVideo = ref(false)
const reelFps = ref(10)
const activePlayingVideo = ref<any | null>(null)
const pendingDeleteVideoId = ref<number | null>(null)
const extFileInput = ref<HTMLInputElement | null>(null)
const importingPhotos = ref(false)
const studioToast = ref('')

const expenseForm = reactive({
  category: 'fuel_energy',
  title: '',
  amount_cny: '' as string | number,
  remaining_range_km: '' as string | number,
})
const rangeInputKm = ref<string | number>('')
const pendingDeleteExpenseId = ref<number | null>(null)

function showStudioToast(msg: string) {
  studioToast.value = msg
  window.setTimeout(() => {
    if (studioToast.value === msg) studioToast.value = ''
  }, 5200)
}

let pollTimer: number | null = null

async function fetchModeData() {
  loading.value = true
  try {
    const res = await fetch('/api/dashboard/overview')
    if (res.ok) {
      const data = await res.json()
      trackPoints.value = data.track_points || []
      routeNodes.value = data.route_nodes || []
      routeGeometry.value = data.route_geometry || null
      allEvents.value = data.events || []
      timelapseFrames.value = data.timelapse_frames || []
      timelapseVideos.value = data.timelapse_videos || []
      if (!activePlayingVideo.value && timelapseVideos.value.length > 0) {
        activePlayingVideo.value = timelapseVideos.value[0]
      }
      if (data.ledger_summary) {
        Object.assign(ledgerSummary, data.ledger_summary)
        if (data.ledger_summary.range_status?.configured && !rangeInputKm.value) {
          rangeInputKm.value = Math.round(data.ledger_summary.range_status.live_remaining_range_km)
        }
      }
      if (data.kpis) Object.assign(kpis, data.kpis)
    }
  } catch {
  } finally {
    loading.value = false
  }
}

watch(
  () => props.mode,
  () => {
    void fetchModeData()
  },
)

onMounted(() => {
  void fetchModeData()
  pollTimer = window.setInterval(() => {
    void fetchModeData()
  }, 7000)
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})

const filteredEvents = computed(() => {
  return allEvents.value.filter((ev) => {
    if (eventFilter.value === 'all') return true
    if (eventFilter.value === 'dialogue') return ev.event_type === 'dialogue_moment'
    if (eventFilter.value === 'maneuver') return ev.event_type === 'maneuver_highlight'
    if (eventFilter.value === 'snap') return ev.event_type === 'journal_snap' || ev.event_type === 'milestone_pass'
    if (eventFilter.value === 'route')
      return ev.event_type === 'route_change' || ev.event_type === 'proactive_care' || ev.event_type === 'departure'
    return true
  })
})

async function toggleEventDetail(ev: any) {
  if (expandedEventId.value === ev.id) {
    expandedEventId.value = null
    return
  }
  expandedEventId.value = ev.id
  if (!eventVerbatimMap[ev.id]) {
    try {
      const res = await fetch(`/api/timeline/${ev.id}/detail`)
      if (res.ok) {
        const data = await res.json()
        eventVerbatimMap[ev.id] = data.verbatim_turns || []
      }
    } catch {}
  }
}

function askAiAboutEvent(ev: any) {
  const hhmm = (ev.event_time || '').slice(11, 16) || '刚才'
  emit(
    'askAiRecall',
    `帮我回溯一下Day${ev.trip_day} ${hhmm}在${ev.location_name}「${ev.title}」那一刻我们聊了什么、当时画面咋样？`,
  )
}

async function runScoutSim(kind: 'slow_car' | 'overtake' | 'hard_brake' | 'scenic_discover') {
  scoutActionNote.value = '👁️ 视觉观察哨看图研判中...'
  try {
    const res = await fetch('/api/scout/demo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind }),
    })
    const data = await res.json()
    const ms = data.scout?._scout_latency_ms
    scoutActionNote.value = ms ? `✅ 视觉核验完成 (${ms}ms)` : '✅ 已触发机动事件'
    await fetchModeData()
    emit('refreshMemory')
  } catch {
    scoutActionNote.value = ''
  }
  setTimeout(() => (scoutActionNote.value = ''), 3600)
}

async function starTimelapseFrame(frame: TimelapseFrameItem) {
  try {
    const res = await fetch(`/api/timelapse/${frame.id}/star`, { method: 'POST' })
    const data = await res.json()
    if (data.ok) {
      starredFrameIds.add(frame.id)
      emit('refreshMemory')
    }
  } catch {}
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
    if ((await res.json()).ok) {
      editingCapId.value = null
      emit('refreshMemory')
    }
  } catch {}
}

async function deleteCapsule(capId: number) {
  try {
    await fetch(`/api/capsules/${capId}`, { method: 'DELETE' })
    pendingDeleteCapId.value = null
    emit('refreshMemory')
  } catch {}
}

function downloadZipBundle() {
  const a = document.createElement('a')
  a.href = '/api/journal/download_zip'
  a.setAttribute('download', `roadtrip_journal_day${props.tripDay}.zip`)
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

function onMapSelectEvent(pin: MapEventPin) {
  expandedEventId.value = pin.id
}

async function synthesizeTimelapseReel() {
  if (synthesizingVideo.value) return
  synthesizingVideo.value = true
  studioToast.value = '🎬 正在合成 H.264 海拔/车速水印延时大片...'
  try {
    const res = await fetch('/api/timelapse/synthesize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fps: reelFps.value }),
    })
    const data = await res.json()
    if (data.ok && data.video) {
      timelapseVideos.value = data.timelapse_videos || [data.video]
      activePlayingVideo.value = data.video
      showStudioToast(`✅ 已合成延时大片：${data.video.title} (${data.video.file_size_mb}MB)`)
      emit('refreshMemory')
    } else {
      showStudioToast(`⚠️ ${data.error || '合成失败'}`)
    }
  } catch {
    showStudioToast('⚠️ 合成请求异常')
  } finally {
    synthesizingVideo.value = false
  }
}

async function deleteReelVideo(vidId: number) {
  try {
    const res = await fetch(`/api/media/video/${vidId}`, { method: 'DELETE' })
    const data = await res.json()
    timelapseVideos.value = data.timelapse_videos || []
    if (activePlayingVideo.value?.id === vidId) {
      activePlayingVideo.value = timelapseVideos.value[0] || null
    }
    pendingDeleteVideoId.value = null
  } catch {}
}

function triggerExternalPhotoSelect() {
  extFileInput.value?.click()
}

async function onExternalPhotosPicked(ev: Event) {
  const input = ev.target as HTMLInputElement
  const files = input.files ? Array.from(input.files) : []
  if (files.length === 0) return
  importingPhotos.value = true
  studioToast.value = `📷 正在导入 ${files.length} 张外部照片并匹配黑匣子轨迹坐标...`
  try {
    const fd = new FormData()
    const mtimes: number[] = []
    for (const f of files) {
      fd.append('files', f)
      mtimes.push(f.lastModified || Date.now())
    }
    fd.append('client_mtimes', JSON.stringify(mtimes))
    const res = await fetch('/api/media/import_external', { method: 'POST', body: fd })
    const data = await res.json()
    if (data.ok) {
      showStudioToast(`✅ 已导入 ${data.imported_count} 张大片，自动补全海拔坐标并对齐时间轴！`)
      galleryTab.value = 'capsules'
      await fetchModeData()
      emit('refreshMemory')
    } else {
      showStudioToast(`⚠️ ${data.error || '导入失败'}`)
    }
  } catch {
    showStudioToast('⚠️ 照片导入请求失败')
  } finally {
    importingPhotos.value = false
    input.value = ''
  }
}

async function submitQuickExpense() {
  const amt = Number(expenseForm.amount_cny || 0)
  const rem = Number(expenseForm.remaining_range_km || 0)
  if (amt <= 0 && rem <= 0) {
    showStudioToast('请输入消费金额或表显剩余续航公里数')
    return
  }
  try {
    const res = await fetch('/api/expenses', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        category: expenseForm.category,
        title: expenseForm.title,
        amount_cny: amt,
        remaining_range_km: rem > 0 ? rem : null,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      if (data.ledger_summary) Object.assign(ledgerSummary, data.ledger_summary)
      expenseForm.title = ''
      expenseForm.amount_cny = ''
      expenseForm.remaining_range_km = ''
      showStudioToast('✅ 已记入旅途账本！导出 .zip 时将自动附带 CSV/MD 账单')
      emit('refreshMemory')
    }
  } catch {}
}

async function calibrateRangeOnly() {
  const rem = Number(rangeInputKm.value || 0)
  if (rem <= 0) return
  try {
    const res = await fetch('/api/expenses/range', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ remaining_range_km: rem }),
    })
    const data = await res.json()
    if (data.ok && data.ledger_summary) {
      Object.assign(ledgerSummary, data.ledger_summary)
      showStudioToast(`⛽ 已校准表显剩余续航为 ${Math.round(rem)} km`)
      emit('refreshMemory')
    }
  } catch {}
}

async function removeExpenseItem(expId: number) {
  try {
    const res = await fetch(`/api/expenses/${expId}`, { method: 'DELETE' })
    const data = await res.json()
    if (data.ledger_summary) Object.assign(ledgerSummary, data.ledger_summary)
    pendingDeleteExpenseId.value = null
    emit('refreshMemory')
  } catch {}
}
</script>

<template>
  <div class="right-mode-container">
    <!-- ==================== 模式 2: 🗺️ 实时足迹地图与海拔剖面 ==================== -->
    <template v-if="mode === 'footprint'">
      <div class="mini-kpi-strip tabular-nums">
        <div class="mkpi">
          <span class="mk-lbl">实测里程</span>
          <strong class="mk-val">{{ kpis.driven_km }} <small>km</small></strong>
        </div>
        <div class="mkpi">
          <span class="mk-lbl">累计爬升</span>
          <strong class="mk-val cyan">+{{ kpis.elevation_gain_m }} <small>m</small></strong>
        </div>
        <div class="mkpi">
          <span class="mk-lbl">最高海拔</span>
          <strong class="mk-val amber">{{ kpis.max_altitude_m || Math.round(currentPos.altitude_m) }} <small>m</small></strong>
        </div>
        <div class="mkpi">
          <span class="mk-lbl">高密轨迹点</span>
          <strong class="mk-val">{{ kpis.raw_gps_points }}</strong>
        </div>
        <button class="expand-dash-btn" @click="emit('openFullDashboard')">📊 全屏看板 ↗</button>
      </div>

      <FootprintMapCard
        :track-points="trackPoints"
        :route-nodes="routeNodes"
        :route-geometry="routeGeometry"
        :events="allEvents"
        :current-pos="currentPos"
        @select-event="onMapSelectEvent"
      />

      <div v-if="aheadMilestones.length > 0" class="ahead-mini-bar">
        <span class="am-tag">前方路线节点：</span>
        <span v-for="m in aheadMilestones.slice(0, 3)" :key="m.id" class="am-node">
          {{ m.name }} ({{ m.direct_dist_km }}km · {{ m.altitude_m }}m)
        </span>
      </div>
    </template>

    <!-- ==================== 模式 3: ⏱️ 事件时间轴与视觉观察哨控制台 ==================== -->
    <template v-else-if="mode === 'events'">
      <div class="panel-card fill-scroll">
        <div class="panel-top-row">
          <div class="filter-pills">
            <button class="f-pill" :class="{ active: eventFilter === 'all' }" @click="eventFilter = 'all'">
              全部 ({{ allEvents.length }})
            </button>
            <button class="f-pill" :class="{ active: eventFilter === 'dialogue' }" @click="eventFilter = 'dialogue'">
              💬 畅聊
            </button>
            <button class="f-pill" :class="{ active: eventFilter === 'maneuver' }" @click="eventFilter = 'maneuver'">
              🚀 驾驶高光
            </button>
            <button class="f-pill" :class="{ active: eventFilter === 'snap' }" @click="eventFilter = 'snap'">
              📸 打卡
            </button>
            <button class="f-pill" :class="{ active: eventFilter === 'route' }" @click="eventFilter = 'route'">
              🗺️ 改道·提醒
            </button>
          </div>
          <button class="f-pill accent" @click="fetchModeData">🔄 刷新</button>
        </div>

        <!-- 视觉观察哨快捷联调条 -->
        <div class="scout-quick-bar">
          <span class="sq-lbl">👁️ 观察哨触发:</span>
          <button class="sq-chip" @click="runScoutSim('slow_car')">🐢 跟慢车</button>
          <button class="sq-chip" @click="runScoutSim('overtake')">🚀 超车双帧夸赞</button>
          <button class="sq-chip" @click="runScoutSim('hard_brake')">🛑 急刹关怀</button>
          <button class="sq-chip" @click="runScoutSim('scenic_discover')">👀 看景找话题</button>
          <span v-if="scoutActionNote" class="sq-note">{{ scoutActionNote }}</span>
        </div>

        <div class="events-feed">
          <div v-if="filteredEvents.length === 0" class="empty-box">
            当前分类暂无时间轴事件。行车途中的实质聊天、超车高光、路线改道与随手记会自动串联在此。
          </div>

          <div
            v-for="ev in filteredEvents"
            :key="ev.id"
            class="ev-card"
            :class="ev.event_type"
          >
            <div class="ev-header" @click="toggleEventDetail(ev)">
              <span class="ev-time tabular-nums">{{ daily ? ev.event_time.slice(5,10) : 'Day' + ev.trip_day }} {{ (ev.event_time || '').slice(11, 16) }}</span>
              <strong class="ev-title">{{ ev.title }}</strong>
              <span class="ev-loc">@{{ ev.location_name }} · {{ ev.altitude_m }}m</span>
              <button class="ev-recall-btn" @click.stop="askAiAboutEvent(ev)">🗣️ 让副驾回溯</button>
            </div>

            <div class="ev-content-row">
              <img
                v-if="ev.thumb_data_url || ev.photo_url"
                :src="ev.thumb_data_url || ev.photo_url"
                alt="事件底片"
                class="ev-img"
                @click="previewImage = { url: ev.photo_url || ev.thumb_data_url, caption: `${ev.title} (@${ev.location_name} ${ev.altitude_m}m)` }"
              />
              <div class="ev-summary">{{ ev.summary }}</div>
            </div>

            <!-- 展开当刻逐字原始对话 -->
            <div v-if="expandedEventId === ev.id" class="verbatim-box">
              <div class="vb-head">📜 关联逐字原始对话记录：</div>
              <div v-if="!eventVerbatimMap[ev.id] || eventVerbatimMap[ev.id].length === 0" class="vb-empty">
                该事件为系统自动记录节点（无额外对话轮次）
              </div>
              <div
                v-for="(turn, tIdx) in eventVerbatimMap[ev.id]"
                :key="tIdx"
                class="vb-turn"
                :class="turn.role"
              >
                <span class="vb-role">{{ turn.role === 'user' ? '主驾' : '副驾' }} ({{ turn.created_at.slice(11, 19) }})：</span>
                <span>{{ turn.spoken_text }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- ==================== 模式 4: 📸 影像手账墙、延时 MP4 大片与旅途账本续航 ==================== -->
    <template v-else-if="mode === 'gallery'">
      <div class="panel-card fill-scroll">
        <input
          ref="extFileInput"
          type="file"
          accept="image/*"
          multiple
          style="display: none"
          @change="onExternalPhotosPicked"
        />
        <div class="panel-top-row">
          <div class="filter-pills">
            <button
              class="f-pill"
              :class="{ active: galleryTab === 'capsules' }"
              @click="galleryTab = 'capsules'"
            >
              📸 手账墙 ({{ capsules.length }})
            </button>
            <button
              class="f-pill"
              :class="{ active: galleryTab === 'timelapse' }"
              @click="galleryTab = 'timelapse'"
            >
              🎬 延时·MP4 ({{ timelapseFrames.length }})
            </button>
            <button
              class="f-pill"
              :class="{ active: galleryTab === 'ledger' }"
              @click="galleryTab = 'ledger'"
            >
              💰 账本·续航 (¥{{ Math.round(ledgerSummary.total_cny || 0) }})
            </button>
            <button
              class="f-pill"
              :class="{ active: galleryTab === 'chronicles' }"
              @click="galleryTab = 'chronicles'"
            >
              📚 编年史
            </button>
          </div>

          <div class="filter-pills">
            <button class="f-pill" :disabled="importingPhotos" @click="triggerExternalPhotoSelect">
              {{ importingPhotos ? '导入中...' : '📷 导入相机大片' }}
            </button>
            <button class="f-pill" @click="emit('snapAsk', ['front', 'left', 'right'])">📸 多视角抓拍</button>
            <button class="f-pill accent" @click="downloadZipBundle">📦 下载 .zip</button>
          </div>
        </div>

        <div v-if="studioToast" class="studio-toast-bar">{{ studioToast }}</div>

        <!-- 非阻塞页内大图预览条 -->
        <div v-if="previewImage" class="inline-lightbox">
          <div class="lb-top">
            <span>{{ previewImage.caption }}</span>
            <button class="f-pill" @click="previewImage = null">关闭预览 ✕</button>
          </div>
          <img :src="previewImage.url" alt="高清预览" class="lb-img" />
        </div>

        <!-- 子视图 1: 手账实拍卡片网格 -->
        <div v-if="galleryTab === 'capsules'" class="gallery-grid">
          <div v-if="capsules.length === 0" class="empty-box">
            暂无手账照片胶囊。点击右上角『📸 多视角抓拍』或语音说“拍一下窗外记一句…”即可定格！
          </div>

          <div v-for="cap in capsules" :key="cap.id" class="media-card">
            <img
              v-if="cap.media && cap.media[0]?.thumb_data_url"
              :src="cap.media[0].thumb_data_url"
              alt="手账实拍"
              class="mc-img"
              @click="previewImage = { url: cap.media[0].thumb_data_url, caption: `Day${cap.trip_day} ${cap.nearest_milestone} (${cap.altitude_m}m)` }"
            />
            <div class="mc-body">
              <div class="mc-meta">
                <span class="ev-time">Day{{ cap.trip_day }} · {{ cap.altitude_m }}m</span>
                <strong>{{ cap.nearest_milestone }}</strong>
              </div>

              <template v-if="editingCapId === cap.id">
                <input v-model.trim="editDraft.nearest_milestone" class="mini-inp" placeholder="地标" />
                <input v-model="editDraft.user_raw_text" class="mini-inp" placeholder="随手记文字" />
                <input v-model.trim="editDraft.tags" class="mini-inp" placeholder="标签" />
                <div class="mc-ops">
                  <button class="f-pill accent" @click="saveEditCapsule(cap.id)">💾 保存</button>
                  <button class="f-pill" @click="editingCapId = null">取消</button>
                </div>
              </template>
              <template v-else>
                <p class="mc-quote">「{{ cap.user_raw_text || cap.ai_reflection }}」</p>
                <div class="mc-ops">
                  <span v-if="cap.tags" class="mc-tag">{{ cap.tags }}</span>
                  <button class="mini-link" @click="beginEditCapsule(cap)">✏️ 编辑</button>
                  <button
                    v-if="pendingDeleteCapId !== cap.id"
                    class="mini-link"
                    @click="pendingDeleteCapId = cap.id"
                  >
                    🗑️ 删除
                  </button>
                  <template v-else>
                    <button class="mini-link danger" @click="deleteCapsule(cap.id)">确认删</button>
                    <button class="mini-link" @click="pendingDeleteCapId = null">取消</button>
                  </template>
                </div>
              </template>
            </div>
          </div>
        </div>

        <!-- 子视图 2: 一键合成 HUD 延时 MP4 大片 + 后台静默延时摄影胶片带 -->
        <div v-else-if="galleryTab === 'timelapse'" class="events-feed">
          <div class="reel-studio-box">
            <div class="panel-top-row">
              <div>
                <strong class="ev-title">🎬 FFmpeg 行车延时大片一键合成（带海拔/车速/地标 HUD 水印）</strong>
                <div class="vb-empty">将沿途静默归档的底片压制为标准 720p H.264 MP4，可直接播放或保存手机发抖音/朋友圈</div>
              </div>
              <div class="filter-pills">
                <select v-model.number="reelFps" class="mini-inp">
                  <option :value="8">8 fps (舒缓)</option>
                  <option :value="12">12 fps (标准)</option>
                  <option :value="20">20 fps (快节奏)</option>
                </select>
                <button class="f-pill accent" :disabled="synthesizingVideo" @click="synthesizeTimelapseReel">
                  {{ synthesizingVideo ? '⏳ 正在压制 MP4...' : '🎬 一键合成延时大片 (.mp4)' }}
                </button>
              </div>
            </div>

            <div v-if="activePlayingVideo" class="video-player-card">
              <video
                :key="activePlayingVideo.play_url"
                :src="activePlayingVideo.play_url"
                controls
                autoplay
                muted
                playsinline
                class="inline-reel-video"
              ></video>
              <div class="panel-top-row tabular-nums">
                <span class="ev-time">
                  {{ activePlayingVideo.title }} · {{ activePlayingVideo.duration_sec }}s · {{ activePlayingVideo.file_size_mb }}MB ({{ activePlayingVideo.encoder }})
                </span>
                <div class="filter-pills">
                  <a :href="activePlayingVideo.download_url" class="f-pill accent" download>⬇️ 下载 MP4</a>
                  <button
                    v-if="pendingDeleteVideoId !== activePlayingVideo.id"
                    class="f-pill"
                    @click="pendingDeleteVideoId = activePlayingVideo.id"
                  >
                    🗑️ 删除
                  </button>
                  <template v-else>
                    <button class="mini-link danger" @click="deleteReelVideo(activePlayingVideo.id)">确认删</button>
                    <button class="mini-link" @click="pendingDeleteVideoId = null">取消</button>
                  </template>
                </div>
              </div>
              <div v-if="timelapseVideos.length > 1" class="filter-pills">
                <button
                  v-for="v in timelapseVideos"
                  :key="v.id"
                  class="sq-chip"
                  :class="{ active: activePlayingVideo.id === v.id }"
                  @click="activePlayingVideo = v"
                >
                  🎞️ {{ v.title }} ({{ v.created_at.slice(11, 16) }})
                </button>
              </div>
            </div>
          </div>

          <div class="gallery-grid">
            <div v-if="timelapseFrames.length === 0" class="empty-box">
              后台延时摄影正在按设定间隔自动归档（零 Token 消耗），点击上方按钮也可即刻抓取合成首支样片。
            </div>

            <div v-for="tf in timelapseFrames" :key="tf.id" class="media-card">
              <img
                :src="tf.image_url"
                loading="lazy"
                alt="延时底片"
                class="mc-img"
                @click="previewImage = { url: tf.image_url, caption: `延时底片 · ${tf.captured_at} @${tf.nearest_place} (${tf.altitude_m}m)` }"
              />
              <div class="mc-body">
                <div class="mc-meta tabular-nums">
                  <span class="ev-time">{{ tf.captured_at.slice(11, 19) }}</span>
                  <span>{{ tf.altitude_m }}m · {{ Math.round(tf.speed_kmh) }}km/h</span>
                </div>
                <div class="mc-ops">
                  <span class="ev-loc">{{ tf.nearest_place }}</span>
                  <button
                    class="mini-link star"
                    :disabled="starredFrameIds.has(tf.id)"
                    @click="starTimelapseFrame(tf)"
                  >
                    {{ starredFrameIds.has(tf.id) ? '已入库 ✓' : '⭐ 收藏进手账' }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 子视图 3: 旅途随口记账本 & 油电剩余续航防抛锚 -->
        <div v-else-if="galleryTab === 'ledger'" class="events-feed">
          <!-- 动态剩余续航仪表条 -->
          <div class="range-gauge-box" :class="{ alert: ledgerSummary.range_status?.is_alert }">
            <div class="panel-top-row tabular-nums">
              <div>
                <strong class="ev-title">
                  ⛽ 动态剩余续航：
                  {{
                    ledgerSummary.range_status?.configured
                      ? `${Math.round(ledgerSummary.range_status.live_remaining_range_km)} km`
                      : '未校准（随口说“表显还能跑550公里”或右侧输入）'
                  }}
                </strong>
                <div v-if="ledgerSummary.range_status?.next_supply_km" class="ev-loc">
                  前方最近补给：{{ ledgerSummary.range_status.next_supply_name }}（约 {{ ledgerSummary.range_status.next_supply_km }} km）
                </div>
              </div>
              <div class="filter-pills">
                <input
                  v-model="rangeInputKm"
                  type="number"
                  min="0"
                  max="2000"
                  class="mini-inp"
                  style="width: 96px"
                  placeholder="表显续航km"
                />
                <button class="f-pill accent" @click="calibrateRangeOnly">校准续航</button>
              </div>
            </div>
            <div v-if="ledgerSummary.range_status?.configured" class="range-bar-track">
              <div
                class="range-bar-fill"
                :class="{ danger: ledgerSummary.range_status.is_alert }"
                :style="{ width: `${Math.max(4, ledgerSummary.range_status.range_pct)}%` }"
              ></div>
            </div>
            <div v-if="ledgerSummary.range_status?.low_range_warning" class="range-warn-text">
              ⚠️ {{ ledgerSummary.range_status.low_range_warning }}
            </div>
          </div>

          <!-- 累计花费与快速记一笔 -->
          <div class="reel-studio-box">
            <div class="panel-top-row tabular-nums">
              <div>
                <strong class="ev-title">💰 旅程累计总花费：¥ {{ Number(ledgerSummary.total_cny || 0).toFixed(1) }}</strong>
                <span class="ev-loc" style="margin-left: 10px">
                  共 {{ ledgerSummary.expense_count || 0 }} 笔 · 日均 ¥ {{ ledgerSummary.daily_avg_cny || 0 }}
                </span>
              </div>
              <span class="vb-empty">💡 开车直接说“记一下加了320块钱油，还能跑560公里”自动入账</span>
            </div>

            <div class="ledger-form-row">
              <select v-model="expenseForm.category" class="mini-inp">
                <option value="fuel_energy">⛽ 油电补能</option>
                <option value="lodging">🏨 酒店住宿</option>
                <option value="food">🍜 餐饮美食</option>
                <option value="toll">🛣️ 路桥停车</option>
                <option value="ticket">🎫 门票娱乐</option>
                <option value="other">🛍️ 其他支出</option>
              </select>
              <input v-model.trim="expenseForm.title" class="mini-inp" placeholder="摘要(如:92号汽油/石锅鸡)" />
              <input
                v-model="expenseForm.amount_cny"
                type="number"
                min="0"
                step="0.01"
                class="mini-inp"
                style="width: 86px"
                placeholder="金额 ¥"
              />
              <input
                v-model="expenseForm.remaining_range_km"
                type="number"
                min="0"
                class="mini-inp"
                style="width: 96px"
                placeholder="续航km(选填)"
              />
              <button class="f-pill accent" @click="submitQuickExpense">＋ 记一笔</button>
            </div>

            <div v-if="ledgerSummary.by_category?.some((c: any) => c.amount_cny > 0)" class="cat-bars">
              <div
                v-for="cat in ledgerSummary.by_category.filter((c: any) => c.amount_cny > 0)"
                :key="cat.category"
                class="cat-bar-row tabular-nums"
              >
                <span class="cat-lbl">{{ cat.badge }}</span>
                <div class="cat-track">
                  <div class="cat-fill" :style="{ width: `${Math.max(4, cat.pct)}%`, background: cat.color }"></div>
                </div>
                <span class="cat-amt">¥{{ cat.amount_cny }} ({{ cat.pct }}%)</span>
              </div>
            </div>
          </div>

          <!-- 账单流水列表 -->
          <div v-for="it in ledgerSummary.items" :key="it.id" class="ev-card">
            <div class="panel-top-row tabular-nums">
              <div class="filter-pills">
                <span class="ev-time">Day{{ it.trip_day }}</span>
                <span class="mc-tag">{{ it.category_badge }}</span>
                <strong class="ev-title">{{ it.title }}</strong>
                <span class="ev-loc">@{{ it.location_name }}</span>
              </div>
              <div class="filter-pills">
                <strong v-if="it.amount_cny > 0" style="color: #fde68a">¥{{ it.amount_cny }}</strong>
                <span v-if="it.remaining_range_km > 0" class="ev-time">⛽续航 {{ it.remaining_range_km }}km</span>
                <button
                  v-if="pendingDeleteExpenseId !== it.id"
                  class="mini-link"
                  @click="pendingDeleteExpenseId = it.id"
                >
                  🗑️
                </button>
                <template v-else>
                  <button class="mini-link danger" @click="removeExpenseItem(it.id)">确认删</button>
                  <button class="mini-link" @click="pendingDeleteExpenseId = null">取消</button>
                </template>
              </div>
            </div>
          </div>
        </div>

        <!-- 子视图 4: 跨天编年史与共同梗 -->
        <div v-else class="events-feed">
          <div v-if="companionMemories.length > 0" class="jokes-box">
            <div class="vb-head">🤝 旅途专属共同梗与车主偏好：</div>
            <div class="filter-pills">
              <span v-for="m in companionMemories" :key="m.mem_key" class="joke-badge">
                Day{{ m.origin_day }} · {{ m.content }}
              </span>
            </div>
          </div>
          <div v-if="chronicles.length === 0" class="empty-box">
            首日行程推进中，跨天结算后自动生成每日《共同经历编年史》。
          </div>
          <div v-for="ch in chronicles" :key="ch.trip_day" class="chronicle-card">
            <div class="ev-header">
              <strong class="ev-title">📖 Day {{ ch.trip_day }} · {{ ch.route_span }}</strong>
              <span class="ev-time">最高海拔 {{ ch.max_altitude_m }}m · {{ ch.trip_date }}</span>
            </div>
            <p class="ev-summary">{{ ch.summary_text }}</p>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.right-mode-container {
  display: flex;
  flex-direction: column;
  gap: 9px;
  flex: 1;
  min-height: 0;
}

.mini-kpi-strip {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 13px;
  padding: 8px 12px;
}

.mkpi {
  display: flex;
  flex-direction: column;
  padding-right: 10px;
  border-right: 1px solid var(--border-subtle);
}

.mkpi:last-of-type {
  border-right: none;
}

.mk-lbl {
  font-size: 10.5px;
  color: var(--text-secondary);
}

.mk-val {
  font-size: 16px;
  color: #f8fafc;
}

.mk-val.cyan {
  color: #5eead4;
}

.mk-val.amber {
  color: #fde68a;
}

.mk-val small {
  font-size: 10.5px;
  font-weight: 500;
  color: var(--text-secondary);
}

.expand-dash-btn {
  margin-left: auto;
  background: rgba(45, 212, 191, 0.16);
  color: #99f6e4;
  border: 1px solid rgba(45, 212, 191, 0.45);
  border-radius: 9px;
  padding: 6px 11px;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}

.ahead-mini-bar {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 8px 12px;
  font-size: 11.5px;
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.am-tag {
  color: var(--accent-cyan);
  font-weight: 700;
}

.am-node {
  color: #cbd5e1;
  background: var(--bg-panel-elevated);
  padding: 2px 9px;
  border-radius: 99px;
}

.panel-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.panel-card.fill-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.panel-top-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.filter-pills {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.f-pill {
  background: rgba(15, 23, 42, 0.85);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 8px;
  padding: 4px 10px;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}

.f-pill.active,
.f-pill.accent {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.52);
}

.scout-quick-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  background: rgba(9, 13, 22, 0.72);
  border: 1px dashed rgba(45, 212, 191, 0.3);
  border-radius: 10px;
  padding: 6px 10px;
}

.sq-lbl {
  font-size: 11px;
  color: #94a3b8;
}

.sq-chip {
  background: rgba(13, 148, 136, 0.16);
  color: #99f6e4;
  border: 1px solid rgba(45, 212, 191, 0.36);
  border-radius: 7px;
  padding: 3px 8px;
  font-size: 11px;
  cursor: pointer;
}

.sq-note {
  font-size: 11px;
  color: #6ee7b7;
}

.events-feed {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ev-card {
  background: var(--bg-panel-elevated);
  border-left: 3px solid #2dd4bf;
  border-radius: 10px;
  padding: 8px 11px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ev-card.maneuver_highlight {
  border-left-color: #fbbf24;
}

.ev-card.route_change {
  border-left-color: #38bdf8;
}

.ev-header {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  cursor: pointer;
}

.ev-time {
  font-size: 11px;
  font-weight: 700;
  color: #5eead4;
}

.ev-title {
  font-size: 12.5px;
  color: #f8fafc;
}

.ev-loc {
  font-size: 11px;
  color: #7dd3fc;
}

.ev-recall-btn {
  margin-left: auto;
  background: rgba(56, 189, 248, 0.14);
  color: #bae6fd;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 6px;
  padding: 2px 8px;
  font-size: 10.5px;
  cursor: pointer;
}

.ev-content-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.ev-img {
  width: 112px;
  height: 62px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  flex-shrink: 0;
  cursor: zoom-in;
}

.ev-summary {
  font-size: 12px;
  color: #cbd5e1;
  line-height: 1.45;
}

.verbatim-box {
  background: rgba(9, 13, 22, 0.82);
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 8px;
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.vb-head {
  font-size: 11px;
  font-weight: 700;
  color: #fde68a;
}

.vb-empty {
  font-size: 11px;
  color: var(--text-secondary);
}

.vb-turn {
  font-size: 11.5px;
  color: #e2e8f0;
  line-height: 1.4;
}

.vb-turn.user .vb-role {
  color: #38bdf8;
  font-weight: 700;
}

.vb-turn.assistant .vb-role {
  color: #5eead4;
  font-weight: 700;
}

.inline-lightbox {
  background: rgba(6, 9, 17, 0.96);
  border: 1px solid rgba(45, 212, 191, 0.45);
  border-radius: 11px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.lb-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: #99f6e4;
}

.lb-img {
  width: 100%;
  max-height: 250px;
  object-fit: contain;
  border-radius: 8px;
}

.gallery-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
}

.media-card {
  background: var(--bg-panel-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: 11px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.mc-img {
  width: 100%;
  height: 118px;
  object-fit: cover;
  background: #060911;
  cursor: zoom-in;
}

.mc-body {
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.mc-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11.5px;
  color: #f1f5f9;
}

.mc-quote {
  font-size: 11.5px;
  color: #cbd5e1;
  line-height: 1.38;
}

.mc-ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mc-tag {
  font-size: 10px;
  color: #a7f3d0;
  background: rgba(16, 185, 129, 0.14);
  padding: 1px 6px;
  border-radius: 5px;
}

.mini-link {
  margin-left: auto;
  background: rgba(15, 23, 42, 0.9);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 5px;
  padding: 2px 7px;
  font-size: 10.5px;
  cursor: pointer;
}

.mini-link.star {
  color: #fde68a;
  border-color: rgba(251, 191, 36, 0.42);
}

.mini-link.danger {
  color: #fecaca;
  border-color: #f87171;
  background: rgba(185, 28, 28, 0.3);
}

.mini-inp {
  background: rgba(9, 12, 20, 0.95);
  color: #f1f5f9;
  border: 1px solid rgba(148, 163, 184, 0.3);
  border-radius: 6px;
  padding: 4px 7px;
  font-size: 11px;
}

.jokes-box,
.chronicle-card {
  background: var(--bg-panel-elevated);
  border-radius: 10px;
  padding: 8px 11px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.chronicle-card {
  border-left: 3px solid #fbbf24;
}

.joke-badge {
  font-size: 11px;
  background: rgba(45, 212, 191, 0.14);
  color: #99f6e4;
  padding: 3px 9px;
  border-radius: 99px;
}

.empty-box {
  grid-column: 1 / -1;
  font-size: 12px;
  color: var(--text-secondary);
  padding: 14px 6px;
}

.studio-toast-bar {
  background: rgba(16, 185, 129, 0.16);
  border: 1px solid rgba(52, 211, 153, 0.45);
  color: #a7f3d0;
  border-radius: 9px;
  padding: 6px 10px;
  font-size: 11.5px;
  font-weight: 600;
}

.reel-studio-box,
.range-gauge-box {
  background: var(--bg-panel-elevated);
  border: 1px solid rgba(56, 189, 248, 0.24);
  border-radius: 12px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.range-gauge-box.alert {
  border-color: rgba(248, 113, 113, 0.65);
  background: rgba(69, 10, 10, 0.36);
}

.range-bar-track {
  width: 100%;
  height: 8px;
  background: rgba(15, 23, 42, 0.9);
  border-radius: 99px;
  overflow: hidden;
}

.range-bar-fill {
  height: 100%;
  background: linear-gradient(90deg, #22d3ee, #34d399);
  border-radius: 99px;
}

.range-bar-fill.danger {
  background: linear-gradient(90deg, #ef4444, #f59e0b);
}

.range-warn-text {
  font-size: 11.5px;
  color: #fecaca;
  font-weight: 700;
}

.video-player-card {
  background: rgba(6, 9, 17, 0.92);
  border: 1px solid rgba(45, 212, 191, 0.35);
  border-radius: 10px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.inline-reel-video {
  width: 100%;
  max-height: 240px;
  border-radius: 7px;
  background: #000;
}

.ledger-form-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cat-bars {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.cat-bar-row {
  display: grid;
  grid-template-columns: 92px 1fr 112px;
  align-items: center;
  gap: 8px;
  font-size: 11px;
}

.cat-lbl {
  color: #cbd5e1;
}

.cat-track {
  height: 7px;
  background: rgba(15, 23, 42, 0.88);
  border-radius: 99px;
  overflow: hidden;
}

.cat-fill {
  height: 100%;
  border-radius: 99px;
}

.cat-amt {
  text-align: right;
  color: #e2e8f0;
}

@media (max-width: 720px) {
  .gallery-grid {
    grid-template-columns: 1fr;
  }
}
</style>
