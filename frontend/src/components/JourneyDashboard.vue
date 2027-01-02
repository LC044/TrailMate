<script setup lang="ts">
/**
 * 独立全屏《全景旅途数据与足迹看板》界面 (JourneyDashboard)：
 * - 严格遵守 OLED 暗黑防眩光 (#090A0F)、100% 离线零外部 CDN 与零阻塞弹窗红线；
 * - 汇集多旅程切换、按天筛选、6 大核心里程/海拔爬升/车速/黑匣子 KPI、全尺寸离线矢量足迹地图、
 *   海拔车速联动剖面、事件类型统计与搜索、点击事件图钉下钻逐字原话+高清照片、延时胶片流与 ZIP 导出。
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import HudIcon from './HudIcon.vue'
import FootprintMapCard, {
  type MapEventPin,
  type RouteGeometryData,
  type RouteNodeItem,
  type TrackPointItem,
} from './FootprintMapCard.vue'
import type { TimelapseFrameItem } from './RightModePanels.vue'

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'tripSwitched'): void
}>()

const loading = ref(false)
const selectedDay = ref<number | null>(null) // null = 全程总览
const availableDays = ref<number[]>([1])
const tripsList = ref<Array<{ trip_id: string; trip_title: string; origin_name: string; destination_name: string; current_day: number; route_mode?: string }>>([])
const activeTripId = ref('')

const tripMeta = reactive({
  trip_title: '自驾旅程',
  origin_name: '起点',
  destination_name: '终点',
  vehicle_name: '自驾座驾',
  started_date: '',
  current_day: 1,
  route_mode: '',
  route_summary: '',
})

const currentPos = reactive({
  lat: 30.0508,
  lng: 101.9625,
  altitude_m: 2560,
  speed_kmh: 0,
  heading_deg: 270,
  section_name: '',
  dist_to_dest_km: 0,
  destination_name: '终点',
  cruise_mode: false,
  temporary_stop: null as { name: string; direct_dist_km?: number } | null,
})

const archiveStats = reactive({
  effective_archive_dir: 'data/trips',
  disk_free_gb: 0,
  disk_total_gb: 0,
  today_gps_points: 0,
  total_gps_points: 0,
  today_timelapse_count: 0,
  total_timelapse_count: 0,
})

const kpis = reactive({
  driven_km: 0,
  raw_gps_points: 0,
  elevation_gain_m: 0,
  max_altitude_m: 0,
  min_altitude_m: 0,
  max_speed_kmh: 0,
  avg_moving_speed_kmh: 0,
  total_events: 0,
  maneuver_highlights: 0,
  user_turns: 0,
  assistant_turns: 0,
  interrupted_turns: 0,
  visited_milestones: 0,
  total_route_nodes: 0,
})

const eventBreakdown = reactive<Record<string, number>>({
  departure: 0,
  dialogue_moment: 0,
  journal_snap: 0,
  milestone_pass: 0,
  route_change: 0,
  maneuver_highlight: 0,
  proactive_care: 0,
})

const routeNodes = ref<RouteNodeItem[]>([])
const routeGeometry = ref<RouteGeometryData | null>(null)
const trackPoints = ref<TrackPointItem[]>([])
const events = ref<any[]>([])
const daily = ref<{
  enabled: boolean; simulated: boolean; departure: string; revisited: number
  week: { day: string; drives: number; km: number; seconds: number }[]
  frequent: { name: string; visits: number; days: number; period: string; activity: string; last_day: string }[]
} | null>(null)
const weekStats = computed(() => {
  const days = daily.value?.week || []
  return {
    km: days.reduce((n, d) => n + d.km, 0),
    drives: days.reduce((n, d) => n + d.drives, 0),
    seconds: days.reduce((n, d) => n + d.seconds, 0),
    max: Math.max(0.1, ...days.map(d => d.km)),
  }
})
const drives = ref<Array<{
  id: number; origin: string; destination: string; started_at: string; ended_at: string;
  distance_km: number; seconds: number; finished: number; source: string
}>>([])
function dayLabel(day: number) {
  if (tripMeta.route_mode !== 'cruise') return 'Day ' + day
  const date = new Date(tripMeta.started_date + 'T00:00:00Z')
  if (isNaN(date.getTime())) return '第 ' + day + ' 天'
  date.setUTCDate(date.getUTCDate() + day - 1)
  return date.toISOString().slice(0, 10)
}
const capsules = ref<any[]>([])
const chronicles = ref<any[]>([])
const parking = ref<{
  label: string; duration: number
  stats: { drive: number; stopped: number; rests: number; scenic: number; longest: number; visits: number }
  spot?: { lat: number; lng: number; place: string; address?: string; day: number; highlight: number; pictures: number }
} | null>(null)
const finder = ref('')
function minutes(seconds: number) {
  const n = Math.floor(seconds / 60)
  return n < 60 ? n + ' 分钟' : Math.floor(n / 60) + ' 小时 ' + n % 60 + ' 分钟'
}
function locateCar() {
  const spot = parking.value?.spot
  if (!spot?.day) return
  if (!navigator.geolocation) {
    finder.value = '定位不可用，可查看下方停车坐标'
    return
  }
  finder.value = '正在获取本机位置…'
  navigator.geolocation.getCurrentPosition(({ coords }) => {
    if (spot !== parking.value?.spot) return
    const north = (spot.lat - coords.latitude) * 111195
    const east = (spot.lng - coords.longitude) * 111195 * Math.cos(coords.latitude * Math.PI / 180)
    const dir = ['北', '东北', '东', '东南', '南', '西南', '西', '西北']
    const angle = Math.round(Math.atan2(east, north) * 4 / Math.PI)
    const meters = Math.round(Math.hypot(north, east))
    finder.value = meters < Math.max(coords.accuracy, 10) ? '已在停车点定位误差范围内'
      : `停车点在${dir[(angle + 8) % 8]}侧，直线约 ${meters} 米（本机精度 ±${Math.ceil(coords.accuracy)} 米）`
  }, () => { finder.value = '定位不可用，可查看下方停车坐标' }, { enableHighAccuracy: true, timeout: 8000 })
}
const companion = ref<{
  day: number; diary: string; radio: boolean; game: boolean; preference: string; pace: number
  postcard?: { status: string; line: string; evidence: number[] }
  reflections?: { topic: string; days: number }[]
  wish: { title: string; done: boolean; evidence: number[] }
  badges: { name: string; evidence: string }[]
} | null>(null)
const companionMemories = ref<any[]>([])
const customTriggers = ref<any[]>([])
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

// 事件探索器与大片/账本工坊状态
const searchKeyword = ref('')
const typeFilter = ref<string>('all')
const inspectedEvent = ref<any | null>(null)
const inspectedVerbatim = ref<Array<{ created_at: string; role: string; spoken_text: string }>>([])
const inspectedPhotoUrl = ref<string>('')
const mediaShelfTab = ref<'timelapse' | 'ledger' | 'capsules' | 'chronicles' | 'buddy'>('timelapse')
const starredFrameIds = reactive<Set<number>>(new Set())
const zoomedImage = ref<{ url: string; title: string } | null>(null)

const dashToast = ref('')
const synthesizingReel = ref(false)
const dashReelFps = ref(12)
const activeReelVideo = ref<any | null>(null)
const pendingDeleteReelId = ref<number | null>(null)
const dashExtPhotoInput = ref<HTMLInputElement | null>(null)
const importingExt = ref(false)

const dashExpenseForm = reactive({
  category: 'fuel_energy',
  title: '',
  amount_cny: '' as string | number,
  remaining_range_km: '' as string | number,
})
const dashRangeInput = ref<string | number>('')
const pendingDeleteDashExpId = ref<number | null>(null)

function showDashToast(msg: string) {
  dashToast.value = msg
  window.setTimeout(() => {
    if (dashToast.value === msg) dashToast.value = ''
  }, 5200)
}

async function loadTripsIndex() {
  try {
    const r = await fetch('/api/trips')
    if (r.ok) {
      const d = await r.json()
      tripsList.value = d.trips || []
      activeTripId.value = d.active_trip_id || ''
    }
  } catch {}
}

async function fetchDashboard() {
  loading.value = true
  try {
    const q = selectedDay.value !== null ? `?trip_day=${selectedDay.value}` : ''
    const r = await fetch(`/api/dashboard/overview${q}`)
    if (r.ok) {
      const data = await r.json()
      if (data.ok === false) return
      activeTripId.value = data.trip_id || activeTripId.value
      if (data.trip_profile) Object.assign(tripMeta, data.trip_profile)
      if (data.current_pos) Object.assign(currentPos, data.current_pos)
      if (data.archive_stats) Object.assign(archiveStats, data.archive_stats)
      if (data.kpis) Object.assign(kpis, data.kpis)
      if (data.event_breakdown) Object.assign(eventBreakdown, data.event_breakdown)
      if (Array.isArray(data.available_days)) availableDays.value = data.available_days
      routeNodes.value = data.route_nodes || []
      routeGeometry.value = data.route_geometry || null
      trackPoints.value = data.track_points || []
      events.value = data.events || []
      daily.value = data.daily || null
      drives.value = data.drive_legs || []
      capsules.value = data.capsules || []
      chronicles.value = data.chronicles || []
      parking.value = data.parking || null
      finder.value = ''
      companion.value = data.companion || null
      companionMemories.value = data.companion_memories || []
      customTriggers.value = data.custom_triggers || []
      timelapseFrames.value = data.timelapse_frames || []
      timelapseVideos.value = data.timelapse_videos || []
      if (!activeReelVideo.value && timelapseVideos.value.length > 0) {
        activeReelVideo.value = timelapseVideos.value[0]
      }
      if (data.ledger_summary) {
        Object.assign(ledgerSummary, data.ledger_summary)
        if (data.ledger_summary.range_status?.configured && !dashRangeInput.value) {
          dashRangeInput.value = Math.round(data.ledger_summary.range_status.live_remaining_range_km)
        }
      }
    }
  } catch {
  } finally {
    loading.value = false
  }
}

async function selectDayFilter(day: number | null) {
  selectedDay.value = day
  inspectedEvent.value = null
  await fetchDashboard()
}

async function switchTripInDashboard(tid: string) {
  if (!tid || tid === activeTripId.value) return
  try {
    const r = await fetch('/api/trips/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_id: tid }),
    })
    if ((await r.json()).ok) {
      selectedDay.value = null
      inspectedEvent.value = null
      await loadTripsIndex()
      await fetchDashboard()
      emit('tripSwitched')
    }
  } catch {}
}

async function inspectEventItem(ev: any) {
  inspectedEvent.value = ev
  inspectedVerbatim.value = []
  inspectedPhotoUrl.value = ev.photo_url || ev.thumb_data_url || ''
  try {
    const r = await fetch(`/api/timeline/${ev.id}/detail`)
    if (r.ok) {
      const d = await r.json()
      inspectedVerbatim.value = d.verbatim_turns || []
      if (d.photo_url) inspectedPhotoUrl.value = d.photo_url
    }
  } catch {}
}

function handleMapPinSelected(pin: MapEventPin) {
  const matched = events.value.find((e) => e.id === pin.id) || pin
  void inspectEventItem(matched)
}

async function starTimelapse(tf: TimelapseFrameItem) {
  try {
    const r = await fetch(`/api/timelapse/${tf.id}/star`, { method: 'POST' })
    if ((await r.json()).ok) {
      starredFrameIds.add(tf.id)
      await fetchDashboard()
    }
  } catch {}
}

function downloadFullZip() {
  const a = document.createElement('a')
  a.href = '/api/journal/download_zip'
  a.setAttribute('download', `roadtrip_${activeTripId.value}.zip`)
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

async function synthesizeDashTimelapse() {
  if (synthesizingReel.value) return
  synthesizingReel.value = true
  dashToast.value = '🎬 FFmpeg 正在压制 H.264 海拔/车速 HUD 水印延时大片...'
  try {
    const r = await fetch('/api/timelapse/synthesize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_day: selectedDay.value, fps: dashReelFps.value }),
    })
    const d = await r.json()
    if (d.ok && d.video) {
      timelapseVideos.value = d.timelapse_videos || [d.video]
      activeReelVideo.value = d.video
      showDashToast(`✅ 已合成延时大片：${d.video.title}（${d.video.duration_sec}s · ${d.video.file_size_mb}MB）`)
      await fetchDashboard()
    } else {
      showDashToast(`⚠️ ${d.error || '合成失败'}`)
    }
  } catch {
    showDashToast('⚠️ 延时大片合成异常')
  } finally {
    synthesizingReel.value = false
  }
}

async function removeDashReel(vidId: number) {
  try {
    const r = await fetch(`/api/media/video/${vidId}`, { method: 'DELETE' })
    const d = await r.json()
    timelapseVideos.value = d.timelapse_videos || []
    if (activeReelVideo.value?.id === vidId) {
      activeReelVideo.value = timelapseVideos.value[0] || null
    }
    pendingDeleteReelId.value = null
  } catch {}
}

function openDashExtPhotoDialog() {
  dashExtPhotoInput.value?.click()
}

async function handleDashExtPhotos(ev: Event) {
  const input = ev.target as HTMLInputElement
  const files = input.files ? Array.from(input.files) : []
  if (!files.length) return
  importingExt.value = true
  dashToast.value = `📷 正在导入 ${files.length} 张外部照片并自动匹配黑匣子轨迹 GPS 海拔...`
  try {
    const fd = new FormData()
    const mtimes: number[] = []
    for (const f of files) {
      fd.append('files', f)
      mtimes.push(f.lastModified || Date.now())
    }
    fd.append('client_mtimes', JSON.stringify(mtimes))
    if (selectedDay.value !== null) fd.append('trip_day', String(selectedDay.value))
    const r = await fetch('/api/media/import_external', { method: 'POST', body: fd })
    const d = await r.json()
    if (d.ok) {
      showDashToast(`✅ 成功导入 ${d.imported_count} 张相机大片，已自动反填海拔坐标并插入时间轴！`)
      await fetchDashboard()
    } else {
      showDashToast(`⚠️ ${d.error || '导入失败'}`)
    }
  } catch {
    showDashToast('⚠️ 照片导入请求异常')
  } finally {
    importingExt.value = false
    input.value = ''
  }
}

async function submitDashExpense() {
  const amt = Number(dashExpenseForm.amount_cny || 0)
  const rem = Number(dashExpenseForm.remaining_range_km || 0)
  if (amt <= 0 && rem <= 0) {
    showDashToast('请填写消费金额或当前表显剩余续航公里数')
    return
  }
  try {
    const r = await fetch('/api/expenses', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        category: dashExpenseForm.category,
        title: dashExpenseForm.title,
        amount_cny: amt,
        trip_day: selectedDay.value,
        remaining_range_km: rem > 0 ? rem : null,
      }),
    })
    const d = await r.json()
    if (d.ok) {
      if (d.ledger_summary) Object.assign(ledgerSummary, d.ledger_summary)
      dashExpenseForm.title = ''
      dashExpenseForm.amount_cny = ''
      dashExpenseForm.remaining_range_km = ''
      showDashToast('✅ 账目已保存！导出手账 .zip 时将自动打包 CSV 与 Markdown 账单')
      await fetchDashboard()
    }
  } catch {}
}

async function calibrateDashRange() {
  const rem = Number(dashRangeInput.value || 0)
  if (rem <= 0) return
  try {
    const r = await fetch('/api/expenses/range', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ remaining_range_km: rem }),
    })
    const d = await r.json()
    if (d.ok && d.ledger_summary) {
      Object.assign(ledgerSummary, d.ledger_summary)
      showDashToast(`⛽ 已更新表显剩余续航为 ${Math.round(rem)} km`)
    }
  } catch {}
}

async function removeDashExpense(expId: number) {
  try {
    const r = await fetch(`/api/expenses/${expId}`, { method: 'DELETE' })
    const d = await r.json()
    if (d.ledger_summary) Object.assign(ledgerSummary, d.ledger_summary)
    pendingDeleteDashExpId.value = null
  } catch {}
}

const filteredEvents = computed(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  return events.value.filter((ev) => {
    if (typeFilter.value !== 'all' && ev.event_type !== typeFilter.value) return false
    if (!kw) return true
    const blob = `${ev.title} ${ev.summary} ${ev.location_name} ${ev.location_address || ''} ${ev.event_time}`.toLowerCase()
    return blob.includes(kw)
  })
})

const EVENT_TYPE_META: Array<{ key: string; label: string; color: string }> = [
  { key: 'dialogue_moment', label: '💬 畅聊时刻', color: '#2dd4bf' },
  { key: 'maneuver_highlight', label: '🚀 驾驶机动', color: '#fbbf24' },
  { key: 'journal_snap', label: '📸 随手打卡', color: '#38bdf8' },
  { key: 'milestone_pass', label: '🏔️ 地标跨越', color: '#a78bfa' },
  { key: 'route_change', label: '🗺️ 动态改道', color: '#f472b6' },
  { key: 'proactive_care', label: '🔔 领航关怀', color: '#34d399' },
  { key: 'departure', label: '🚗 启程跨天', color: '#94a3b8' },
]

function onKeyDown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (zoomedImage.value) {
      zoomedImage.value = null
    } else {
      emit('close')
    }
  }
}

function updatePlaces(event: Event) {
  const data = (event as CustomEvent).detail
  if (data.trip_id !== activeTripId.value) return
  for (const change of data.changes) {
    const item = events.value.find(ev => ev.id === change.id)
    if (item) Object.assign(item, change)
    if (inspectedEvent.value?.id === change.id) Object.assign(inspectedEvent.value, change)
  }
  if (parking.value && data.spot?.day) {
    const spot = parking.value.spot
    if (spot && spot.lat === data.spot.lat && spot.lng === data.spot.lng) Object.assign(spot, data.spot)
    else parking.value.spot = data.spot
  }
}

onMounted(() => {
  window.addEventListener('trailmate:event-places', updatePlaces)
  window.addEventListener('keydown', onKeyDown)
  void loadTripsIndex()
  void fetchDashboard()
})

onUnmounted(() => {
  window.removeEventListener('trailmate:event-places', updatePlaces)
  window.removeEventListener('keydown', onKeyDown)
})
</script>

<template>
  <section class="dashboard-screen">
    <!-- 顶部看板导航与多旅程/天数筛选栏 -->
    <header class="dash-topbar">
      <div class="dash-left">
        <button class="back-cockpit-btn" @click="emit('close')">← 返回副驾座舱</button>
        <div class="trip-heading">
          <h1>{{ tripMeta.trip_title }}</h1>
          <span class="trip-sub">
            {{ tripMeta.route_mode === 'cruise' ? '自由巡航 · 无固定目的地' : `${tripMeta.origin_name} → ${tripMeta.destination_name}` }}
            ｜ 座驾：{{ tripMeta.vehicle_name }} ｜ 出发：{{ tripMeta.started_date }}
          </span>
        </div>
      </div>

      <div class="dash-filters">
        <select
          v-if="tripsList.length > 1"
          :value="activeTripId"
          class="dash-select"
          @change="switchTripInDashboard(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="t in tripsList" :key="t.trip_id" :value="t.trip_id">
            旅程：{{ t.route_mode === 'cruise' ? '自由巡航' : `${t.origin_name}➔${t.destination_name}` }} ({{ t.trip_title }})
          </option>
        </select>

        <div class="day-chips">
          <button
            class="day-chip"
            :class="{ active: selectedDay === null }"
            @click="selectDayFilter(null)"
          >
            全程总览
          </button>
          <button
            v-for="d in availableDays"
            :key="d"
            class="day-chip"
            :class="{ active: selectedDay === d }"
            @click="selectDayFilter(d)"
          >
            {{ dayLabel(d) }}
          </button>
        </div>

        <input
          ref="dashExtPhotoInput"
          type="file"
          accept="image/*"
          multiple
          style="display: none"
          @change="handleDashExtPhotos"
        />
        <button class="dash-action-btn" :disabled="importingExt" @click="openDashExtPhotoDialog">
          <HudIcon name="camera" :size="14" />
          <span>{{ importingExt ? '导入对齐中...' : '导入相机大片' }}</span>
        </button>
        <button class="dash-action-btn" :disabled="loading" @click="fetchDashboard">
          <HudIcon name="refresh" :size="14" />
          <span>{{ loading ? '同步中...' : '刷新数据' }}</span>
        </button>
        <button class="dash-action-btn primary" @click="downloadFullZip">
          <HudIcon name="download" :size="14" />
          <span>导出手账+账单+GPX (.zip)</span>
        </button>
      </div>
    </header>

    <div v-if="dashToast" class="dash-toast-banner">{{ dashToast }}</div>

    <!-- 6 宫格核心数据总览 KPI -->
    <div class="kpi-grid tabular-nums">
      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="waypoint" :size="13" /> 累计实测足迹</span>
        <div class="kpi-value">{{ kpis.driven_km }} <small>km</small></div>
        <span class="kpi-sub">
          {{ currentPos.temporary_stop ? '临时前往 ' + currentPos.temporary_stop.name : currentPos.cruise_mode ? currentPos.section_name : `距${currentPos.destination_name}剩余 ${Math.round(currentPos.dist_to_dest_km)} km` }}
        </span>
      </div>

      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="mountain" :size="13" /> 海拔巅峰 & 爬升</span>
        <div class="kpi-value cyan">{{ kpis.max_altitude_m || Math.round(currentPos.altitude_m) }} <small>m</small></div>
        <span class="kpi-sub">累计爬升 +{{ kpis.elevation_gain_m }} m ｜ 最低 {{ kpis.min_altitude_m }} m</span>
      </div>

      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="zap" :size="13" /> 行驶均速 / 峰值</span>
        <div class="kpi-value">{{ kpis.avg_moving_speed_kmh }} <small>km/h</small></div>
        <span class="kpi-sub">峰值车速 {{ kpis.max_speed_kmh }} km/h<template v-if="!currentPos.cruise_mode"> ｜ 已过节点 {{ kpis.visited_milestones }}/{{ kpis.total_route_nodes }}</template></span>
      </div>

      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="clock" :size="13" /> 时间轴事件 & 机动</span>
        <div class="kpi-value amber">{{ kpis.total_events }} <small>处</small></div>
        <span class="kpi-sub">含 {{ kpis.maneuver_highlights }} 次超车/过弯/急刹高光</span>
      </div>

      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="message" :size="13" /> 旅伴共创记忆</span>
        <div class="kpi-value">{{ capsules.length }} <small>条手账</small></div>
        <span class="kpi-sub">对话 {{ kpis.user_turns }} 轮 ｜ 编年史 {{ chronicles.length }} 篇 ｜ 共同梗 {{ companionMemories.length }} 个</span>
      </div>

      <div class="kpi-card">
        <span class="kpi-label"><HudIcon name="wallet" :size="13" /> 旅途开销 & 续航</span>
        <div class="kpi-value emerald">¥{{ Math.round(ledgerSummary.total_cny || 0) }}</div>
        <span class="kpi-sub">
          {{
            ledgerSummary.range_status?.configured && ledgerSummary.range_status.live_remaining_range_km > 0
              ? `剩余续航 ${Math.round(ledgerSummary.range_status.live_remaining_range_km)}km`
              : `黑匣子可用 ${archiveStats.disk_free_gb}GB · 底片 ${archiveStats.total_timelapse_count} 张`
          }}
        </span>
      </div>
    </div>

    <!-- 主体双栏工作台：左侧 57% 足迹地图 + 延时胶片墙 ｜ 右侧 43% 事件分布、检索与原话回溯检查器 -->
    <div class="dash-main-grid">
      <div class="dash-col-left">
        <FootprintMapCard
          :track-points="trackPoints"
          :route-nodes="routeNodes"
          :route-geometry="routeGeometry"
          :events="events"
          :current-pos="currentPos"
          :tall="true"
          :key="activeTripId"
          :default-scope="tripMeta.route_mode === 'cruise' ? 'track' : 'route'"
          @select-event="handleMapPinSelected"
        />

        <section v-if="daily && tripMeta.route_mode === 'cruise' && selectedDay === null" class="dash-panel daily-panel">
          <header><strong>最近七天 · {{ daily.simulated ? '仿真' : '实车' }}</strong>
            <span>{{ weekStats.drives }} 段 · {{ weekStats.km.toFixed(1) }} km · {{ minutes(weekStats.seconds) }}</span>
          </header>
          <div class="week-bars tabular-nums">
            <div v-for="day in daily.week" :key="day.day" :title="day.drives + ' 段 · ' + minutes(day.seconds)">
              <b>{{ day.km.toFixed(1) }}</b>
              <i :style="{ height: (day.km ? Math.max(3, day.km / weekStats.max * 46) : 2) + 'px' }"></i>
              <span>{{ day.day.slice(5) }}</span>
            </div>
          </div>
          <template v-if="daily.enabled">
            <header><strong>常去地点 · 近 90 天</strong><span>回访 {{ daily.revisited }} 处{{ daily.departure ? ' · 多在' + daily.departure + '出发' : '' }}</span></header>
            <p v-if="!daily.frequent.length">在三个不同日期停过车的地点会显示在这里。</p>
            <div v-for="(p, index) in daily.frequent" :key="index" class="daily-place">
              <strong>{{ p.name }}</strong>
              <span>{{ p.days }} 天 · {{ p.visits }} 次</span>
              <small>最近 {{ p.last_day }}{{ p.period ? ' · 常在' + p.period + '到访' : '' }}{{ p.activity ? ' · ' + p.activity : '' }}</small>
            </div>
          </template>
        </section>

        <section v-if="drives.length" class="dash-panel drive-log">
          <h3>行驶记录 <small>最近 {{ drives.length }} 段</small></h3>
          <article v-for="drive in drives" :key="drive.id">
            <time>{{ drive.started_at.slice(0, 16) }} – {{ drive.ended_at.slice(11, 16) }}{{ drive.source === 'mock_g318' ? ' · 仿真' : '' }}</time>
            <strong>{{ drive.origin }} → {{ drive.destination }}</strong>
            <span>{{ drive.distance_km.toFixed(1) }} km · {{ minutes(drive.seconds) }}{{ drive.finished ? '' : ' · 进行中' }}</span>
          </article>
        </section>

        <!-- 影像、延时 MP4 大片工坊、旅途账本续航与编年史探索货架 -->
        <div class="dash-panel">
          <div class="dp-head">
            <div class="day-chips">
              <button
                class="day-chip"
                :class="{ active: mediaShelfTab === 'timelapse' }"
                @click="mediaShelfTab = 'timelapse'"
              >
                🎬 延时大片工坊 ({{ timelapseFrames.length }})
              </button>
              <button
                class="day-chip"
                :class="{ active: mediaShelfTab === 'ledger' }"
                @click="mediaShelfTab = 'ledger'"
              >
                💰 账本 & 续航 (¥{{ Math.round(ledgerSummary.total_cny || 0) }})
              </button>
              <button
                class="day-chip"
                :class="{ active: mediaShelfTab === 'capsules' }"
                @click="mediaShelfTab = 'capsules'"
              >
                📸 打卡 & 外部大片 ({{ capsules.length }})
              </button>
              <button
                class="day-chip"
                :class="{ active: mediaShelfTab === 'chronicles' }"
                @click="mediaShelfTab = 'chronicles'"
              >
                📚 跨天编年史 ({{ chronicles.length }})
              </button>
              <button class="day-chip" :class="{ active: mediaShelfTab === 'buddy' }" @click="mediaShelfTab = 'buddy'">
                副驾日记
              </button>
            </div>
          </div>

          <div v-if="mediaShelfTab === 'timelapse'" class="chron-list">
            <div class="dash-studio-box">
              <div class="dp-head">
                <div>
                  <strong class="dp-title">🎬 FFmpeg 一键合成行车延时 MP4（带 OLED 海拔 / 车速 / 地标水印）</strong>
                  <div class="kpi-sub">本地 H.264 硬件兼容编码，直接在线播放或下载 MP4 发朋友圈/抖音</div>
                </div>
                <div class="day-chips">
                  <select v-model.number="dashReelFps" class="dash-select">
                    <option :value="8">8 fps</option>
                    <option :value="12">12 fps</option>
                    <option :value="20">20 fps</option>
                  </select>
                  <button
                    class="dash-action-btn primary"
                    :disabled="synthesizingReel"
                    @click="synthesizeDashTimelapse"
                  >
                    {{ synthesizingReel ? '⏳ 正在合成 MP4...' : '🎬 合成延时大片 (.mp4)' }}
                  </button>
                </div>
              </div>

              <div v-if="activeReelVideo" class="dash-video-wrap">
                <video
                  :key="activeReelVideo.play_url"
                  :src="activeReelVideo.play_url"
                  controls
                  autoplay
                  muted
                  playsinline
                  class="dash-video-player"
                ></video>
                <div class="dp-head tabular-nums">
                  <span class="insp-loc">
                    {{ activeReelVideo.title }} ｜ {{ activeReelVideo.duration_sec }}s ｜ {{ activeReelVideo.file_size_mb }} MB ({{ activeReelVideo.encoder }})
                  </span>
                  <div class="day-chips">
                    <a :href="activeReelVideo.download_url" class="day-chip active" download>⬇️ 下载 MP4</a>
                    <button
                      v-if="pendingDeleteReelId !== activeReelVideo.id"
                      class="day-chip"
                      @click="pendingDeleteReelId = activeReelVideo.id"
                    >
                      🗑️ 删除
                    </button>
                    <template v-else>
                      <button class="day-chip danger-chip" @click="removeDashReel(activeReelVideo.id)">确认删除</button>
                      <button class="day-chip" @click="pendingDeleteReelId = null">取消</button>
                    </template>
                  </div>
                </div>
              </div>
            </div>

            <div class="filmstrip-grid">
              <div v-if="timelapseFrames.length === 0" class="empty-hint">
                当前筛选范围内暂无延时底片，可直接点击上方『🎬 合成延时大片 (.mp4)』即刻抓拍合成样片！
              </div>
              <div v-for="tf in timelapseFrames" :key="tf.id" class="film-card">
                <img
                  :src="tf.image_url"
                  loading="lazy"
                  alt="延时底片"
                  class="film-img"
                  @click="zoomedImage = { url: tf.image_url, title: `Day${tf.trip_day} ${tf.captured_at} @${tf.nearest_place} (${tf.altitude_m}m · ${Math.round(tf.speed_kmh)}km/h)` }"
                />
                <div class="film-meta tabular-nums">
                  <span>{{ tf.captured_at.slice(11, 19) }} · {{ tf.altitude_m }}m</span>
                  <button
                    class="star-mini"
                    :disabled="starredFrameIds.has(tf.id)"
                    @click="starTimelapse(tf)"
                  >
                    {{ starredFrameIds.has(tf.id) ? '已收藏 ✓' : '⭐ 入账' }}
                  </button>
                </div>
                <div class="film-place">{{ tf.nearest_place }}</div>
              </div>
            </div>
          </div>

          <div v-else-if="mediaShelfTab === 'ledger'" class="chron-list">
            <!-- 动态剩余续航与补能防抛锚面板 -->
            <div class="dash-studio-box" :class="{ 'alert-border': ledgerSummary.range_status?.is_alert }">
              <div class="dp-head tabular-nums">
                <div>
                  <strong class="dp-title">
                    ⛽ 车辆动态剩余续航：
                    {{
                      ledgerSummary.range_status?.configured
                        ? `${Math.round(ledgerSummary.range_status.live_remaining_range_km)} km`
                        : '尚未设置（加油后随口告诉副驾或在右侧校准）'
                    }}
                  </strong>
                  <div v-if="ledgerSummary.range_status?.next_supply_km" class="insp-loc">
                    距前方最近补给『{{ ledgerSummary.range_status.next_supply_name }}』约 {{ ledgerSummary.range_status.next_supply_km }} km
                  </div>
                </div>
                <div class="day-chips">
                  <input
                    v-model="dashRangeInput"
                    type="number"
                    min="0"
                    max="2000"
                    class="search-input"
                    style="min-width: 110px; width: 120px"
                    placeholder="表显续航 km"
                  />
                  <button class="day-chip active" @click="calibrateDashRange">⛽ 校准续航</button>
                </div>
              </div>
              <div v-if="ledgerSummary.range_status?.configured" class="dash-range-track">
                <div
                  class="dash-range-fill"
                  :class="{ danger: ledgerSummary.range_status.is_alert }"
                  :style="{ width: `${Math.max(4, ledgerSummary.range_status.range_pct)}%` }"
                ></div>
              </div>
              <div v-if="ledgerSummary.range_status?.low_range_warning" class="dash-range-warn">
                ⚠️ {{ ledgerSummary.range_status.low_range_warning }}
              </div>
            </div>

            <!-- 记账输入与分类占比 -->
            <div class="dash-studio-box">
              <div class="dp-head tabular-nums">
                <strong class="dp-title">
                  💰 累计总支出：¥ {{ Number(ledgerSummary.total_cny || 0).toFixed(1) }}
                  <small style="color: #94a3b8; font-weight: 500">
                    （{{ ledgerSummary.expense_count || 0 }} 笔 · 日均 ¥ {{ ledgerSummary.daily_avg_cny || 0 }}）
                  </small>
                </strong>
                <span class="kpi-sub">语音口令示例：“记一下刚加了320块钱92号油，表显还能跑560公里”</span>
              </div>

              <div class="day-chips">
                <select v-model="dashExpenseForm.category" class="dash-select">
                  <option value="fuel_energy">⛽ 油电补能</option>
                  <option value="lodging">🏨 酒店住宿</option>
                  <option value="food">🍜 餐饮美食</option>
                  <option value="toll">🛣️ 路桥停车</option>
                  <option value="ticket">🎫 门票娱乐</option>
                  <option value="other">🛍️ 其他支出</option>
                </select>
                <input
                  v-model.trim="dashExpenseForm.title"
                  class="search-input"
                  style="min-width: 145px"
                  placeholder="账目摘要（如：加92号油）"
                />
                <input
                  v-model="dashExpenseForm.amount_cny"
                  type="number"
                  min="0"
                  step="0.01"
                  class="search-input"
                  style="min-width: 90px; width: 96px"
                  placeholder="金额 ¥"
                />
                <input
                  v-model="dashExpenseForm.remaining_range_km"
                  type="number"
                  min="0"
                  class="search-input"
                  style="min-width: 100px; width: 108px"
                  placeholder="续航km(选填)"
                />
                <button class="dash-action-btn primary" @click="submitDashExpense">＋ 记入账本</button>
              </div>

              <div v-if="ledgerSummary.by_category?.some((c: any) => c.amount_cny > 0)" class="dash-cat-list">
                <div
                  v-for="cat in ledgerSummary.by_category.filter((c: any) => c.amount_cny > 0)"
                  :key="cat.category"
                  class="dash-cat-row tabular-nums"
                >
                  <span>{{ cat.badge }}</span>
                  <div class="dash-range-track">
                    <div class="dash-range-fill" :style="{ width: `${Math.max(4, cat.pct)}%`, background: cat.color }"></div>
                  </div>
                  <span style="text-align: right">¥{{ cat.amount_cny }} ({{ cat.pct }}%)</span>
                </div>
              </div>

              <div v-if="ledgerSummary.items?.length" class="dash-exp-items">
                <div v-for="it in ledgerSummary.items.slice(0, 12)" :key="it.id" class="de-row">
                  <div class="de-main">
                    <div class="de-top tabular-nums">
                      <span class="de-time">D{{ it.trip_day }}</span>
                      <span class="de-place">{{ it.category_badge }}</span>
                      <strong class="de-title">{{ it.title }}</strong>
                      <span class="de-place">@{{ it.location_name }}</span>
                      <strong v-if="it.amount_cny > 0" style="margin-left: auto; color: #fde68a">¥{{ it.amount_cny }}</strong>
                      <span v-if="it.remaining_range_km > 0" class="de-time">⛽{{ it.remaining_range_km }}km</span>
                      <button
                        v-if="pendingDeleteDashExpId !== it.id"
                        class="star-mini"
                        @click.stop="pendingDeleteDashExpId = it.id"
                      >
                        🗑️
                      </button>
                      <template v-else>
                        <button class="day-chip danger-chip" @click.stop="removeDashExpense(it.id)">确认删</button>
                        <button class="day-chip" @click.stop="pendingDeleteDashExpId = null">取消</button>
                      </template>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div v-else-if="mediaShelfTab === 'capsules'" class="filmstrip-grid">
            <div v-if="capsules.length === 0" class="empty-hint">暂无随手记胶囊记录</div>
            <div v-for="cap in capsules" :key="cap.id" class="film-card">
              <img
                v-if="cap.media && cap.media[0]?.thumb_data_url"
                :src="cap.media[0].thumb_data_url"
                alt="手账照片"
                class="film-img"
                @click="zoomedImage = { url: cap.media[0].thumb_data_url, title: `Day${cap.trip_day} ${cap.nearest_milestone} (${cap.altitude_m}m)：${cap.user_raw_text}` }"
              />
              <div class="film-meta">
                <span>Day{{ cap.trip_day }} · {{ cap.altitude_m }}m</span>
                <strong>{{ cap.nearest_milestone }}</strong>
              </div>
              <div class="film-place">「{{ cap.user_raw_text || cap.ai_reflection }}」</div>
            </div>
          </div>

          <div v-else-if="mediaShelfTab === 'buddy'" class="chron-list">
            <template v-if="companion">
              <article class="chron-box">
                <strong>第 {{ companion.day }} 天 · 我的同行日记</strong>
                <p>{{ companion.diary }}</p>
                <p>{{ companion.wish.done ? '✓ 愿望达成' : '今日心愿' }} · {{ companion.wish.title }}</p>
                <span v-if="companion.wish.evidence.length" class="kpi-sub">
                  时间轴记录 #{{ companion.wish.evidence.join('、#') }}
                </span>
              </article>
              <article v-if="parking" class="chron-box">
                <strong>第 {{ companion.day }} 天 · 行驶与停留</strong>
                <p>行驶 {{ minutes(parking.stats.drive) }} · 停车 {{ minutes(parking.stats.stopped) }}</p>
                <p>停留 {{ parking.stats.visits }} 次 · 有效休息 {{ parking.stats.rests }} 次 · 观景 {{ minutes(parking.stats.scenic) }}</p>
                <p>最长连续驾驶 {{ minutes(parking.stats.longest) }} · 行驶占比 {{ Math.round(parking.stats.drive * 100 / Math.max(1, parking.stats.drive + parking.stats.stopped)) }}%</p>
              </article>
              <article v-if="parking?.spot?.day" class="chron-box">
                <strong>最近停车点 · {{ dayLabel(parking.spot.day) }} · {{ parking.spot.place }}</strong>
                <p v-if="parking.spot.address && !parking.spot.place.includes(parking.spot.address)">{{ parking.spot.address }}</p>
                <button class="dash-action-btn" @click="locateCar">从本机位置找车</button>
                <p v-if="finder">{{ finder }}</p>
                <template v-if="parking.spot.highlight">
                  <p>驻车摄影 · 从 {{ parking.spot.pictures }} 张影像中选出</p>
                  <img :src="`/api/media/timelapse/${parking.spot.highlight}`" alt="驻车精选画面"
                    style="width:100%;max-height:210px;object-fit:contain;cursor:zoom-in"
                    @click="zoomedImage = { url: '/api/media/timelapse/' + parking.spot.highlight, title: parking.spot.place }" />
                </template>
              </article>
              <article class="chron-box">
                <template v-if="companion.postcard">
                  <strong>三日明信片</strong>
                  <p>{{ companion.postcard.line }}</p>
                  <span class="kpi-sub" v-if="companion.postcard.status === 'active'">可说「三日明信片进度」或「放弃三日明信片」</span>
                  <span class="kpi-sub" v-if="companion.postcard.status === 'abandoned'">可说「开始三日明信片」重新收集</span>
                  <p v-if="companion.postcard.evidence.length">时间轴记录 #{{ companion.postcard.evidence.join('、#') }}</p>
                </template>
                <p v-for="r in companion.reflections?.slice(0, 3)" :key="r.topic">有 {{ r.days }} 天聊到了「{{ r.topic }}」</p>
                <strong>旅途成就 · {{ companion.badges.length }}</strong>
                <p v-for="badge in companion.badges" :key="badge.name">{{ badge.name }} · {{ badge.evidence }}</p>
                <p v-if="!companion.badges.length">第一张沿途照片会解锁第一枚徽章。</p>
              </article>
              <article class="chron-box">
                <strong>当前陪伴 · {{ companion.preference }} · 间隔 ×{{ companion.pace }}</strong>
                <p>{{ companion.radio ? '电台已开启，可说「关闭电台」' : '说「打开公路电台」收听沿途短讯' }}</p>
                <p>{{ companion.game ? '游戏进行中，可说「换一题」或「结束游戏」' : '说「玩个游戏」开始二选一，或说「旅行关键词」' }}</p>
                <p>可说「少说一点」「多聊一点」或「恢复默认频率」。</p>
              </article>
            </template>
            <div v-else class="empty-hint">正在等旅伴同步日记</div>
          </div>
          <div v-else class="chron-list">
            <div v-if="chronicles.length === 0" class="empty-hint">首日行程进行中，次日自动结算《Day N 编年史》</div>
            <div v-for="ch in chronicles" :key="ch.trip_day" class="chron-box">
              <strong>{{ dayLabel(ch.trip_day) }} · {{ ch.route_span }} · 最高 {{ ch.max_altitude_m }}m</strong>
              <p>{{ ch.summary_text }}</p>
            </div>
          </div>
        </div>
      </div>

      <!-- 右栏：事件分类统计、全文检索与逐字原话检查器 -->
      <div class="dash-col-right">
        <div class="dash-panel full-h">
          <div class="dp-head">
            <strong class="dp-title">⏱️ 事件时间轴深度检索与时刻回放</strong>
            <input
              v-model="searchKeyword"
              type="text"
              class="search-input"
              placeholder="🔍 搜索地名、超车、对话内容..."
            />
          </div>

          <!-- 事件类型统计过滤胶囊 -->
          <div class="type-bars">
            <button
              class="type-chip"
              :class="{ active: typeFilter === 'all' }"
              @click="typeFilter = 'all'"
            >
              全部 {{ events.length }}
            </button>
            <button
              v-for="tm in EVENT_TYPE_META"
              :key="tm.key"
              class="type-chip"
              :class="{ active: typeFilter === tm.key }"
              @click="typeFilter = tm.key"
            >
              <span class="t-dot" :style="{ background: tm.color }"></span>
              {{ tm.label }} ({{ eventBreakdown[tm.key] || 0 }})
            </button>
          </div>

          <!-- 选中事件深度检查器 (点击地图图钉或下方列表自动呈现) -->
          <div v-if="inspectedEvent" class="inspector-card">
            <div class="insp-top">
              <div>
                <span class="insp-badge">{{ dayLabel(inspectedEvent.trip_day) }} · {{ (inspectedEvent.event_time || '').slice(11, 19) }}</span>
                <strong class="insp-title">{{ inspectedEvent.title }}</strong>
              </div>
              <button class="day-chip" @click="inspectedEvent = null">收起详情 ✕</button>
            </div>
            <div class="insp-loc tabular-nums">
              📍 {{ inspectedEvent.location_name }} ｜ 海拔 {{ inspectedEvent.altitude_m }}m ｜ 车速 {{ Math.round(inspectedEvent.speed_kmh || 0) }}km/h
              <div v-if="inspectedEvent.location_address && !inspectedEvent.location_name.includes(inspectedEvent.location_address)">{{ inspectedEvent.location_address }}</div>
            </div>
            <img
              v-if="inspectedPhotoUrl"
              :src="inspectedPhotoUrl"
              alt="当刻存档高清画面"
              class="insp-photo"
              @click="zoomedImage = { url: inspectedPhotoUrl, title: `${inspectedEvent.title} (@${inspectedEvent.location_name})` }"
            />
            <div class="insp-summary">{{ inspectedEvent.summary }}</div>
            <div v-if="inspectedVerbatim.length > 0" class="insp-dialogue">
              <div class="id-title">📜 当刻逐字原始对话回放：</div>
              <div v-for="(vt, idx) in inspectedVerbatim" :key="idx" class="id-line" :class="vt.role">
                <strong>{{ vt.role === 'user' ? '主驾' : '副驾' }} [{{ vt.created_at.slice(11, 19) }}]：</strong>
                <span>{{ vt.spoken_text }}</span>
              </div>
            </div>
          </div>

          <!-- 事件列表流 -->
          <div class="dash-event-list">
            <div v-if="filteredEvents.length === 0" class="empty-hint">未匹配到对应事件记录</div>
            <div
              v-for="ev in filteredEvents"
              :key="ev.id"
              class="de-row"
              :class="{ selected: inspectedEvent?.id === ev.id }"
              @click="inspectEventItem(ev)"
            >
              <img
                v-if="ev.thumb_data_url || ev.photo_url"
                :src="ev.thumb_data_url || ev.photo_url"
                alt="缩略图"
                class="de-thumb"
              />
              <div class="de-main">
                <div class="de-top">
                  <span class="de-time tabular-nums">{{ dayLabel(ev.trip_day) }} {{ (ev.event_time || '').slice(11, 16) }}</span>
                  <strong class="de-title">{{ ev.title }}</strong>
                  <span class="de-place">@{{ ev.location_name }} · {{ ev.altitude_m }}m</span>
                </div>
                <div class="de-sum">{{ ev.summary }}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 非阻塞式高清图片灯箱层 (点击背景或关闭按钮即收起，绝非浏览器原生阻塞弹窗) -->
    <div v-if="zoomedImage" class="dash-lightbox" @click="zoomedImage = null">
      <div class="dlb-box" @click.stop>
        <div class="dlb-bar">
          <span>{{ zoomedImage.title }}</span>
          <button class="day-chip" @click="zoomedImage = null">关闭 ✕</button>
        </div>
        <img :src="zoomedImage.url" alt="原图查看" class="dlb-img" />
      </div>
    </div>
  </section>
</template>

<style scoped>
.daily-panel { padding: 16px; flex-shrink: 0; }
.daily-panel header, .daily-place { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 5px 12px; }
.daily-panel header { color: #e5edf7; font-size: 16px; }
.daily-panel header span, .daily-place span { color: #83dccd; font-size: 14px; }
.daily-panel p, .daily-place small { color: #a8b3c6; font-size: 13px; }
.daily-place { border-top: 1px solid #29303c; margin-top: 10px; padding-top: 10px; }
.daily-place small { width: 100%; }
.week-bars { display: grid; grid-template-columns: repeat(7, 1fr); align-items: end; gap: 3px; margin: 14px 0; }
.week-bars div { display: grid; justify-items: center; gap: 5px; font-size: 12px; color: #a8b3c6; }
.week-bars b { color: #d3e8ed; }
.week-bars i { width: 58%; background: #368f84; border-radius: 4px 4px 1px 1px; }
.week-bars div:last-child i { background: #5eead4; }
.drive-log { max-height: 280px; overflow-y: auto; padding: 16px; flex-shrink: 0; }
.drive-log h3 { margin: 0 0 10px; font-size: 16px; }
.drive-log article { display: grid; grid-template-columns: 1fr auto; gap: 5px 12px; padding: 12px 0; border-top: 1px solid #29303c; }
.drive-log time, .drive-log small { color: #a8b3c6; font-size: 13px; grid-column: 1 / -1; }
.drive-log strong { font-size: 15px; color: #ebf3ff; overflow-wrap: anywhere; }
.drive-log article span { color: #5eead4; font-size: 14px; }

.dashboard-screen {
  width: 100%;
  height: 100vh;
  height: 100dvh;
  background: var(--bg-obsidian);
  display: flex;
  flex-direction: column;
  padding: 12px 18px;
  gap: 11px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

.dash-topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 15px;
  padding: 10px 14px;
  flex-shrink: 0;
}

.dash-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.back-cockpit-btn {
  background: rgba(45, 212, 191, 0.16);
  color: #99f6e4;
  border: 1px solid rgba(45, 212, 191, 0.5);
  border-radius: 10px;
  padding: 8px 14px;
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
}

.back-cockpit-btn:hover {
  background: rgba(45, 212, 191, 0.28);
  color: #ffffff;
}

.trip-heading h1 {
  font-size: 16px;
  font-weight: 800;
  color: #f8fafc;
}

.trip-sub {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.dash-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dash-select {
  background: rgba(9, 13, 22, 0.92);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.3);
  border-radius: 9px;
  padding: 6px 10px;
  font-size: 12px;
  outline: none;
}

.day-chips {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.day-chip {
  background: rgba(15, 23, 42, 0.88);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 8px;
  padding: 5px 11px;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}

.day-chip.active {
  background: rgba(45, 212, 191, 0.2);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.55);
}

.dash-action-btn {
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.dash-action-btn.primary {
  background: rgba(56, 189, 248, 0.16);
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.45);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 10px;
  flex-shrink: 0;
}

.kpi-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 14px;
  padding: 10px 13px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.kpi-label {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.kpi-value {
  font-size: 24px;
  font-weight: 800;
  color: #f8fafc;
}

.kpi-value.cyan {
  color: #5eead4;
}

.kpi-value.amber {
  color: #fde68a;
}

.kpi-value.emerald {
  color: #6ee7b7;
}

.kpi-value small {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.kpi-sub {
  font-size: 10.8px;
  color: #94a3b8;
}

.dash-main-grid {
  display: grid;
  grid-template-columns: 57fr 43fr;
  gap: 12px;
  flex: 1;
  min-height: 0;
}

.dash-col-left,
.dash-col-right {
  display: flex;
  flex-direction: column;
  gap: 11px;
  min-width: 0;
}

.dash-panel {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.dash-panel.full-h {
  flex: 1;
  min-height: 520px;
}

.dp-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dp-title {
  font-size: 13.5px;
  color: #f8fafc;
}

.search-input {
  background: rgba(9, 13, 22, 0.92);
  color: #f1f5f9;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 8px;
  padding: 5px 10px;
  font-size: 12px;
  min-width: 210px;
  outline: none;
}

.search-input:focus {
  border-color: #2dd4bf;
}

.type-bars {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.type-chip {
  background: rgba(15, 23, 42, 0.85);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 99px;
  padding: 3px 9px;
  font-size: 11px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 5px;
}

.type-chip.active {
  background: rgba(45, 212, 191, 0.2);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.55);
}

.t-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.inspector-card {
  background: rgba(9, 14, 26, 0.94);
  border: 1px solid rgba(251, 191, 36, 0.45);
  border-radius: 12px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.insp-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.insp-badge {
  font-size: 11px;
  color: #5eead4;
  margin-right: 8px;
  font-weight: 700;
}

.insp-title {
  font-size: 13.5px;
  color: #fde68a;
}

.insp-loc {
  font-size: 11px;
  color: #7dd3fc;
}

.insp-photo {
  width: 100%;
  max-height: 190px;
  object-fit: cover;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.24);
  cursor: zoom-in;
}

.insp-summary {
  font-size: 12px;
  color: #e2e8f0;
  line-height: 1.45;
}

.insp-dialogue {
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  padding-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.id-title {
  font-size: 11px;
  font-weight: 700;
  color: #fcd34d;
}

.id-line {
  font-size: 11.5px;
  color: #cbd5e1;
  line-height: 1.4;
}

.id-line.user strong {
  color: #38bdf8;
}

.id-line.assistant strong {
  color: #5eead4;
}

.dash-event-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 520px;
  overflow-y: auto;
}

.de-row {
  display: flex;
  gap: 9px;
  align-items: flex-start;
  background: var(--bg-panel-elevated);
  border: 1px solid transparent;
  border-left: 3px solid #2dd4bf;
  border-radius: 9px;
  padding: 7px 10px;
  cursor: pointer;
}

.de-row:hover,
.de-row.selected {
  border-color: rgba(251, 191, 36, 0.55);
  background: rgba(20, 30, 48, 0.95);
}

.de-thumb {
  width: 74px;
  height: 44px;
  object-fit: cover;
  border-radius: 5px;
  flex-shrink: 0;
}

.de-main {
  flex: 1;
  min-width: 0;
}

.de-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.de-time {
  font-size: 11px;
  font-weight: 700;
  color: #5eead4;
}

.de-title {
  font-size: 12px;
  color: #f8fafc;
}

.de-place {
  font-size: 10.5px;
  color: #7dd3fc;
}

.de-sum {
  font-size: 11.5px;
  color: #94a3b8;
  margin-top: 2px;
  line-height: 1.38;
}

.filmstrip-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  max-height: 290px;
  overflow-y: auto;
}

.film-card {
  background: var(--bg-panel-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: 9px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.film-img {
  width: 100%;
  height: 96px;
  object-fit: cover;
  cursor: zoom-in;
}

.film-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 7px 2px;
  font-size: 10.5px;
  color: #cbd5e1;
}

.film-place {
  padding: 0 7px 5px;
  font-size: 10.5px;
  color: #94a3b8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.star-mini {
  background: rgba(251, 191, 36, 0.14);
  color: #fde68a;
  border: 1px solid rgba(251, 191, 36, 0.4);
  border-radius: 5px;
  padding: 1px 6px;
  font-size: 10px;
  cursor: pointer;
}

.chron-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.chron-box {
  background: rgba(251, 191, 36, 0.08);
  border-left: 3px solid #fbbf24;
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 12px;
  color: #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.chron-box strong {
  color: #fde68a;
}

.empty-hint {
  grid-column: 1 / -1;
  font-size: 12px;
  color: var(--text-secondary);
  padding: 12px 4px;
}

.dash-toast-banner {
  background: rgba(16, 185, 129, 0.16);
  border: 1px solid rgba(52, 211, 153, 0.48);
  color: #a7f3d0;
  border-radius: 11px;
  padding: 8px 14px;
  font-size: 12.5px;
  font-weight: 700;
  flex-shrink: 0;
}

.dash-studio-box {
  background: var(--bg-panel-elevated);
  border: 1px solid rgba(56, 189, 248, 0.25);
  border-radius: 12px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dash-studio-box.alert-border {
  border-color: rgba(248, 113, 113, 0.68);
  background: rgba(69, 10, 10, 0.34);
}

.dash-video-wrap {
  background: rgba(6, 9, 17, 0.94);
  border: 1px solid rgba(45, 212, 191, 0.36);
  border-radius: 10px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.dash-video-player {
  width: 100%;
  max-height: 270px;
  border-radius: 8px;
  background: #000;
}

.danger-chip {
  color: #fecaca !important;
  border-color: #f87171 !important;
  background: rgba(185, 28, 28, 0.35) !important;
}

.dash-range-track {
  width: 100%;
  height: 8px;
  background: rgba(15, 23, 42, 0.92);
  border-radius: 99px;
  overflow: hidden;
}

.dash-range-fill {
  height: 100%;
  background: linear-gradient(90deg, #22d3ee, #34d399);
  border-radius: 99px;
}

.dash-range-fill.danger {
  background: linear-gradient(90deg, #ef4444, #f59e0b);
}

.dash-range-warn {
  font-size: 12px;
  color: #fecaca;
  font-weight: 700;
}

.dash-cat-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dash-cat-row {
  display: grid;
  grid-template-columns: 98px 1fr 120px;
  align-items: center;
  gap: 9px;
  font-size: 11.5px;
  color: #e2e8f0;
}

.dash-exp-items {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 210px;
  overflow-y: auto;
}

.dash-lightbox {
  position: fixed;
  inset: 0;
  background: rgba(4, 6, 12, 0.88);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 40;
  padding: 24px;
}

.dlb-box {
  max-width: 1040px;
  width: 100%;
  background: #0b101b;
  border: 1px solid rgba(45, 212, 191, 0.5);
  border-radius: 14px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dlb-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  color: #99f6e4;
}

.dlb-img {
  width: 100%;
  max-height: 76dvh;
  object-fit: contain;
  border-radius: 9px;
}

@media (max-width: 1100px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .dash-main-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 680px) {
  .dashboard-screen {
    padding: 10px 10px calc(16px + env(safe-area-inset-bottom));
    gap: 10px;
  }
  .dash-topbar {
    padding: 10px 12px;
    gap: 8px;
  }
  .dash-left {
    gap: 8px;
    width: 100%;
  }
  .trip-heading h1 {
    font-size: 15px;
  }
  .dash-filters {
    width: 100%;
    gap: 6px;
  }
  .dash-filters .dash-select {
    width: 100%;
  }
  .dash-select {
    padding: 7px 9px;
    font-size: 13px;
  }
  .day-chip {
    padding: 6px 10px;
    font-size: 12px;
  }
  .dash-action-btn {
    padding: 7px 10px;
    font-size: 12px;
  }
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .kpi-card {
    padding: 10px 11px;
  }
  .kpi-value {
    font-size: 21px;
  }
  .dash-panel {
    padding: 10px 10px;
    border-radius: 14px;
  }
  .dash-panel.full-h {
    min-height: 0;
  }
  .dash-event-list {
    max-height: none;
  }
  .search-input {
    min-width: 0;
    width: 100%;
    font-size: 16px;
    padding: 8px 10px;
  }
  .dp-head .day-chips {
    width: 100%;
  }
  .dp-head .day-chips .search-input {
    flex: 1 1 140px;
    width: auto;
  }
  .filmstrip-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    max-height: none;
  }
  .film-img {
    height: 104px;
  }
  .dash-cat-row {
    grid-template-columns: 74px 1fr 96px;
    gap: 6px;
    font-size: 11px;
  }
  .dash-studio-box {
    padding: 10px;
  }
  .dash-video-player {
    max-height: 200px;
  }
  .insp-top {
    flex-wrap: wrap;
  }
  .insp-photo {
    max-height: 230px;
  }
  .de-row {
    padding: 8px 8px;
  }
  .de-thumb {
    width: 64px;
    height: 42px;
  }
  .de-top {
    gap: 4px 6px;
  }
  .dash-lightbox {
    padding: 12px;
  }
  .dlb-box {
    padding: 10px;
  }
  .dlb-bar {
    gap: 8px;
    font-size: 12px;
  }
  .dlb-bar span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .dlb-img {
    max-height: 70dvh;
  }
}
</style>
