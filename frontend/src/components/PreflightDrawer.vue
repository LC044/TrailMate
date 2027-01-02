<script setup lang="ts">
import ShutdownButton from './ShutdownButton.vue'
import LlmUsage from './LlmUsage.vue'
/**
 * 车规级双栏「系统设置中心」模态面板 (PreflightDrawer)：
 * - 左侧清晰分为 5 大分类：旅程与路线 / 偏好与攻略 / 黑匣子存储 / 大模型路由 / 系统发车自检；
 * - 严格遵守 AGENTS.md 零阻塞弹窗、OLED 深色防眩光与 100% 本地矢量图标规范。
 */
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import HudIcon, { stripEmoji, type HudIconName } from './HudIcon.vue'
import type { PreflightReport } from '../composables/useTrailMateWs'

interface ProviderTemplate {
  id: string
  label: string
  base_url: string
  recommended_chat_model: string
  recommended_unified_model: string
  recommended_cheap_model: string
  supports_vision_default: boolean
  hint: string
}

interface SlotTestResult {
  testing: boolean
  ok?: boolean
  text: string
}

interface LlmConnectionItem {
  id: string
  name: string
  provider_label: string
  base_url: string
  default_model: string
  models: string[]
  is_local: boolean
  has_api_key: boolean
  api_key_masked: string
  supports_vision: boolean
  enable_tools: boolean
}

type SectionId = 'trip' | 'persona' | 'models' | 'engines' | 'vocab' | 'archive' | 'preflight'

const props = defineProps<{
  temporaryName?: string
  report: PreflightReport | null
  gpsMode: 'real' | 'simulation' | 'auto'
  initialTab?: 'trip' | 'vocab' | 'models' | 'engines' | 'preflight'
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'tripUpdated'): void
}>()

const activeSection = ref<SectionId>(props.initialTab || 'trip')
const copiedKey = ref<string>('')
const testNote = ref<string>('')
const announcing = ref<boolean>(false)

const NAV_ITEMS = computed<
  Array<{ id: SectionId; icon: HudIconName; title: string; sub: string; badge?: string; badgeWarn?: boolean }>
>(() => {
  const pf = props.report
  return [
    { id: 'trip', icon: 'waypoint', title: '旅程与路线', sub: '多档案 · 路线模板 · 离线补给' },
    { id: 'persona', icon: 'book', title: '偏好与攻略', sub: '搭话频率 · 路书知识库' },
    {
      id: 'models',
      icon: 'sliders',
      title: '大模型与连接',
      sub: '用量统计 · 连接池 · 场景分配',
      badge: connections.value.length > 0 ? `${connections.value.length}` : undefined,
    },
    { id: 'engines', icon: 'radio', title: '语音与地图引擎', sub: 'TTS / ASR · 地图与天气' },
    { id: 'vocab', icon: 'mic', title: '语音词库', sub: '识别热词 · 错词纠正 · 读音' },
    { id: 'archive', icon: 'film', title: '黑匣子存储', sub: '轨迹延时 · 发车初始化' },
    {
      id: 'preflight',
      icon: 'shield',
      title: '发车自检',
      sub: '定位模式 · 模块连通',
      badge: pf ? `${pf.ready_count}/${pf.total_count}` : undefined,
      badgeWarn: pf ? !pf.all_ready : false,
    },
  ]
})

const isTripGroupSection = computed(() =>
  ['trip', 'persona', 'archive'].includes(activeSection.value),
)

const currentSectionMeta = computed(
  () => NAV_ITEMS.value.find((x) => x.id === activeSection.value) || NAV_ITEMS.value[0],
)

// ==================== 旅程规划、攻略导入 & 黑匣子存储状态 ====================
interface TripListEntry {
  trip_id: string
  trip_title: string
  origin_name: string
  destination_name: string
  current_day: number
  started_date: string
  vehicle_name: string
  route_mode?: string
}

interface RouteTemplateItem {
  id: string
  label: string
  origin: string
  destination: string
}

const tripsList = ref<TripListEntry[]>([])
const routeTemplates = ref<RouteTemplateItem[]>([])
const activeTripId = ref<string>('')
const savingTrip = ref<boolean>(false)
const tripBanner = ref<{ ok: boolean; msg: string } | null>(null)
const showCreateTripForm = ref<boolean>(false)
const confirmResetStep = ref<boolean>(false)
const resettingTrip = ref<boolean>(false)

const newTripForm = reactive({
  trip_title: '',
  origin_name: '',
  destination_name: '',
  vehicle_name: '我的自驾座驾',
  template_id: '',
  route_mode: 'cruise' as 'route' | 'cruise',
})

function setTripFormCruise(cruise: boolean) {
  if (cruise) {
    tripForm.route_mode = 'cruise'
    tripForm.destination_name = '自由巡航'
    if (!tripForm.origin_name) tripForm.origin_name = '当前位置'
    if (!tripForm.route_summary) tripForm.route_summary = '无固定目的地，随性自由巡航'
  } else if (tripForm.route_mode === 'cruise') {
    tripForm.route_mode = 'custom'
    tripForm.destination_name = ''
    tripForm.route_summary = ''
  }
}

const tripForm = reactive({
  trip_id: '',
  trip_title: '日常驾驶',
  origin_name: '当前位置',
  destination_name: '自由巡航',
  vehicle_name: '我的自驾座驾',
  started_date: '',
  current_day: 1,
  auto_day_rollover: true,
  route_mode: 'cruise',
  route_summary: '',
  proactivity_level: 'standard_buddy' as 'quiet_guard' | 'standard_buddy' | 'lively_bestie',
  enable_vision_scout: true,
  custom_persona_prompt: '',
  custom_guide_doc: '',
  archive_dir: '',
  timelapse_interval_sec: 20,
  timelapse_min_free_gb: 2.0,
  timelapse_skip_dark: true,
  timelapse_camera_mode: 'front' as 'front' | 'cycle_all',
  gps_dense_interval_sec: 2.5,
})

const prefetchingCorridor = ref<boolean>(false)
const corridorPoiStats = reactive({
  total_pois: 0,
  amap_online_pois: 0,
})

// ==================== 副驾名字与对主驾的称呼（全局档案 · 修改后热生效） ====================
const companionForm = reactive({
  assistant_name: '',
  driver_address: '',
  driver_address_mode: 'rare' as 'rare' | 'often',
  assistant_self_ref: 'auto' as 'auto' | 'first_person' | 'name' | 'third_person',
})
const companionIdentity = reactive({
  assistant_name: '小豆',
  custom_assistant_name: '',
  driver_address: '',
  custom_driver_address: '',
  driver_address_mode: 'rare' as 'rare' | 'often',
  assistant_self_ref: 'first_person',
  assistant_self_ref_mode: 'auto',
  moss_mode: false,
  display_name: '小豆',
  wake_words: [] as string[],
})
const savingCompanion = ref<boolean>(false)
const companionBanner = ref<{ ok: boolean; msg: string } | null>(null)
let companionBannerTimer = 0

const companionNamePresets = ['小豆', '小满', '阿藏', 'Luna']
const companionAddressPresets = ['老周', '车主', '哥', '老板']
const companionSelfRefOptions: Array<{ id: 'auto' | 'first_person' | 'name' | 'third_person'; label: string }> = [
  { id: 'auto', label: '跟随人设' },
  { id: 'first_person', label: '用“我”' },
  { id: 'name', label: '用名字' },
  { id: 'third_person', label: '第三人称' },
]

const companionPreview = computed(() => {
  const name = companionIdentity.moss_mode
    ? 'MOSS'
    : (companionForm.assistant_name || '').trim() || '小豆'
  const addr = (companionForm.driver_address || '').trim()
  return addr
    ? `${name}：${addr}，前面就是折多山垭口啦，慢点开～`
    : `${name}：前面就是折多山垭口啦，慢点开～`
})

function applyCompanionPayload(data: any) {
  if (data?.profile) {
    companionForm.assistant_name = data.profile.assistant_name || ''
    companionForm.driver_address = data.profile.driver_address || ''
    companionForm.driver_address_mode = data.profile.driver_address_mode === 'often' ? 'often' : 'rare'
    const sr = data.profile.assistant_self_ref
    companionForm.assistant_self_ref = ['auto', 'first_person', 'name', 'third_person'].includes(sr) ? sr : 'auto'
  }
  if (data?.companion_identity) Object.assign(companionIdentity, data.companion_identity)
}

function showCompanionBanner(ok: boolean, msg: string) {
  companionBanner.value = { ok, msg }
  if (companionBannerTimer) clearTimeout(companionBannerTimer)
  companionBannerTimer = window.setTimeout(
    () => {
      companionBanner.value = null
    },
    ok ? 4200 : 8000,
  )
}

async function fetchCompanionProfile() {
  try {
    const res = await fetch('/api/companion/profile')
    const ct = res.headers.get('content-type') || ''
    if (res.ok && ct.includes('application/json')) applyCompanionPayload(await res.json())
  } catch {}
}

async function saveCompanionProfile(silent = false): Promise<boolean> {
  savingCompanion.value = true
  if (!silent) companionBanner.value = null
  try {
    const res = await fetch('/api/companion/profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...companionForm }),
    })
    const ct = res.headers.get('content-type') || ''
    if (!ct.includes('application/json')) {
      showCompanionBanner(false, '后端服务尚未加载身份设置接口（可能仍运行着改动前的旧进程），请重启后端服务后再试')
      return false
    }
    const data = await res.json()
    if (data.ok) {
      applyCompanionPayload(data)
      if (!silent) {
        const idn = data.companion_identity || companionIdentity
        const addrPart = idn.custom_driver_address ? ` · 称呼你「${idn.custom_driver_address}」` : ''
        const wakePart = idn.wake_words && idn.wake_words.length ? ` · 唤醒词「${idn.wake_words[0]}」` : ''
        showCompanionBanner(true, `已热生效：副驾名「${idn.assistant_name}」${addrPart}${wakePart}，无需重启`)
      }
      emit('tripUpdated')
      return true
    }
    showCompanionBanner(
      false,
      data.message || (data.errors || []).join('；') || '保存失败：助手名需 2~8 个字，称呼 1~6 个字',
    )
    return false
  } catch {
    showCompanionBanner(false, '身份设置保存请求异常')
    return false
  } finally {
    savingCompanion.value = false
  }
}

const archiveInfo = reactive({
  effective_archive_dir: 'data/trips',
  disk_free_gb: 0,
  disk_total_gb: 0,
  today_gps_points: 0,
  total_gps_points: 0,
  today_timelapse_count: 0,
  total_timelapse_count: 0,
  skipped_dark_frames: 0,
  evicted_quota_frames: 0,
})

function applyTripProfilePayload(data: any) {
  if (Array.isArray(data.trips)) tripsList.value = data.trips
  if (data.active_trip_id) activeTripId.value = data.active_trip_id
  if (data.archive_stats) Object.assign(archiveInfo, data.archive_stats)
  const p = data.active_profile
  if (!p) return
  activeTripId.value = p.trip_id || activeTripId.value
  tripForm.trip_id = p.trip_id || ''
  tripForm.trip_title = p.trip_title || ''
  tripForm.origin_name = p.origin_name || ''
  tripForm.destination_name = p.destination_name || ''
  tripForm.vehicle_name = p.vehicle_name || ''
  tripForm.started_date = p.started_date || ''
  tripForm.current_day = Number(p.current_day || 1)
  tripForm.auto_day_rollover = Boolean(p.auto_day_rollover)
  tripForm.route_mode = p.route_mode || 'custom'
  tripForm.route_summary = p.route_summary || ''
  tripForm.proactivity_level = p.proactivity_level || 'standard_buddy'
  tripForm.enable_vision_scout = p.enable_vision_scout !== false
  tripForm.custom_persona_prompt = p.custom_persona_prompt || ''
  tripForm.custom_guide_doc = p.custom_guide_doc || ''
  tripForm.archive_dir = p.archive_dir || ''
  tripForm.timelapse_interval_sec = Number(p.timelapse_interval_sec ?? 20)
  tripForm.timelapse_min_free_gb = Number(p.timelapse_min_free_gb ?? 2.0)
  tripForm.timelapse_skip_dark = p.timelapse_skip_dark !== false
  tripForm.timelapse_camera_mode = p.timelapse_camera_mode === 'cycle_all' ? 'cycle_all' : 'front'
  tripForm.gps_dense_interval_sec = Number(p.gps_dense_interval_sec ?? 2.5)
  if (p.corridor_pois) {
    corridorPoiStats.total_pois = Number(p.corridor_pois.total_pois || 0)
    corridorPoiStats.amap_online_pois = Number(p.corridor_pois.amap_online_pois || 0)
  }
  if (Array.isArray(p.templates)) routeTemplates.value = p.templates
}

async function prefetchRouteCorridorPack() {
  prefetchingCorridor.value = true
  tripBanner.value = null
  try {
    const res = await fetch('/api/trips/prefetch_corridor', { method: 'POST' })
    const data = await res.json()
    if (data.ok) {
      applyTripProfilePayload(data)
      const onlineTag =
        data.amap_online_pois > 0
          ? `含高德实测站点 ${data.amap_online_pois} 处 + ${data.weather_cities_cached || 0} 城天气`
          : `已生成沿途离线市县补给底座，缓存 ${data.weather_cities_cached || 0} 城天气`
      tripBanner.value = {
        ok: true,
        msg: `已缓存离线补给包：共 ${data.total_pois} 处油站/快充/医院（${onlineTag}）`,
      }
      emit('tripUpdated')
    }
  } catch {
    tripBanner.value = { ok: false, msg: '沿途补给包预缓存请求异常' }
  } finally {
    prefetchingCorridor.value = false
  }
}

async function fetchTripsData() {
  try {
    const res = await fetch('/api/trips')
    if (res.ok) {
      const data = await res.json()
      applyTripProfilePayload(data)
    }
  } catch {}
}

async function saveTripProfile() {
  savingTrip.value = true
  tripBanner.value = null
  try {
    const res = await fetch('/api/trips/profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...tripForm }),
    })
    const data = await res.json()
    if (data.ok) {
      applyTripProfilePayload(data)
      const companionOk = await saveCompanionProfile(true)
      if (companionOk) {
        tripBanner.value = {
          ok: true,
          msg: `旅程档案、攻略偏好与黑匣子配置已保存生效 · 副驾名「${companionIdentity.assistant_name}」同步热生效`,
        }
      } else {
        tripBanner.value = {
          ok: false,
          msg: '旅程档案已保存，但副驾名字/称呼未通过校验，请到「偏好与攻略」页查看原因',
        }
      }
      emit('tripUpdated')
      setTimeout(() => {
        if (tripBanner.value?.ok) tripBanner.value = null
      }, 3600)
    } else {
      tripBanner.value = { ok: false, msg: '保存失败，请检查输入参数' }
    }
  } catch {
    tripBanner.value = { ok: false, msg: '保存请求异常' }
  } finally {
    savingTrip.value = false
  }
}

async function switchActiveTrip(tid: string) {
  if (!tid || tid === activeTripId.value) return
  try {
    const res = await fetch('/api/trips/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_id: tid }),
    })
    const data = await res.json()
    if (data.ok) {
      applyTripProfilePayload(data)
      await fetchTripsData()
      tripBanner.value = { ok: true, msg: `已切换至旅程「${data.active_profile?.trip_title}」` }
      emit('tripUpdated')
    }
  } catch {}
}

const temporaryInput = ref('')
const settingStop = ref(false)
async function setTemporary(name: string) {
  if (settingStop.value) return
  settingStop.value = true
  const trip = activeTripId.value
  try {
    const response = await fetch('/api/trips/temporary', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trip_id: trip, name }),
    })
    const data = await response.json()
    if (activeTripId.value !== trip) return
    tripBanner.value = { ok: data.ok, msg: data.message }
    if (data.ok) temporaryInput.value = ''
  } catch {
    tripBanner.value = { ok: false, msg: '暂时无法更新临时目的地' }
  } finally {
    settingStop.value = false
  }
}

async function submitCreateTrip() {
  const isCruise = newTripForm.route_mode === 'cruise'
  if (!isCruise && (!newTripForm.origin_name || !newTripForm.destination_name)) {
    tripBanner.value = { ok: false, msg: '请填写起点和终点，或选择自由巡航' }
    return
  }
  const payload = {
    trip_title:
      newTripForm.trip_title ||
      (isCruise ? '自由巡航' : `${newTripForm.origin_name}自驾至${newTripForm.destination_name}`),
    origin_name: newTripForm.origin_name,
    destination_name: isCruise ? '自由巡航' : newTripForm.destination_name,
    vehicle_name: newTripForm.vehicle_name,
    template_id: isCruise ? '' : newTripForm.template_id,
    route_mode: isCruise ? 'cruise' : '',
  }
  try {
    const res = await fetch('/api/trips/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data = await res.json()
    if (data.ok) {
      showCreateTripForm.value = false
      newTripForm.trip_title = ''
      newTripForm.route_mode = 'cruise'
      newTripForm.origin_name = newTripForm.destination_name = ''
      applyTripProfilePayload(data)
      await fetchTripsData()
      tripBanner.value = {
        ok: true,
        msg: isCruise
          ? `已创建并激活自由巡航「${data.active_profile?.trip_title}」，没有目的地，随意开`
          : `已创建并激活新旅程「${data.active_profile?.trip_title}」`,
      }
      emit('tripUpdated')
    }
  } catch {}
}

async function applyRouteTemplate(templateId: string) {
  try {
    const res = await fetch('/api/trips/template', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ template_id: templateId }),
    })
    const data = await res.json()
    if (data.ok) {
      await fetchTripsData()
      tripBanner.value = {
        ok: true,
        msg: `已套用路线模板「${data.active_profile?.trip_title}」，领航仪表已同步更新`,
      }
      emit('tripUpdated')
    }
  } catch {}
}

async function executeDepartureReset() {
  resettingTrip.value = true
  try {
    const res = await fetch('/api/trips/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ started_date: tripForm.started_date || undefined }),
    })
    const data = await res.json()
    if (data.ok) {
      confirmResetStep.value = false
      await fetchTripsData()
      tripBanner.value = {
        ok: true,
        msg: '正式发车初始化完成：测试数据已清空并重置为 Day 1（声纹与模型密钥均已保留）',
      }
      emit('tripUpdated')
    }
  } catch {
  } finally {
    resettingTrip.value = false
  }
}

function handleTextFileImport(event: Event, targetField: 'custom_persona_prompt' | 'custom_guide_doc') {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    const content = typeof reader.result === 'string' ? reader.result : ''
    tripForm[targetField] = content
    tripBanner.value = {
      ok: true,
      msg: `已载入「${file.name}」(${content.length} 字)，点击右上角『保存配置』即可生效`,
    }
    input.value = ''
  }
  reader.readAsText(file, 'utf-8')
}

// ==================== 多 AI 连接池 & 5 场景大模型路由状态 ====================
const loadingConfig = ref<boolean>(false)
const savingConfig = ref<boolean>(false)
const saveBanner = ref<{ ok: boolean; msg: string } | null>(null)
const templates = ref<ProviderTemplate[]>([])
const installedLocalModels = ref<string[]>([])
const connections = ref<LlmConnectionItem[]>([])
const activeMacroPreset = ref<'' | 'unified_single' | 'cost_split' | 'pure_local'>('')

const showConnEditor = ref<boolean>(false)
const connSaving = ref<boolean>(false)
const connFetchingId = ref<string>('')
const confirmDeleteConnId = ref<string>('')
const connRowTests = reactive<Record<string, SlotTestResult>>({})
const connDraftTest = reactive<SlotTestResult>({ testing: false, text: '' })

const connDraft = reactive({
  id: '',
  name: '',
  provider_label: '',
  base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
  api_key: '',
  has_api_key: false,
  api_key_masked: '',
  clear_api_key: false,
  default_model: 'qwen-vl-plus',
  models: [] as string[],
  extra_models_input: '',
  supports_vision: true,
  enable_tools: true,
})

const form = reactive({
  chat: {
    mode: 'cloud' as 'cloud' | 'local_only',
    connection_id: '',
    provider_label: '阿里百炼',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
    supports_vision: true,
    enable_tools: true,
  },
  vision: {
    mode: 'inherit_chat' as 'inherit_chat' | 'custom' | 'local_only',
    connection_id: '',
    provider_label: '火山豆包',
    base_url: 'https://ark.cn-beijing.volces.com/api/v3',
    model: 'doubao-seed-1-6-250615',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
  },
  background: {
    mode: 'local_only' as 'local_only' | 'inherit_chat' | 'custom',
    connection_id: '',
    provider_label: '智谱GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4-flash',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
  },
  scout: {
    mode: 'local_only' as 'local_only' | 'inherit_chat' | 'custom',
    connection_id: '',
    provider_label: '本地离线引擎',
    base_url: 'http://127.0.0.1:11434/v1',
    model: 'qwen3.5:9b',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
  },
  offline: {
    connection_id: '',
    base_url: 'http://127.0.0.1:11434/v1',
    model: 'qwen3.5:9b',
    first_token_timeout_sec: 2.2,
  },
})

const slotTests = reactive<Record<'chat' | 'vision' | 'background' | 'scout' | 'offline', SlotTestResult>>({
  chat: { testing: false, text: '' },
  vision: { testing: false, text: '' },
  background: { testing: false, text: '' },
  scout: { testing: false, text: '' },
  offline: { testing: false, text: '' },
})

function findConnectionById(cid: string): LlmConnectionItem | undefined {
  return connections.value.find((c) => c.id === cid)
}

function modelsForConnection(cid: string): string[] {
  const conn = findConnectionById(cid)
  if (!conn) return installedLocalModels.value
  const base = Array.isArray(conn.models) ? [...conn.models] : []
  if (conn.default_model && !base.includes(conn.default_model)) base.unshift(conn.default_model)
  if (conn.is_local) {
    for (const m of installedLocalModels.value) {
      if (!base.includes(m)) base.push(m)
    }
  }
  return base
}

function applyServerConfig(data: any) {
  if (Array.isArray(data.templates)) templates.value = data.templates
  if (Array.isArray(data.installed_local_models)) installedLocalModels.value = data.installed_local_models
  if (Array.isArray(data.connections)) connections.value = data.connections
  const s = data.slots
  if (!s) return

  if (s.chat) {
    form.chat.mode = s.chat.mode === 'local_only' ? 'local_only' : 'cloud'
    form.chat.connection_id = s.chat.connection_id || ''
    form.chat.provider_label = s.chat.provider_label || ''
    form.chat.base_url = s.chat.base_url || ''
    form.chat.model = s.chat.model || ''
    form.chat.has_api_key = Boolean(s.chat.has_api_key)
    form.chat.api_key_masked = s.chat.api_key_masked || ''
    form.chat.api_key = ''
    form.chat.clear_api_key = false
    form.chat.supports_vision = Boolean(s.chat.supports_vision)
    form.chat.enable_tools = s.chat.enable_tools !== false
  }
  if (s.vision) {
    form.vision.mode = s.vision.mode || 'inherit_chat'
    form.vision.connection_id = s.vision.connection_id || ''
    form.vision.provider_label = s.vision.provider_label || ''
    form.vision.base_url = s.vision.base_url || ''
    form.vision.model = s.vision.model || ''
    form.vision.has_api_key = Boolean(s.vision.has_api_key)
    form.vision.api_key_masked = s.vision.api_key_masked || ''
    form.vision.api_key = ''
    form.vision.clear_api_key = false
  }
  if (s.background) {
    form.background.mode = s.background.mode || 'local_only'
    form.background.connection_id = s.background.connection_id || ''
    form.background.provider_label = s.background.provider_label || ''
    form.background.base_url = s.background.base_url || ''
    form.background.model = s.background.model || ''
    form.background.has_api_key = Boolean(s.background.has_api_key)
    form.background.api_key_masked = s.background.api_key_masked || ''
    form.background.api_key = ''
    form.background.clear_api_key = false
  }
  if (s.scout) {
    form.scout.mode = s.scout.mode || 'local_only'
    form.scout.connection_id = s.scout.connection_id || ''
    form.scout.provider_label = s.scout.provider_label || ''
    form.scout.base_url = s.scout.base_url || ''
    form.scout.model = s.scout.model || 'qwen3.5:9b'
    form.scout.has_api_key = Boolean(s.scout.has_api_key)
    form.scout.api_key_masked = s.scout.api_key_masked || ''
    form.scout.api_key = ''
    form.scout.clear_api_key = false
  }
  if (s.offline) {
    form.offline.connection_id = s.offline.connection_id || ''
    form.offline.base_url = s.offline.base_url || 'http://127.0.0.1:11434/v1'
    form.offline.model = s.offline.model || 'qwen3.5:9b'
    form.offline.first_token_timeout_sec = Number(s.offline.first_token_timeout_sec || 2.2)
  }
}

function onSlotConnectionChange(slot: 'chat' | 'vision' | 'background' | 'scout' | 'offline') {
  const cid = form[slot].connection_id
  const conn = findConnectionById(cid)
  if (!conn) return
  form[slot].base_url = conn.base_url
  if (slot !== 'offline') {
    form[slot].provider_label = conn.name || conn.provider_label
  }
  if (slot === 'chat') {
    form.chat.supports_vision = conn.supports_vision
    form.chat.enable_tools = conn.enable_tools
  }
  const cand = modelsForConnection(cid)
  if (conn.default_model) {
    form[slot].model = conn.default_model
  } else if (cand.length > 0 && !cand.includes(form[slot].model)) {
    form[slot].model = cand[0]
  }
  slotTests[slot].text = ''
}

function openNewConnectionEditor(tpl?: ProviderTemplate) {
  connDraft.id = ''
  connDraft.name = tpl ? tpl.label.split(' ')[0] + ' 连接' : '新 AI 连接'
  connDraft.provider_label = tpl ? tpl.label.split(' ')[0] : ''
  connDraft.base_url = tpl ? tpl.base_url : 'https://api.siliconflow.cn/v1'
  connDraft.api_key = ''
  connDraft.has_api_key = false
  connDraft.api_key_masked = ''
  connDraft.clear_api_key = false
  connDraft.default_model = tpl ? tpl.recommended_unified_model || tpl.recommended_chat_model : ''
  const initModels = tpl
    ? Array.from(new Set([tpl.recommended_unified_model, tpl.recommended_chat_model, tpl.recommended_cheap_model].filter(Boolean)))
    : []
  connDraft.models = initModels
  connDraft.extra_models_input = initModels.join(', ')
  connDraft.supports_vision = tpl ? tpl.supports_vision_default : true
  connDraft.enable_tools = true
  connDraftTest.text = ''
  showConnEditor.value = true
}

function openEditConnectionEditor(conn: LlmConnectionItem) {
  connDraft.id = conn.id
  connDraft.name = conn.name
  connDraft.provider_label = conn.provider_label
  connDraft.base_url = conn.base_url
  connDraft.api_key = ''
  connDraft.has_api_key = conn.has_api_key
  connDraft.api_key_masked = conn.api_key_masked
  connDraft.clear_api_key = false
  connDraft.default_model = conn.default_model
  connDraft.models = [...(conn.models || [])]
  connDraft.extra_models_input = (conn.models || []).join(', ')
  connDraft.supports_vision = conn.supports_vision !== false
  connDraft.enable_tools = conn.enable_tools !== false
  connDraftTest.text = ''
  showConnEditor.value = true
}

function applyTemplateToConnDraft(tpl: ProviderTemplate) {
  if (!connDraft.id) {
    connDraft.name = tpl.label.split(' ')[0] + ' 连接'
  }
  connDraft.provider_label = tpl.label.split(' ')[0]
  connDraft.base_url = tpl.base_url
  connDraft.default_model = tpl.recommended_unified_model || tpl.recommended_chat_model
  const initModels = Array.from(
    new Set([tpl.recommended_unified_model, tpl.recommended_chat_model, tpl.recommended_cheap_model].filter(Boolean)),
  )
  connDraft.models = initModels
  connDraft.extra_models_input = initModels.join(', ')
  connDraft.supports_vision = tpl.supports_vision_default
  connDraftTest.text = ''
}

function buildConnDraftPayload() {
  const parsedModels = connDraft.extra_models_input
    .replace(/，/g, ',')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
  if (connDraft.default_model && !parsedModels.includes(connDraft.default_model)) {
    parsedModels.unshift(connDraft.default_model)
  }
  return {
    id: connDraft.id || undefined,
    name: connDraft.name || connDraft.provider_label || '自定义 AI 连接',
    provider_label: connDraft.provider_label,
    base_url: connDraft.base_url,
    api_key: connDraft.api_key,
    clear_api_key: connDraft.clear_api_key,
    default_model: connDraft.default_model || parsedModels[0] || '',
    models: parsedModels,
    supports_vision: connDraft.supports_vision,
    enable_tools: connDraft.enable_tools,
  }
}

async function saveConnectionDraft() {
  connSaving.value = true
  try {
    const res = await fetch('/api/llm/connections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildConnDraftPayload()),
    })
    const data = await res.json()
    if (data.ok) {
      applyServerConfig(data)
      showConnEditor.value = false
      saveBanner.value = { ok: true, msg: `AI 连接「${data.connection?.name || connDraft.name}」已保存并热生效` }
      emit('tripUpdated')
    } else {
      saveBanner.value = { ok: false, msg: data.error || '保存连接失败' }
    }
  } catch {
    saveBanner.value = { ok: false, msg: '保存连接请求异常' }
  } finally {
    connSaving.value = false
  }
}

async function deleteConnectionItem(cid: string) {
  try {
    const res = await fetch(`/api/llm/connections/${encodeURIComponent(cid)}`, { method: 'DELETE' })
    const data = await res.json()
    confirmDeleteConnId.value = ''
    if (data.ok) {
      applyServerConfig(data)
      saveBanner.value = { ok: true, msg: '已移除该 AI 连接，关联场景已自动安全回退' }
      emit('tripUpdated')
    }
  } catch {
    confirmDeleteConnId.value = ''
  }
}

async function fetchModelsForConnection(cid = '', useDraft = false) {
  const trackKey = useDraft ? '__draft__' : cid
  connFetchingId.value = trackKey
  try {
    const body = useDraft
      ? { conn_id: connDraft.id || '', draft_conn: buildConnDraftPayload() }
      : { conn_id: cid }
    const res = await fetch('/api/llm/connections/models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await res.json()
    if (data.ok && Array.isArray(data.models)) {
      if (Array.isArray(data.connections)) connections.value = data.connections
      if (useDraft) {
        const merged = Array.from(new Set([...data.models]))
        connDraft.models = merged
        connDraft.extra_models_input = merged.slice(0, 18).join(', ')
        if (!connDraft.default_model && merged.length > 0) connDraft.default_model = merged[0]
        connDraftTest.ok = true
        connDraftTest.text = `已获取 ${data.count} 个模型 (${data.latency_ms}ms)`
      } else {
        connRowTests[cid] = { testing: false, ok: true, text: `已同步 ${data.count} 个可用模型 (${data.latency_ms}ms)` }
      }
    } else {
      const errMsg = data.error || '拉取模型列表失败'
      if (useDraft) {
        connDraftTest.ok = false
        connDraftTest.text = errMsg
      } else {
        connRowTests[cid] = { testing: false, ok: false, text: errMsg }
      }
    }
  } catch {
    if (useDraft) {
      connDraftTest.ok = false
      connDraftTest.text = '拉取模型列表超时'
    } else {
      connRowTests[cid] = { testing: false, ok: false, text: '拉取模型列表超时' }
    }
  } finally {
    connFetchingId.value = ''
  }
}

async function testConnectionItem(cid = '', useDraft = false) {
  if (useDraft) {
    connDraftTest.testing = true
    connDraftTest.text = '测速中…'
  } else {
    connRowTests[cid] = { testing: true, text: '测速中…' }
  }
  try {
    const body = useDraft
      ? { conn_id: connDraft.id || '', draft_conn: buildConnDraftPayload(), model: connDraft.default_model }
      : { conn_id: cid }
    const res = await fetch('/api/llm/connections/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await res.json()
    const target = useDraft ? connDraftTest : (connRowTests[cid] = { testing: false, text: '' })
    target.testing = false
    if (data.ok) {
      target.ok = true
      target.text = `连通正常 ${data.latency_ms}ms · ${data.model}`
    } else {
      target.ok = false
      target.text = data.error || '连接失败'
    }
  } catch {
    const target = useDraft ? connDraftTest : (connRowTests[cid] = { testing: false, text: '' })
    target.testing = false
    target.ok = false
    target.text = '测速请求超时'
  }
}

async function fetchLlmConfig() {
  loadingConfig.value = true
  try {
    const res = await fetch('/api/llm/config')
    if (res.ok) {
      const data = await res.json()
      applyServerConfig(data)
    }
  } catch {
  } finally {
    loadingConfig.value = false
  }
}

function buildSlotsPayload() {
  return {
    chat: {
      mode: form.chat.mode,
      connection_id: form.chat.connection_id,
      provider_label: form.chat.provider_label,
      base_url: form.chat.base_url,
      model: form.chat.model,
      api_key: form.chat.api_key,
      clear_api_key: form.chat.clear_api_key,
      supports_vision: form.chat.supports_vision,
      enable_tools: form.chat.enable_tools,
    },
    vision: {
      mode: form.vision.mode,
      connection_id: form.vision.connection_id,
      provider_label: form.vision.provider_label,
      base_url: form.vision.base_url,
      model: form.vision.model,
      api_key: form.vision.api_key,
      clear_api_key: form.vision.clear_api_key,
    },
    background: {
      mode: form.background.mode,
      connection_id: form.background.connection_id,
      provider_label: form.background.provider_label,
      base_url: form.background.base_url,
      model: form.background.model,
      api_key: form.background.api_key,
      clear_api_key: form.background.clear_api_key,
    },
    scout: {
      mode: form.scout.mode,
      connection_id: form.scout.connection_id,
      provider_label: form.scout.provider_label,
      base_url: form.scout.base_url,
      model: form.scout.model,
      api_key: form.scout.api_key,
      clear_api_key: form.scout.clear_api_key,
    },
    offline: {
      connection_id: form.offline.connection_id,
      base_url: form.offline.base_url,
      model: form.offline.model,
      first_token_timeout_sec: Number(form.offline.first_token_timeout_sec || 2.2),
    },
  }
}

async function saveLlmConfig() {
  savingConfig.value = true
  saveBanner.value = null
  try {
    const res = await fetch('/api/llm/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slots: buildSlotsPayload() }),
    })
    const data = await res.json()
    if (data.ok) {
      applyServerConfig(data)
      saveBanner.value = { ok: true, msg: '5 场景大模型连接分配已保存并热生效' }
      emit('tripUpdated')
      setTimeout(() => {
        if (saveBanner.value?.ok) saveBanner.value = null
      }, 3600)
    } else {
      saveBanner.value = { ok: false, msg: '保存失败，请检查服务状态' }
    }
  } catch {
    saveBanner.value = { ok: false, msg: '保存请求异常，请稍后重试' }
  } finally {
    savingConfig.value = false
  }
}

async function testSlot(slot: 'chat' | 'vision' | 'background' | 'scout' | 'offline') {
  slotTests[slot].testing = true
  slotTests[slot].text = '测速中…'
  try {
    const draftSlots = buildSlotsPayload()
    const res = await fetch('/api/llm/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        slot,
        draft_slots: draftSlots,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      slotTests[slot].ok = true
      slotTests[slot].text = `${data.latency_ms}ms · ${data.provider_label || ''} · ${data.model}`
    } else {
      slotTests[slot].ok = false
      slotTests[slot].text = data.error || '连接失败'
    }
  } catch {
    slotTests[slot].ok = false
    slotTests[slot].text = '请求超时'
  } finally {
    slotTests[slot].testing = false
  }
}

function applyTemplateToSlot(slot: 'chat' | 'vision' | 'background' | 'scout', tpl: ProviderTemplate) {
  if (slot === 'chat') {
    form.chat.mode = 'cloud'
    form.chat.provider_label = tpl.label.split(' ')[0]
    form.chat.base_url = tpl.base_url
    form.chat.supports_vision = tpl.supports_vision_default
    form.chat.model =
      form.vision.mode === 'inherit_chat' && tpl.supports_vision_default
        ? tpl.recommended_unified_model
        : tpl.recommended_chat_model
    slotTests.chat.text = ''
  } else if (slot === 'vision') {
    form.vision.mode = 'custom'
    form.vision.provider_label = tpl.label.split(' ')[0]
    form.vision.base_url = tpl.base_url
    form.vision.model = tpl.recommended_unified_model
    slotTests.vision.text = ''
  } else if (slot === 'background') {
    form.background.mode = 'custom'
    form.background.provider_label = tpl.label.split(' ')[0]
    form.background.base_url = tpl.base_url
    form.background.model = tpl.recommended_cheap_model
    slotTests.background.text = ''
  } else if (slot === 'scout') {
    form.scout.mode = 'custom'
    form.scout.provider_label = tpl.label.split(' ')[0]
    form.scout.base_url = tpl.base_url
    form.scout.model = tpl.recommended_unified_model
    slotTests.scout.text = ''
  }
}

function applyMacroPreset(kind: 'unified_single' | 'cost_split' | 'pure_local') {
  activeMacroPreset.value = kind
  if (kind === 'unified_single') {
    form.chat.mode = 'cloud'
    form.chat.supports_vision = true
    form.vision.mode = 'inherit_chat'
    form.background.mode = 'local_only'
    form.scout.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已套用「单全模态模型全包」：仅需配置主对话模型即可兼顾看图，慢脑与观察哨走本地免费（请点右上角保存）',
    }
  } else if (kind === 'cost_split') {
    form.chat.mode = 'cloud'
    form.vision.mode = 'custom'
    form.background.mode = 'local_only'
    form.scout.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已套用「分任务混搭省钱」：高频对话用低价文本模型，仅拍照时按需调视觉模型（请点右上角保存）',
    }
  } else {
    form.chat.mode = 'local_only'
    form.vision.mode = 'local_only'
    form.background.mode = 'local_only'
    form.scout.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已套用「纯本地零费用」：所有对话、看图与后台任务均由本地 Ollama 驱动（请点右上角保存）',
    }
  }
}

function markClearKey(slot: 'chat' | 'vision' | 'background' | 'scout') {
  form[slot].api_key = ''
  form[slot].has_api_key = false
  form[slot].api_key_masked = ''
  form[slot].clear_api_key = true
}

function keyPlaceholder(slot: 'chat' | 'vision' | 'background' | 'scout', allowInheritHint = false): string {
  const s = form[slot]
  if (s.clear_api_key) return '保存后将清空已存密钥，也可直接粘贴新 Key'
  if (s.has_api_key && s.api_key_masked) {
    return `已存密钥 ${s.api_key_masked}（留空保持不变，粘贴新 Key 覆盖）`
  }
  if (allowInheritHint) {
    return '粘贴 API Key（与主对话同平台可留空自动共用）'
  }
  return '粘贴 OpenAI 兼容平台 API Key (sk-...)'
}

async function copyUrl(text: string, key: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 2200)
  } catch {
    copiedKey.value = '请长按复制'
    setTimeout(() => (copiedKey.value = ''), 2500)
  }
}

async function triggerAiVoiceAnnounce() {
  announcing.value = true
  try {
    await fetch('/api/diagnostics/announce', { method: 'POST' })
  } catch {
  } finally {
    setTimeout(() => (announcing.value = false), 800)
  }
}

async function sendSamplePhoneGps() {
  try {
    const res = await fetch('/api/gps/push', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        lat: 30.0731,
        lng: 101.8039,
        alt: 4298.0,
        speed_kmh: 36.5,
        heading_deg: 268.0,
        satellites: 21,
        device: 'mobile_gps_test',
      }),
    })
    const data = await res.json()
    if (data.ok) {
      testNote.value = data.test_only ? '测试包校验通过，未改变当前位置' : '已收到测试包'
      setTimeout(() => (testNote.value = ''), 3200)
    }
  } catch {}
}

const gpsOptions = [
  { value: 'real', label: '真实模式', hint: '只使用手机、平板或 USB 定位。没有信号时等待定位。' },
  { value: 'simulation', label: '仿真模式', hint: '仅回放仿真路线，忽略手机和 USB 定位。' },
  { value: 'auto', label: '自动模式', hint: '先回放仿真路线，收到真实定位后自动接管。断流时保留最后位置。' },
] as const
const gpsSaving = ref(false)
const gpsNotice = ref('')

async function selectGpsMode(mode: typeof props.gpsMode) {
  if (gpsSaving.value || mode === props.gpsMode) return
  gpsSaving.value = true
  gpsNotice.value = ''
  const abort = new AbortController()
  const timer = window.setTimeout(() => abort.abort(), 5000)
  try {
    const res = await fetch('/api/gps/mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
      signal: abort.signal,
    })
    const data = await res.json()
    if (!res.ok || !data.ok) gpsNotice.value = data.note || '切换失败，请重试'
  } catch {
    gpsNotice.value = '未收到主机确认，请检查连接'
  } finally {
    clearTimeout(timer)
    gpsSaving.value = false
  }
}

function handleKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape') emit('close')
}

// ==================== 语音识别热词纠偏 & TTS 多音字读音词库状态 ====================
const vocabBanner = ref<{ ok: boolean; msg: string } | null>(null)
const asrVocab = reactive({
  auto_route_hotwords: true,
  hotwords: [] as string[],
  replacements: {} as Record<string, string>,
  route_hotword_count: 0,
  route_hotwords_sample: [] as string[],
})
const newHotwordsInput = ref('')
const newWrongWord = ref('')
const newRightWord = ref('')
const testSampleInput = ref('你好小度，前面到哲多山崖口和鲁郎石锅鸡还有多远')
const testSampleOutput = ref('')

const ttsLexicon = reactive({
  builtin_count: 0,
  custom_entries: {} as Record<string, string>,
})
const newTtsWord = ref('')
const newTtsPron = ref('')

function showVocabNote(msg: string, ok = true) {
  vocabBanner.value = { ok, msg }
  setTimeout(() => {
    if (vocabBanner.value?.msg === msg) vocabBanner.value = null
  }, 3600)
}

function applyAsrVocabPayload(data: any) {
  if (!data) return
  asrVocab.auto_route_hotwords = data.auto_route_hotwords !== false
  asrVocab.hotwords = Array.isArray(data.hotwords) ? data.hotwords : []
  asrVocab.replacements = data.replacements && typeof data.replacements === 'object' ? data.replacements : {}
  asrVocab.route_hotword_count = Number(data.route_hotword_count || 0)
  asrVocab.route_hotwords_sample = Array.isArray(data.route_hotwords_sample) ? data.route_hotwords_sample : []
}

async function fetchVocabData() {
  try {
    const [asrRes, ttsRes] = await Promise.all([
      fetch('/api/audio/asr_vocab'),
      fetch('/api/tts/lexicon'),
    ])
    if (asrRes.ok) applyAsrVocabPayload(await asrRes.json())
    if (ttsRes.ok) {
      const td = await ttsRes.json()
      ttsLexicon.builtin_count = Number(td.builtin_count || 0)
      ttsLexicon.custom_entries = td.custom_entries || {}
    }
  } catch {}
}

async function submitAddHotwords() {
  const raw = newHotwordsInput.value.trim()
  if (!raw) return
  try {
    const res = await fetch('/api/audio/asr_vocab', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_text: raw }),
    })
    const data = await res.json()
    if (data.ok) {
      applyAsrVocabPayload(data)
      newHotwordsInput.value = ''
      showVocabNote('已添加至语音识别词库并立即热生效')
    }
  } catch {
    showVocabNote('添加热词请求失败', false)
  }
}

async function submitAddReplacement() {
  const w = newWrongWord.value.trim()
  const r = newRightWord.value.trim()
  if (!w || !r) return
  try {
    const res = await fetch('/api/audio/asr_vocab', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ replacements: { [w]: r } }),
    })
    const data = await res.json()
    if (data.ok) {
      applyAsrVocabPayload(data)
      newWrongWord.value = ''
      newRightWord.value = ''
      showVocabNote(`已添加定向纠错：${w} → ${r}`)
    }
  } catch {
    showVocabNote('保存纠错规则失败', false)
  }
}

async function toggleAutoRouteHotwords() {
  const next = !asrVocab.auto_route_hotwords
  try {
    const res = await fetch('/api/audio/asr_vocab', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_route_hotwords: next }),
    })
    const data = await res.json()
    if (data.ok) applyAsrVocabPayload(data)
  } catch {}
}

async function removeHotword(word: string) {
  try {
    const res = await fetch(`/api/audio/asr_vocab?word=${encodeURIComponent(word)}`, { method: 'DELETE' })
    const data = await res.json()
    if (data.ok) applyAsrVocabPayload(data)
  } catch {}
}

async function removeReplacement(wrongKey: string) {
  try {
    const res = await fetch(`/api/audio/asr_vocab?wrong_key=${encodeURIComponent(wrongKey)}`, { method: 'DELETE' })
    const data = await res.json()
    if (data.ok) applyAsrVocabPayload(data)
  } catch {}
}

async function runAsrVocabTest() {
  const txt = testSampleInput.value.trim()
  if (!txt) return
  try {
    const res = await fetch('/api/audio/asr_vocab/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: txt }),
    })
    const data = await res.json()
    if (data.ok) {
      testSampleOutput.value = data.corrected
    }
  } catch {}
}

async function submitTtsPron(preview = false) {
  const w = newTtsWord.value.trim()
  const p = newTtsPron.value.trim()
  if (!w || !p) return
  try {
    const res = await fetch('/api/tts/lexicon', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entries: { [w]: p }, preview }),
    })
    const data = await res.json()
    if (data.ok) {
      ttsLexicon.custom_entries = data.custom_entries || {}
      newTtsWord.value = ''
      newTtsPron.value = ''
      showVocabNote(`已更新副驾播报读音：${w} → 读作「${p}」`)
    }
  } catch {}
}

async function removeTtsPron(word: string) {
  try {
    const res = await fetch(`/api/tts/lexicon?word=${encodeURIComponent(word)}`, { method: 'DELETE' })
    const data = await res.json()
    if (data.ok) ttsLexicon.custom_entries = data.custom_entries || {}
  } catch {}
}

// ==================== 语音引擎 (ASR / TTS) 与高德气象 API 热更新状态 ====================
const weatherNames: Record<string, string> = { qweather: '和风天气', open_meteo: 'Open-Meteo', amap: '高德天气' }
const weatherTest = reactive({ busy: false, text: '' })
function moveWeather(index: number, step: number) {
  const order = enginesForm.external_apis.weather_priority
  order.splice(index + step, 0, ...order.splice(index, 1))
}
async function testWeather() {
  weatherTest.busy = true
  weatherTest.text = '正在按顺序查询康定天气…'
  try {
    const response = await fetch('/api/engines/weather/test', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(enginesForm.external_apis),
    })
    const result = await response.json()
    weatherTest.text = result.summary || result.error || '天气服务暂不可用'
  } catch {
    weatherTest.text = '暂时无法连接天气服务'
  } finally {
    weatherTest.busy = false
  }
}
const savingEngines = ref<boolean>(false)
const enginesBanner = ref<{ ok: boolean; msg: string } | null>(null)
const ttsTestState = reactive<SlotTestResult>({ testing: false, text: '' })
const ttsPreviewText = ref('前面十五公里就是折多山垭口啦，注意背阴弯道暗冰哦！')
const amapTestState = reactive<SlotTestResult>({ testing: false, text: '' })
let activePreviewAudio: HTMLAudioElement | null = null

const enginesForm = reactive({
  asr: {
    sherpa_ready: false,
    active_precision: 'none',
    preferred_precision: 'auto' as 'auto' | 'fp32' | 'int8',
    available_precisions: [] as string[],
    preferred_vad_engine: 'auto' as 'auto' | 'ten_vad' | 'silero_vad',
    active_vad_engine: 'none',
    silero_vad_ready: false,
    ten_vad_ready: false,
    gtcrn_ready: false,
    enable_gtcrn_denoiser: true,
    speaker_verify_ready: false,
    enable_echo_shield: true,
    kws_ready: false,
  },
  tts: {
    preferred_engine: 'auto' as 'auto' | 'local_offline' | 'edge_neural' | 'volc_bigtts' | 'remote_cosyvoice',
    preferred_offline_model: 'auto',
    active_offline_model: '',
    installed_offline_models: [] as Array<{ id: string; label: string; kind: string }>,
    sherpa_tts_ready: false,
    is_kokoro: false,
    cosyvoice_ready: false,
    voice_preset: 'xiaoyi',
    voice_presets: [] as Array<{ id: string; label: string; edge_voice: string }>,
    edge_timeout_sec: 1.35,
    custom_remote_tts_url: '',
    volc_appid: '',
    volc_access_token: '',
    volc_has_token: false,
    volc_token_masked: '',
    clear_volc_token: false,
    volc_cluster: 'volcano_tts',
    volc_voice_type: 'zh_female_vv_uranus_bigtts',
  },
  external_apis: {
    weather_priority: Object.keys(weatherNames),
    weather_disabled: [] as string[],
    weather_status: '',
    qweather_host: '',
    qweather_key: '',
    clear_qweather_key: false,
    has_qweather_key: false,
    amap_web_key: '',
    has_amap_key: false,
    amap_key_masked: '',
    clear_amap_key: false,
  },
})

function applyEnginesPayload(data: any) {
  if (!data) return
  if (data.asr) {
    Object.assign(enginesForm.asr, data.asr)
  }
  if (data.tts) {
    enginesForm.tts.preferred_engine = data.tts.preferred_engine || 'auto'
    enginesForm.tts.preferred_offline_model = data.tts.preferred_offline_model || 'auto'
    enginesForm.tts.active_offline_model = data.tts.active_offline_model || ''
    enginesForm.tts.installed_offline_models = Array.isArray(data.tts.installed_offline_models)
      ? data.tts.installed_offline_models
      : []
    enginesForm.tts.sherpa_tts_ready = Boolean(data.tts.sherpa_tts_ready)
    enginesForm.tts.is_kokoro = Boolean(data.tts.is_kokoro)
    enginesForm.tts.cosyvoice_ready = Boolean(data.tts.cosyvoice_ready)
    enginesForm.tts.voice_preset = data.tts.voice_preset || 'xiaoyi'
    enginesForm.tts.voice_presets = Array.isArray(data.tts.voice_presets) ? data.tts.voice_presets : []
    enginesForm.tts.edge_timeout_sec = Number(data.tts.edge_timeout_sec ?? 1.35)
    enginesForm.tts.custom_remote_tts_url = data.tts.custom_remote_tts_url || ''
    enginesForm.tts.volc_appid = data.tts.volc_appid || ''
    enginesForm.tts.volc_has_token = Boolean(data.tts.volc_has_token)
    enginesForm.tts.volc_token_masked = data.tts.volc_token_masked || ''
    enginesForm.tts.volc_access_token = ''
    enginesForm.tts.clear_volc_token = false
    enginesForm.tts.volc_cluster = data.tts.volc_cluster || 'volcano_tts'
    enginesForm.tts.volc_voice_type = data.tts.volc_voice_type || 'zh_female_vv_uranus_bigtts'
  }
  if (data.external_apis) {
    const api = enginesForm.external_apis
    api.weather_priority = data.external_apis.weather_priority || Object.keys(weatherNames)
    api.weather_disabled = data.external_apis.weather_disabled || []
    api.weather_status = data.external_apis.weather_status || '尚未查询'
    api.qweather_host = data.external_apis.qweather_host || ''
    api.has_qweather_key = Boolean(data.external_apis.has_qweather_key)
    api.qweather_key = ''
    api.clear_qweather_key = false
    enginesForm.external_apis.has_amap_key = Boolean(data.external_apis.has_amap_key)
    enginesForm.external_apis.amap_key_masked = data.external_apis.amap_key_masked || ''
    enginesForm.external_apis.amap_web_key = ''
    enginesForm.external_apis.clear_amap_key = false
  }
}

async function fetchEnginesConfig() {
  try {
    const res = await fetch('/api/engines/config')
    if (res.ok) {
      applyEnginesPayload(await res.json())
    }
  } catch {}
}

function buildTtsDraftPayload() {
  return {
    preferred_engine: enginesForm.tts.preferred_engine,
    preferred_offline_model: enginesForm.tts.preferred_offline_model,
    voice_preset: enginesForm.tts.voice_preset,
    edge_timeout_sec: Number(enginesForm.tts.edge_timeout_sec || 1.35),
    custom_remote_tts_url: enginesForm.tts.custom_remote_tts_url,
    volc_appid: enginesForm.tts.volc_appid,
    volc_access_token: enginesForm.tts.volc_access_token,
    clear_volc_token: enginesForm.tts.clear_volc_token,
    volc_cluster: enginesForm.tts.volc_cluster,
    volc_voice_type: enginesForm.tts.volc_voice_type,
  }
}

async function saveEnginesConfig() {
  savingEngines.value = true
  enginesBanner.value = null
  try {
    const res = await fetch('/api/engines/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        asr: {
          preferred_precision: enginesForm.asr.preferred_precision,
          preferred_vad_engine: enginesForm.asr.preferred_vad_engine,
          enable_gtcrn_denoiser: enginesForm.asr.enable_gtcrn_denoiser,
          enable_echo_shield: enginesForm.asr.enable_echo_shield,
        },
        tts: buildTtsDraftPayload(),
        external_apis: {
          amap_web_key: enginesForm.external_apis.amap_web_key,
          clear_amap_key: enginesForm.external_apis.clear_amap_key,
          weather_priority: enginesForm.external_apis.weather_priority,
          weather_disabled: enginesForm.external_apis.weather_disabled,
          qweather_host: enginesForm.external_apis.qweather_host,
          qweather_key: enginesForm.external_apis.qweather_key,
          clear_qweather_key: enginesForm.external_apis.clear_qweather_key,
        },
      }),
    })
    const data = await res.json()
    if (data.ok) {
      applyEnginesPayload(data)
      enginesBanner.value = { ok: true, msg: '语音识别、语音合成与地图气象 API 配置已保存并热生效' }
      emit('tripUpdated')
      setTimeout(() => {
        if (enginesBanner.value?.ok) enginesBanner.value = null
      }, 3600)
    } else {
      enginesBanner.value = { ok: false, msg: data.error || '保存引擎配置失败' }
    }
  } catch {
    enginesBanner.value = { ok: false, msg: '保存请求异常' }
  } finally {
    savingEngines.value = false
  }
}

async function testAndPlayTts() {
  ttsTestState.testing = true
  ttsTestState.text = '正在合成试听音频…'
  try {
    const res = await fetch('/api/engines/tts/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: ttsPreviewText.value || '你好呀，副驾语音合成引擎测试通过！',
        draft_tts: buildTtsDraftPayload(),
      }),
    })
    const data = await res.json()
    if (data.ok && data.audio_b64) {
      ttsTestState.ok = true
      ttsTestState.text = `合成耗时 ${data.latency_ms}ms · 实际命中引擎: ${data.provider}`
      const bin = atob(data.audio_b64)
      const bytes = new Uint8Array(bin.length)
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
      const blob = new Blob([bytes], { type: data.mime || 'audio/wav' })
      const url = URL.createObjectURL(blob)
      if (activePreviewAudio) {
        activePreviewAudio.pause()
      }
      activePreviewAudio = new Audio(url)
      activePreviewAudio.onended = () => URL.revokeObjectURL(url)
      void activePreviewAudio.play().catch(() => {})
    } else {
      ttsTestState.ok = false
      ttsTestState.text = data.error || '语音合成失败'
    }
  } catch {
    ttsTestState.ok = false
    ttsTestState.text = '试听请求超时'
  } finally {
    ttsTestState.testing = false
  }
}

async function testAmapKey() {
  amapTestState.testing = true
  amapTestState.text = '正在请求高德实时气象…'
  try {
    const res = await fetch('/api/engines/amap/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ amap_web_key: enginesForm.external_apis.amap_web_key }),
    })
    const data = await res.json()
    if (data.ok) {
      amapTestState.ok = true
      amapTestState.text = `连通正常 ${data.latency_ms}ms · 实测气象: ${data.summary}`
    } else {
      amapTestState.ok = false
      amapTestState.text = data.error || '高德 Key 校验未通过'
    }
  } catch {
    amapTestState.ok = false
    amapTestState.text = '高德接口请求超时'
  } finally {
    amapTestState.testing = false
  }
}

onMounted(() => {
  void fetchTripsData()
  void fetchCompanionProfile()
  void fetchLlmConfig()
  void fetchEnginesConfig()
  void fetchVocabData()
  window.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  if (activePreviewAudio) {
    activePreviewAudio.pause()
    activePreviewAudio = null
  }
  if (companionBannerTimer) clearTimeout(companionBannerTimer)
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div class="settings-backdrop" @click.self="emit('close')">
      <section class="settings-modal" role="dialog" aria-label="系统设置中心">
        <!-- ==================== 左侧一级导航侧栏 ==================== -->
        <aside class="settings-sidebar">
          <div class="sidebar-brand">
            <HudIcon name="settings" :size="18" class="brand-icon" />
            <div>
              <div class="brand-title">座舱设置中心</div>
              <div class="brand-sub">
                {{ tripForm.route_mode === 'cruise' ? '自由巡航 · 无固定目的地' : `${tripForm.origin_name} → ${tripForm.destination_name}` }}
              </div>
            </div>
          </div>

          <nav class="sidebar-nav">
            <button
              v-for="item in NAV_ITEMS"
              :key="item.id"
              type="button"
              class="nav-item"
              :class="{ active: activeSection === item.id }"
              @click="activeSection = item.id"
            >
              <HudIcon :name="item.icon" :size="17" class="nav-icon" />
              <div class="nav-texts">
                <div class="nav-row">
                  <span class="nav-title">{{ item.title }}</span>
                  <span
                    v-if="item.badge"
                    class="nav-badge tabular-nums"
                    :class="{ warn: item.badgeWarn }"
                  >
                    {{ item.badge }}
                  </span>
                </div>
                <span class="nav-sub">{{ item.sub }}</span>
              </div>
            </button>
            <ShutdownButton :key="activeSection" />
          </nav>

          <div class="sidebar-footer">
            <button type="button" class="back-btn" @click="emit('close')">
              <HudIcon name="close" :size="15" />
              <span>返回行车仪表</span>
            </button>
          </div>
        </aside>

        <!-- ==================== 右侧规整配置工作区 ==================== -->
        <div class="settings-main">
          <!-- 固定顶栏：当前分类标题 + 主操作按钮 -->
          <header class="main-header">
            <div class="mh-left">
              <h2>{{ currentSectionMeta.title }}</h2>
              <span class="mh-sub">{{ currentSectionMeta.sub }}</span>
            </div>

            <div class="mh-actions">
              <button
                v-if="isTripGroupSection"
                type="button"
                class="btn-primary"
                :disabled="savingTrip"
                @click="saveTripProfile"
              >
                <HudIcon name="check" :size="15" />
                <span>{{ savingTrip ? '保存中…' : '保存配置' }}</span>
              </button>
              <button
                v-else-if="activeSection === 'models'"
                type="button"
                class="btn-primary"
                :disabled="savingConfig"
                @click="saveLlmConfig"
              >
                <HudIcon name="check" :size="15" />
                <span>{{ savingConfig ? '保存中…' : '保存场景路由' }}</span>
              </button>
              <button
                v-else-if="activeSection === 'engines'"
                type="button"
                class="btn-primary"
                :disabled="savingEngines"
                @click="saveEnginesConfig"
              >
                <HudIcon name="check" :size="15" />
                <span>{{ savingEngines ? '热重载中…' : '保存引擎配置' }}</span>
              </button>
              <button
                v-else-if="activeSection === 'preflight'"
                type="button"
                class="btn-accent"
                :disabled="announcing"
                @click="triggerAiVoiceAnnounce"
              >
                <HudIcon name="volume" :size="15" />
                <span>{{ announcing ? '播报中…' : '语音播报自检' }}</span>
              </button>

              <button type="button" class="icon-close-btn" title="关闭设置 (Esc)" @click="emit('close')">
                <HudIcon name="close" :size="18" />
              </button>
            </div>
          </header>

          <!-- 状态提示横幅 -->
          <div
            v-if="isTripGroupSection && tripBanner"
            class="toast-banner"
            :class="{ err: !tripBanner.ok }"
          >
            <HudIcon :name="tripBanner.ok ? 'check' : 'alert'" :size="15" />
            <span>{{ stripEmoji(tripBanner.msg) }}</span>
          </div>
          <div
            v-if="activeSection === 'models' && saveBanner"
            class="toast-banner"
            :class="{ err: !saveBanner.ok }"
          >
            <HudIcon :name="saveBanner.ok ? 'check' : 'alert'" :size="15" />
            <span>{{ stripEmoji(saveBanner.msg) }}</span>
          </div>
          <div
            v-if="activeSection === 'engines' && enginesBanner"
            class="toast-banner"
            :class="{ err: !enginesBanner.ok }"
          >
            <HudIcon :name="enginesBanner.ok ? 'check' : 'alert'" :size="15" />
            <span>{{ stripEmoji(enginesBanner.msg) }}</span>
          </div>
          <div
            v-if="activeSection === 'vocab' && vocabBanner"
            class="toast-banner"
            :class="{ err: !vocabBanner.ok }"
          >
            <HudIcon :name="vocabBanner.ok ? 'check' : 'alert'" :size="15" />
            <span>{{ vocabBanner.msg }}</span>
          </div>
          <div
            v-if="activeSection === 'persona' && companionBanner"
            class="toast-banner"
            :class="{ err: !companionBanner.ok }"
          >
            <HudIcon :name="companionBanner.ok ? 'check' : 'alert'" :size="15" />
            <span>{{ stripEmoji(companionBanner.msg) }}</span>
          </div>

          <div class="main-scroll">
            <!-- ==================== 分页 1: 旅程与路线 ==================== -->
            <template v-if="activeSection === 'trip'">
              <!-- 分组 A: 旅程档案切换与新建 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>旅程档案管理</h3>
                    <p>支持多段独立旅程切换，行车途中可直接语音口头改道</p>
                  </div>
                  <button
                    type="button"
                    class="btn-secondary"
                    @click="showCreateTripForm = !showCreateTripForm"
                  >
                    <HudIcon :name="showCreateTripForm ? 'close' : 'plus'" :size="14" />
                    <span>{{ showCreateTripForm ? '取消新建' : '新建旅程' }}</span>
                  </button>
                </div>

                <div v-if="tripsList.length > 0" class="chip-list">
                  <button
                    v-for="t in tripsList"
                    :key="t.trip_id"
                    type="button"
                    class="choice-chip"
                    :class="{ active: t.trip_id === activeTripId }"
                    @click="switchActiveTrip(t.trip_id)"
                  >
                    <HudIcon name="waypoint" :size="13" />
                    <span>{{ t.route_mode === 'cruise' ? t.trip_title : `${t.origin_name} → ${t.destination_name}` }}</span>
                    <small class="chip-day">{{ t.route_mode === 'cruise' ? '巡航' : 'D' + t.current_day }}</small>
                  </button>
                </div>

                <div class="sub-panel">
                  <label class="form-field full">
                    <span>临时目的地{{ temporaryName ? ' · ' + temporaryName : '' }}</span>
                    <input v-model.trim="temporaryInput" maxlength="60" placeholder="例如附近的加油站、停车场或具体地名" />
                  </label>
                  <div class="chip-list">
                    <button class="btn-secondary" :disabled="!temporaryInput || settingStop" type="button" @click="setTemporary(temporaryInput)">
                      {{ settingStop ? '正在确认地点' : '临时前往' }}
                    </button>
                    <button v-if="temporaryName" class="btn-secondary" type="button" :disabled="settingStop" @click="setTemporary('')">取消临时目的地</button>
                  </div>
                  <span class="sr-desc">仅显示直线距离，停稳到达或取消后恢复原行程。也可以说“先去附近的加油站”。</span>
                </div>
                <!-- 内联新建旅程表单 -->
                <div v-if="showCreateTripForm" class="sub-panel">
                  <div class="setting-row">
                    <div class="sr-text">
                      <span class="sr-title">旅程模式</span>
                      <span class="sr-desc">自由巡航：不设目的地，随性开车溜达，全靠实时 GPS 与语音陪伴</span>
                    </div>
                    <div class="segmented-bar">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: newTripForm.route_mode === 'route' }"
                        @click="newTripForm.route_mode = 'route'"
                      >
                        目的地自驾
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: newTripForm.route_mode === 'cruise' }"
                        @click="newTripForm.route_mode = 'cruise'"
                      >
                        自由巡航
                      </button>
                    </div>
                  </div>
                  <div class="form-grid two">
                    <label class="form-field">
                      <span>新旅程名称</span>
                      <input
                        v-model.trim="newTripForm.trip_title"
                        type="text"
                        :placeholder="newTripForm.route_mode === 'cruise' ? '如：周末城市周边随便溜达' : '如：五一青甘大环线'"
                      />
                    </label>
                    <label class="form-field">
                      <span>座驾车型</span>
                      <input v-model.trim="newTripForm.vehicle_name" type="text" placeholder="如：坦克300 / Model Y" />
                    </label>
                    <label class="form-field">
                      <span>{{ newTripForm.route_mode === 'cruise' ? '出发地（可选）' : '起点城市' }}</span>
                      <input
                        v-model.trim="newTripForm.origin_name"
                        type="text"
                        :placeholder="newTripForm.route_mode === 'cruise' ? '如：西安（可不填）' : '如：西宁'"
                      />
                    </label>
                    <label v-if="newTripForm.route_mode !== 'cruise'" class="form-field">
                      <span>终点城市</span>
                      <input v-model.trim="newTripForm.destination_name" type="text" placeholder="如：敦煌" />
                    </label>
                    <div v-else class="form-field">
                      <span>目的地</span>
                      <div class="cruise-mode-note">
                        <HudIcon name="compass" :size="14" />
                        <span>无固定目的地 · 自由巡航</span>
                      </div>
                    </div>
                  </div>
                  <div class="sub-panel-foot">
                    <button type="button" class="btn-primary" @click="submitCreateTrip">
                      <HudIcon name="check" :size="14" />
                      <span>
                        {{ newTripForm.route_mode === 'cruise' ? '创建并开始自由巡航' : '创建并切换至该旅程' }}
                      </span>
                    </button>
                  </div>
                </div>

                <!-- 经典自驾路线模板 -->
                <div v-if="routeTemplates.length > 0" class="template-strip">
                  <span class="strip-label">快捷路线模板</span>
                  <div class="chip-list">
                    <button
                      v-for="rt in routeTemplates"
                      :key="rt.id"
                      type="button"
                      class="ghost-chip"
                      @click="applyRouteTemplate(rt.id)"
                    >
                      {{ rt.label.split(' (')[0] }}
                    </button>
                  </div>
                </div>
              </section>

              <!-- 分组 B: 当前路线参数 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>当前路线信息</h3>
                    <p>决定领航仪表显示的起终点、天数与里程基准</p>
                  </div>
                </div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">驾驶模式</span>
                    <span class="sr-desc">
                      {{
                        tripForm.route_mode === 'cruise'
                          ? '自由巡航：无固定目的地，仪表显示实时航向，不播报距终点里程，也不会误报偏航'
                          : '目的地自驾：按规划路线提供前方路书、距终点里程与补给预缓存'
                      }}
                    </span>
                  </div>
                  <div class="segmented-bar">
                    <button
                      type="button"
                      class="seg-btn"
                      :class="{ active: tripForm.route_mode !== 'cruise' }"
                      @click="setTripFormCruise(false)"
                    >
                      目的地自驾
                    </button>
                    <button
                      type="button"
                      class="seg-btn"
                      :class="{ active: tripForm.route_mode === 'cruise' }"
                      @click="setTripFormCruise(true)"
                    >
                      自由巡航
                    </button>
                  </div>
                </div>

                <div class="divider-line"></div>

                <div class="form-grid two">
                  <label class="form-field">
                    <span>旅程标题</span>
                    <input v-model.trim="tripForm.trip_title" type="text" />
                  </label>
                  <label class="form-field">
                    <span>座驾车型 / 昵称</span>
                    <input v-model.trim="tripForm.vehicle_name" type="text" placeholder="如：捷途旅行者 / 理想L7" />
                  </label>
                  <label class="form-field">
                    <span>{{ tripForm.route_mode === 'cruise' ? '出发地（可选）' : '出发起点' }}</span>
                    <input v-model.trim="tripForm.origin_name" type="text" />
                  </label>
                  <label v-if="tripForm.route_mode !== 'cruise'" class="form-field">
                    <span>目标终点</span>
                    <input v-model.trim="tripForm.destination_name" type="text" />
                  </label>
                  <div v-else class="form-field">
                    <span>目标终点</span>
                    <div class="cruise-mode-note">
                      <HudIcon name="compass" :size="14" />
                      <span>无固定目的地 · 自由巡航</span>
                    </div>
                  </div>
                  <label class="form-field">
                    <span>出发日期</span>
                    <input v-model.trim="tripForm.started_date" type="date" />
                  </label>
                  <label v-if="tripForm.route_mode !== 'cruise'" class="form-field">
                    <span>当前行程天数 (Day)</span>
                    <input v-model.number="tripForm.current_day" type="number" min="1" />
                  </label>
                  <label v-if="tripForm.route_mode !== 'cruise'" class="form-field full">
                    <span>路线概览（注入副驾全局记忆背景）</span>
                    <input v-model.trim="tripForm.route_summary" type="text" />
                  </label>
                </div>
              </section>

              <!-- 分组 C: 沿途离线补给预缓存 -->
              <section v-if="tripForm.route_mode !== 'cruise'" class="cfg-card row-card">
                <div class="row-card-info">
                  <h3>沿途 30km 离线补给包预缓存</h3>
                  <p>
                    出发前有网时一键拉取沿线加油站、快充桩、医院与气象底座，进入 L3 无人区断网可查
                    <strong v-if="corridorPoiStats.total_pois > 0" class="inline-highlight">
                      （当前已缓存 {{ corridorPoiStats.total_pois }} 处站点）
                    </strong>
                  </p>
                </div>
                <button
                  type="button"
                  class="btn-accent"
                  :disabled="prefetchingCorridor"
                  @click="prefetchRouteCorridorPack"
                >
                  <HudIcon name="download" :size="15" />
                  <span>{{ prefetchingCorridor ? '正在抓取…' : '预缓存补给包' }}</span>
                </button>
              </section>
            </template>

            <!-- ==================== 分页 2: 偏好与攻略 ==================== -->
            <template v-else-if="activeSection === 'persona'">
              <!-- 分组 0: 副驾名字与对主驾的称呼（全局档案 · 修改后热生效） -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>副驾名字与对你的称呼</h3>
                    <p>全局生效、保存即热更新：同步系统提示词、离线唤醒词、语音纠偏词库、手账署名与 HUD 标题，无需重启</p>
                  </div>
                  <span class="pill-tag cyan">当前：{{ companionIdentity.assistant_name }}</span>
                </div>

                <div class="form-grid one">
                  <div class="form-field">
                    <div class="field-head-row">
                      <span>
                        给副驾起个名字（2~8 个字，留空恢复默认「小豆」/ MOSS）
                        <template v-if="companionIdentity.moss_mode"> · 当前 MOSS 模式固定称为「MOSS」，昵称不生效</template>
                      </span>
                      <div class="inline-actions">
                        <button
                          v-for="preset in companionNamePresets"
                          :key="preset"
                          type="button"
                          class="btn-ghost-sm"
                          :class="{ active: companionForm.assistant_name === preset }"
                          :disabled="companionIdentity.moss_mode"
                          @click="companionForm.assistant_name = preset"
                        >
                          {{ preset }}
                        </button>
                      </div>
                    </div>
                    <input
                      v-model.trim="companionForm.assistant_name"
                      type="text"
                      maxlength="8"
                      :disabled="companionIdentity.moss_mode"
                      :placeholder="companionIdentity.moss_mode ? 'MOSS 模式下只称为 MOSS，切回其他形象/声线后恢复自定义昵称' : '例如：小满、阿藏、Luna（不能含退下/闭嘴/静音等语音控制词）'"
                    />
                  </div>

                  <div class="form-field">
                    <div class="field-head-row">
                      <span>它怎么称呼你（1~6 个字，留空则自然用“你”）</span>
                      <div class="inline-actions">
                        <button
                          v-for="preset in companionAddressPresets"
                          :key="preset"
                          type="button"
                          class="btn-ghost-sm"
                          :class="{ active: companionForm.driver_address === preset }"
                          @click="companionForm.driver_address = preset"
                        >
                          {{ preset }}
                        </button>
                      </div>
                    </div>
                    <input
                      v-model.trim="companionForm.driver_address"
                      type="text"
                      maxlength="6"
                      placeholder="例如：老周、哥、老板（MOSS 模式下默认称呼「驾驶员」）"
                    />
                  </div>

                  <div class="form-field">
                    <div class="field-head-row">
                      <span>称呼频率</span>
                    </div>
                    <div class="segmented-bar compact">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: companionForm.driver_address_mode === 'rare' }"
                        @click="companionForm.driver_address_mode = 'rare'"
                      >
                        偶尔叫一声
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: companionForm.driver_address_mode === 'often' }"
                        @click="companionForm.driver_address_mode = 'often'"
                      >
                        经常叫
                      </button>
                    </div>
                  </div>

                  <div class="form-field">
                    <div class="field-head-row">
                      <span>副驾怎么自称</span>
                    </div>
                    <div class="segmented-bar compact">
                      <button
                        v-for="opt in companionSelfRefOptions"
                        :key="opt.id"
                        type="button"
                        class="seg-btn"
                        :class="{ active: companionForm.assistant_self_ref === opt.id }"
                        @click="companionForm.assistant_self_ref = opt.id"
                      >
                        {{ opt.label }}
                      </button>
                    </div>
                  </div>
                </div>

                <div class="companion-preview-line">
                  <span class="companion-preview-tag">热生效预览</span>
                  <span class="companion-preview-text">{{ companionPreview }}</span>
                </div>
                <div v-if="companionIdentity.wake_words.length > 0" class="companion-wake-hint">
                  当前离线唤醒词：
                  <b v-for="w in companionIdentity.wake_words" :key="w">「{{ w }}」</b>
                </div>
                <div v-else-if="companionIdentity.moss_mode" class="companion-wake-hint">
                  当前为 MOSS 模式：固定称为 MOSS（数字人昵称不生效）、默认称呼「驾驶员」；自定义称呼仍会优先生效，切回其他形象/声线后自定义昵称自动恢复。
                </div>

                <div class="companion-actions">
                  <button
                    type="button"
                    class="btn-primary"
                    :disabled="savingCompanion"
                    @click="saveCompanionProfile(false)"
                  >
                    {{ savingCompanion ? '保存中…' : '保存并立即热生效' }}
                  </button>
                  <span class="companion-tip">也可以直接对副驾说「以后叫你小满」「叫我老周就行」</span>
                </div>
              </section>

              <!-- 分组 A: 行车陪伴行为开关 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>行车交互偏好</h3>
                    <p>调节副驾主动开口频率与智能感知辅助能力</p>
                  </div>
                </div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">副驾主动搭话频率</span>
                    <span class="sr-desc">控制非问答时段的主动路况提醒与看景闲聊密度</span>
                  </div>
                  <div class="segmented-bar">
                    <button
                      type="button"
                      class="seg-btn"
                      :class="{ active: tripForm.proactivity_level === 'quiet_guard' }"
                      @click="tripForm.proactivity_level = 'quiet_guard'"
                    >
                      安静领航
                    </button>
                    <button
                      type="button"
                      class="seg-btn"
                      :class="{ active: tripForm.proactivity_level === 'standard_buddy' }"
                      @click="tripForm.proactivity_level = 'standard_buddy'"
                    >
                      标准旅伴
                    </button>
                    <button
                      type="button"
                      class="seg-btn"
                      :class="{ active: tripForm.proactivity_level === 'lively_bestie' }"
                      @click="tripForm.proactivity_level = 'lively_bestie'"
                    >
                      热闹死党
                    </button>
                  </div>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">后台视觉观察哨 (Vision Scout)</span>
                    <span class="sr-desc">结合车速识别跟慢车共情、超车双帧夸赞、急刹关怀与沿途看景找话题</span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: tripForm.enable_vision_scout }"
                    role="switch"
                    :aria-checked="tripForm.enable_vision_scout"
                    @click="tripForm.enable_vision_scout = !tripForm.enable_vision_scout"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">跨天自动推进与编年史结算</span>
                    <span class="sr-desc">每日首次通电按日历自动归纳昨日《Day N 编年史》并切入新一天</span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: tripForm.auto_day_rollover }"
                    role="switch"
                    :aria-checked="tripForm.auto_day_rollover"
                    @click="tripForm.auto_day_rollover = !tripForm.auto_day_rollover"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>
              </section>

              <!-- 分组 B: 自定义人设与外部攻略库 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>专属人设与外部攻略知识库</h3>
                    <p>导入本地 .md / .txt 路书攻略后，副驾将按当前所处路段自动切片检索解答</p>
                  </div>
                  <span v-if="tripForm.custom_guide_doc.length > 0" class="pill-tag emerald tabular-nums">
                    已载入 {{ tripForm.custom_guide_doc.length }} 字
                  </span>
                </div>

                <div class="form-grid one">
                  <div class="form-field">
                    <div class="field-head-row">
                      <span>自定义人设附加提示（如对车主的称呼、聊天口味偏好）</span>
                      <label class="btn-ghost-sm">
                        <HudIcon name="book" :size="12" />
                        <span>导入文本</span>
                        <input
                          type="file"
                          accept=".md,.txt"
                          hidden
                          @change="(e) => handleTextFileImport(e, 'custom_persona_prompt')"
                        />
                      </label>
                    </div>
                    <textarea
                      v-model="tripForm.custom_persona_prompt"
                      rows="2"
                      placeholder="可选：例如“请称呼车主为老周，多聊地理历史典故与当地特色美食…”"
                    ></textarea>
                  </div>

                  <div class="form-field">
                    <div class="field-head-row">
                      <span>外部路线攻略 / 避坑路书全文（支持数万字 Markdown）</span>
                      <div class="inline-actions">
                        <button
                          v-if="tripForm.custom_guide_doc"
                          type="button"
                          class="text-danger-btn"
                          @click="tripForm.custom_guide_doc = ''"
                        >
                          清空
                        </button>
                        <label class="btn-ghost-sm">
                          <HudIcon name="book" :size="12" />
                          <span>导入攻略 (.md/.txt)</span>
                          <input
                            type="file"
                            accept=".md,.txt"
                            hidden
                            @change="(e) => handleTextFileImport(e, 'custom_guide_doc')"
                          />
                        </label>
                      </div>
                    </div>
                    <textarea
                      v-model="tripForm.custom_guide_doc"
                      rows="6"
                      placeholder="粘贴或导入自驾攻略全文（每日住宿推荐、观景机位、海拔注意事项），系统将自动建立本地离线切片索引…"
                    ></textarea>
                  </div>
                </div>
              </section>
            </template>

            <!-- ==================== 分页 2.5: 语音识别热词与发音词库 ==================== -->
            <template v-else-if="activeSection === 'vocab'">
              <!-- 分组 A: 语音识别专属热词（只填正确词，自动按拼音/平翘舌/前后鼻音纠偏） -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>语音识别专属热词（SenseVoice 同音自动纠偏）</h3>
                    <p>
                      直接添加容易被识别错的地名、人名、车名或英文专有词，系统会自动按拼音与平翘舌/前后鼻音纠正同音错字（无需重启，添加即刻生效）
                    </p>
                  </div>
                  <span class="pill-tag cyan tabular-nums">
                    已生效 {{ asrVocab.hotwords.length + asrVocab.route_hotword_count }} 词
                  </span>
                </div>

                <div class="vocab-input-bar">
                  <input
                    v-model="newHotwordsInput"
                    type="text"
                    class="vocab-flex-input"
                    placeholder="输入正确单词（支持逗号批量添加，如：南迦巴瓦，鲁朗石锅鸡，捷途旅行者，CarPlay）"
                    @keydown.enter="submitAddHotwords"
                  />
                  <button type="button" class="btn-primary" @click="submitAddHotwords">
                    <HudIcon name="plus" :size="14" />
                    <span>添加热词</span>
                  </button>
                </div>

                <div v-if="asrVocab.hotwords.length > 0" class="chip-list">
                  <span v-for="hw in asrVocab.hotwords" :key="hw" class="vocab-tag">
                    <span>{{ hw }}</span>
                    <button type="button" class="tag-del" title="移除该热词" @click="removeHotword(hw)">
                      <HudIcon name="close" :size="11" />
                    </button>
                  </span>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">自动将当前路线沿途地标与车型纳入识别热词</span>
                    <span class="sr-desc">
                      <template v-if="asrVocab.auto_route_hotwords && asrVocab.route_hotwords_sample.length > 0">
                        已自动激活 {{ asrVocab.route_hotword_count }} 个路线词：{{ asrVocab.route_hotwords_sample.slice(0, 8).join('、') }}…
                      </template>
                      <template v-else>
                        开启后，切换路线或口头改道时自动识别沿线垭口与市县名称
                      </template>
                    </span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: asrVocab.auto_route_hotwords }"
                    @click="toggleAutoRouteHotwords"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>
              </section>

              <!-- 分组 B: 定向错词替换（针对不同音或中英混读的固定错词） -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>定向错词替换（错词 → 正确词）</h3>
                    <p>针对读音不完全相同或中英音译的顽固识别错误（例如把「小豆」听成「小度」、把「MOSS」听成「莫斯」）</p>
                  </div>
                </div>

                <div class="pair-input-bar">
                  <input
                    v-model.trim="newWrongWord"
                    type="text"
                    placeholder="常被识别错的字词（如：小度 / 莫斯）"
                    @keydown.enter="submitAddReplacement"
                  />
                  <span class="pair-arrow">→</span>
                  <input
                    v-model.trim="newRightWord"
                    type="text"
                    placeholder="期望替换成的正确词（如：小豆 / MOSS）"
                    @keydown.enter="submitAddReplacement"
                  />
                  <button type="button" class="btn-accent" @click="submitAddReplacement">
                    <HudIcon name="plus" :size="14" />
                    <span>添加替换</span>
                  </button>
                </div>

                <div v-if="Object.keys(asrVocab.replacements).length > 0" class="chip-list">
                  <span
                    v-for="(rightVal, wrongKey) in asrVocab.replacements"
                    :key="wrongKey"
                    class="vocab-tag pair"
                  >
                    <span class="wrong-txt">{{ wrongKey }}</span>
                    <span class="pair-arrow-sm">→</span>
                    <strong>{{ rightVal }}</strong>
                    <button
                      type="button"
                      class="tag-del"
                      title="删除该替换规则"
                      @click="removeReplacement(String(wrongKey))"
                    >
                      <HudIcon name="close" :size="11" />
                    </button>
                  </span>
                </div>
              </section>

              <!-- 分组 C: 实时识别纠偏试测 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>纠偏效果实时试测</h3>
                    <p>输入一句平时容易被识别错的话，立即检验当前词库的纠偏输出</p>
                  </div>
                </div>

                <div class="vocab-input-bar">
                  <input
                    v-model="testSampleInput"
                    type="text"
                    class="vocab-flex-input"
                    placeholder="输入含错别字的测试句子…"
                    @keydown.enter="runAsrVocabTest"
                  />
                  <button type="button" class="btn-secondary" @click="runAsrVocabTest">
                    <HudIcon name="zap" :size="14" />
                    <span>测试纠偏</span>
                  </button>
                </div>

                <div v-if="testSampleOutput" class="slot-test-result ok">
                  纠偏输出：<strong>{{ testSampleOutput }}</strong>
                </div>
              </section>

              <!-- 分组 D: 副驾语音合成多音字读音修正 (TTS) -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>副驾播报多音字注音（仅改读音，不改屏幕字幕）</h3>
                    <p>已内置 {{ ttsLexicon.builtin_count }} 条地名与控车多音字（如 川藏→川葬、折多山→哲多山、刹车→沙车），可在此补充</p>
                  </div>
                </div>

                <div class="pair-input-bar">
                  <input
                    v-model.trim="newTtsWord"
                    type="text"
                    placeholder="屏幕显示原词（如：六安）"
                    @keydown.enter="submitTtsPron(false)"
                  />
                  <span class="pair-arrow">读作</span>
                  <input
                    v-model.trim="newTtsPron"
                    type="text"
                    placeholder="同音注音词（如：陆安）"
                    @keydown.enter="submitTtsPron(false)"
                  />
                  <button type="button" class="btn-secondary" @click="submitTtsPron(true)">
                    <HudIcon name="volume" :size="14" />
                    <span>保存并试听</span>
                  </button>
                </div>

                <div v-if="Object.keys(ttsLexicon.custom_entries).length > 0" class="chip-list">
                  <span
                    v-for="(pronVal, origWord) in ttsLexicon.custom_entries"
                    :key="origWord"
                    class="vocab-tag"
                  >
                    <strong>{{ origWord }}</strong>
                    <span class="pair-arrow-sm">读作</span>
                    <span>{{ pronVal }}</span>
                    <button
                      type="button"
                      class="tag-del"
                      title="删除自定义读音"
                      @click="removeTtsPron(String(origWord))"
                    >
                      <HudIcon name="close" :size="11" />
                    </button>
                  </span>
                </div>
              </section>
            </template>

            <!-- ==================== 分页 3: 黑匣子存储与发车初始化 ==================== -->
            <template v-else-if="activeSection === 'archive'">
              <!-- 存储指标概览三联卡 -->
              <div class="stat-tiles tabular-nums">
                <div class="stat-tile">
                  <span class="st-label">归档磁盘可用空间</span>
                  <strong class="st-val">{{ archiveInfo.disk_free_gb }} <small>GB</small></strong>
                  <span class="st-sub">目录：{{ archiveInfo.effective_archive_dir }}</span>
                </div>
                <div class="stat-tile">
                  <span class="st-label">高密 GPS 轨迹点</span>
                  <strong class="st-val cyan">{{ archiveInfo.today_gps_points }}</strong>
                  <span class="st-sub">累计 {{ archiveInfo.total_gps_points }} 点（弯道 1s 加密）</span>
                </div>
                <div class="stat-tile">
                  <span class="st-label">静默延时摄影底片</span>
                  <strong class="st-val amber">{{ archiveInfo.today_timelapse_count }}</strong>
                  <span class="st-sub">累计 {{ archiveInfo.total_timelapse_count }} 张（0 Token 消耗）</span>
                </div>
              </div>

              <!-- 采集参数设置 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>轨迹与延时采集策略</h3>
                    <p>停车满 3 分钟自动休眠防冗余，驶入禁拍检查站围栏自动静默停拍</p>
                  </div>
                </div>

                <div class="form-grid two">
                  <label class="form-field">
                    <span>自定义大硬盘归档目录（留空默认 data/trips）</span>
                    <input v-model.trim="tripForm.archive_dir" type="text" placeholder="如 D:\RoadTripArchive" />
                  </label>
                  <label class="form-field">
                    <span>低空间循环保护阈值 (GB)</span>
                    <input
                      v-model.number="tripForm.timelapse_min_free_gb"
                      type="number"
                      min="0.5"
                      max="30"
                      step="0.5"
                    />
                  </label>
                  <label class="form-field">
                    <span>巡航 GPS 记录密度</span>
                    <select v-model.number="tripForm.gps_dense_interval_sec">
                      <option :value="1.5">极高密 1.5 秒/点（弯道 1s）</option>
                      <option :value="2.5">高密 2.5 秒/点（推荐 · 弯道 1s）</option>
                      <option :value="5.0">标准 5.0 秒/点（弯道 1s）</option>
                      <option :value="10.0">省空间 10 秒/点</option>
                    </select>
                  </label>
                  <label class="form-field">
                    <span>后台静默延时拍照间隔</span>
                    <select v-model.number="tripForm.timelapse_interval_sec">
                      <option :value="0">关闭延时抓拍</option>
                      <option :value="10">每 10 秒存一张 1080p</option>
                      <option :value="20">每 20 秒存一张（推荐）</option>
                      <option :value="30">每 30 秒存一张</option>
                      <option :value="60">每 60 秒存一张</option>
                    </select>
                  </label>
                  <label class="form-field full">
                    <span>延时抓拍镜头机位</span>
                    <select v-model="tripForm.timelapse_camera_mode">
                      <option value="front">仅正前挡主镜头 (front)</option>
                      <option value="cycle_all">多机位自动轮巡（正前挡 + 左右侧窗）</option>
                    </select>
                  </label>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">自动过滤夜间无路灯 / 长暗隧道全黑废片</span>
                    <span class="sr-desc">节省硬盘空间，避免合成延时 MP4 视频时出现黑屏闪烁</span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: tripForm.timelapse_skip_dark }"
                    role="switch"
                    :aria-checked="tripForm.timelapse_skip_dark"
                    @click="tripForm.timelapse_skip_dark = !tripForm.timelapse_skip_dark"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>
              </section>

              <!-- 正式发车初始化清理区 -->
              <section class="cfg-card danger-card">
                <div class="row-card-info">
                  <h3>正式发车初始化（清空测试数据）</h3>
                  <p>清空当前旅程下的测试对话、手账、时间轴与仿真轨迹并重置为 Day 1；已录声纹与模型密钥 100% 保留</p>
                </div>

                <button
                  v-if="!confirmResetStep"
                  type="button"
                  class="btn-warn"
                  @click="confirmResetStep = true"
                >
                  <HudIcon name="trash" :size="14" />
                  <span>清空测试数据</span>
                </button>
                <div v-else class="confirm-pill-group">
                  <button
                    type="button"
                    class="btn-danger"
                    :disabled="resettingTrip"
                    @click="executeDepartureReset"
                  >
                    {{ resettingTrip ? '正在重置…' : '确认重置为 Day 1' }}
                  </button>
                  <button type="button" class="btn-secondary" @click="confirmResetStep = false">
                    取消
                  </button>
                </div>
              </section>
            </template>

            <!-- ==================== 分页 4: 多 AI 连接池与 5 场景路由 ==================== -->
            <template v-else-if="activeSection === 'models'">
              <LlmUsage class="cfg-card" />
              <!-- 模块 A: 多 AI 大模型连接池管理 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>AI 大模型连接池（支持添加多个云端 / 局域网 / 本机连接）</h3>
                    <p>可同时添加多个不同平台 API 或多台 Ollama 主机，下方各场景可直接下拉绑定不同连接与模型</p>
                  </div>
                  <button
                    type="button"
                    class="btn-accent"
                    @click="showConnEditor && !connDraft.id ? (showConnEditor = false) : openNewConnectionEditor()"
                  >
                    <HudIcon :name="showConnEditor && !connDraft.id ? 'close' : 'plus'" :size="14" />
                    <span>{{ showConnEditor && !connDraft.id ? '收起表单' : '添加 AI 连接' }}</span>
                  </button>
                </div>

                <!-- 已保存的 AI 连接卡片列表 -->
                <div v-if="connections.length > 0" class="conn-grid">
                  <div
                    v-for="conn in connections"
                    :key="conn.id"
                    class="conn-item"
                    :class="{ editing: showConnEditor && connDraft.id === conn.id }"
                  >
                    <div class="conn-item-top">
                      <div class="conn-title-wrap">
                        <HudIcon :name="conn.is_local ? 'shield' : 'cloud'" :size="15" class="conn-icon" />
                        <strong>{{ conn.name }}</strong>
                        <span class="pill-tag" :class="conn.is_local ? 'emerald' : 'cyan'">
                          {{ conn.is_local ? '本地 / 局域网' : '云端 API' }}
                        </span>
                        <span v-if="conn.supports_vision" class="pill-tag">多模态看图</span>
                        <span
                          class="pill-tag"
                          :class="conn.has_api_key ? 'emerald' : 'warn-pill'"
                        >
                          {{ conn.is_local ? '免密钥' : conn.has_api_key ? `密钥 ${conn.api_key_masked}` : '待填密钥' }}
                        </span>
                      </div>

                      <div class="inline-actions">
                        <button
                          type="button"
                          class="btn-test"
                          :disabled="connFetchingId === conn.id"
                          title="从该接口拉取最新可用模型列表"
                          @click="fetchModelsForConnection(conn.id, false)"
                        >
                          <HudIcon name="refresh" :size="12" />
                          <span>{{ connFetchingId === conn.id ? '拉取中…' : '拉取模型' }}</span>
                        </button>
                        <button
                          type="button"
                          class="btn-test"
                          :disabled="connRowTests[conn.id]?.testing"
                          @click="testConnectionItem(conn.id, false)"
                        >
                          <HudIcon name="zap" :size="12" />
                          <span>测速</span>
                        </button>
                        <button
                          type="button"
                          class="btn-test"
                          @click="openEditConnectionEditor(conn)"
                        >
                          <HudIcon name="edit" :size="12" />
                          <span>编辑</span>
                        </button>
                        <template v-if="connections.length > 1">
                          <button
                            v-if="confirmDeleteConnId !== conn.id"
                            type="button"
                            class="btn-test danger-hover"
                            title="删除该连接"
                            @click="confirmDeleteConnId = conn.id"
                          >
                            <HudIcon name="trash" :size="12" />
                          </button>
                          <template v-else>
                            <button
                              type="button"
                              class="btn-danger btn-xs"
                              @click="deleteConnectionItem(conn.id)"
                            >
                              确认删除
                            </button>
                            <button
                              type="button"
                              class="btn-test"
                              @click="confirmDeleteConnId = ''"
                            >
                              取消
                            </button>
                          </template>
                        </template>
                      </div>
                    </div>

                    <div class="conn-meta-line">
                      <code>{{ conn.base_url }}</code>
                      <span v-if="conn.models.length > 0" class="conn-models-preview">
                        默认: <strong>{{ conn.default_model || conn.models[0] }}</strong>
                        <small v-if="conn.models.length > 1">（共 {{ conn.models.length }} 个候选模型）</small>
                      </span>
                    </div>

                    <div
                      v-if="connRowTests[conn.id]?.text"
                      class="slot-test-result"
                      :class="{ ok: connRowTests[conn.id]?.ok, fail: connRowTests[conn.id]?.ok === false }"
                    >
                      {{ stripEmoji(connRowTests[conn.id]?.text) }}
                    </div>
                  </div>
                </div>

                <!-- 内联新建 / 编辑 AI 连接面板 -->
                <div v-if="showConnEditor" class="sub-panel">
                  <div class="field-head-row">
                    <strong>{{ connDraft.id ? `编辑连接：${connDraft.name}` : '新增 AI 大模型连接' }}</strong>
                    <button type="button" class="text-danger-btn" @click="showConnEditor = false">关闭</button>
                  </div>

                  <div v-if="templates.length > 0" class="template-strip">
                    <span class="strip-label">快捷套用厂商模板</span>
                    <div class="chip-list">
                      <button
                        v-for="tpl in templates"
                        :key="tpl.id"
                        type="button"
                        class="ghost-chip"
                        :title="tpl.hint"
                        @click="applyTemplateToConnDraft(tpl)"
                      >
                        {{ tpl.label }}
                      </button>
                    </div>
                  </div>

                  <div class="form-grid two">
                    <label class="form-field">
                      <span>连接名称（便于下方场景选择区分）</span>
                      <input
                        v-model.trim="connDraft.name"
                        type="text"
                        placeholder="如：DeepSeek 对话主力 / 家里4090 Ollama / 百炼视觉"
                      />
                    </label>
                    <label class="form-field">
                      <span>接口地址 (Base URL，OpenAI /v1 兼容)</span>
                      <input
                        v-model.trim="connDraft.base_url"
                        type="text"
                        placeholder="https://.../v1 或 http://192.168.1.x:11434/v1"
                      />
                    </label>

                    <div class="form-field full">
                      <div class="field-head-row">
                        <span>API Key（本机或局域网 Ollama 可留空）</span>
                        <button
                          v-if="connDraft.has_api_key"
                          type="button"
                          class="text-danger-btn"
                          @click="connDraft.clear_api_key = true; connDraft.has_api_key = false; connDraft.api_key = ''"
                        >
                          清空已存密钥
                        </button>
                      </div>
                      <input
                        v-model.trim="connDraft.api_key"
                        type="password"
                        autocomplete="off"
                        :placeholder="
                          connDraft.clear_api_key
                            ? '保存后将清空密钥，也可直接粘贴新 Key'
                            : connDraft.has_api_key && connDraft.api_key_masked
                              ? `已存密钥 ${connDraft.api_key_masked}（留空保持不变，输入新 Key 覆盖）`
                              : '粘贴 API Key (sk-...)；本地 Ollama 免填'
                        "
                        @input="connDraft.clear_api_key = false"
                      />
                    </div>

                    <div class="form-field">
                      <div class="field-head-row">
                        <span>默认首选模型 (Default Model)</span>
                        <button
                          type="button"
                          class="btn-ghost-sm"
                          :disabled="connFetchingId === '__draft__'"
                          @click="fetchModelsForConnection('', true)"
                        >
                          <HudIcon name="refresh" :size="12" />
                          <span>{{ connFetchingId === '__draft__' ? '正在拉取…' : '从接口拉取模型列表' }}</span>
                        </button>
                      </div>
                      <input
                        v-model.trim="connDraft.default_model"
                        type="text"
                        placeholder="如 qwen-vl-plus / deepseek-chat / qwen3.5:4b"
                      />
                    </div>

                    <label class="form-field">
                      <span>该连接下的常用候选模型（逗号分隔，方便不同场景切换）</span>
                      <input
                        v-model="connDraft.extra_models_input"
                        type="text"
                        placeholder="如 qwen-plus, qwen-vl-max, qwen-turbo"
                      />
                    </label>
                  </div>

                  <div v-if="connDraft.models.length > 0" class="template-strip">
                    <span class="strip-label">点击设为默认模型</span>
                    <div class="chip-list">
                      <button
                        v-for="m in connDraft.models.slice(0, 24)"
                        :key="m"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: connDraft.default_model === m }"
                        @click="connDraft.default_model = m"
                      >
                        {{ m }}
                      </button>
                    </div>
                  </div>

                  <div class="setting-row compact-top">
                    <div class="sr-text">
                      <span class="sr-title">该连接支持多模态图片理解 (Vision)</span>
                      <span class="sr-desc">开启后可用于「拍照看景」与「视觉观察哨」场景</span>
                    </div>
                    <button
                      type="button"
                      class="ui-switch"
                      :class="{ on: connDraft.supports_vision }"
                      @click="connDraft.supports_vision = !connDraft.supports_vision"
                    >
                      <span class="ui-switch-knob"></span>
                    </button>
                  </div>

                  <div
                    v-if="connDraftTest.text"
                    class="slot-test-result"
                    :class="{ ok: connDraftTest.ok, fail: connDraftTest.ok === false }"
                  >
                    {{ stripEmoji(connDraftTest.text) }}
                  </div>

                  <div class="sub-panel-foot gap-row">
                    <button
                      type="button"
                      class="btn-secondary"
                      :disabled="connDraftTest.testing"
                      @click="testConnectionItem('', true)"
                    >
                      <HudIcon name="zap" :size="14" />
                      <span>{{ connDraftTest.testing ? '测速中…' : '测试连接' }}</span>
                    </button>
                    <button
                      type="button"
                      class="btn-primary"
                      :disabled="connSaving"
                      @click="saveConnectionDraft"
                    >
                      <HudIcon name="check" :size="14" />
                      <span>{{ connSaving ? '保存中…' : '保存该 AI 连接' }}</span>
                    </button>
                  </div>
                </div>
              </section>

              <!-- 顶部三套一键省钱方案卡 -->
              <div class="preset-cards">
                <button
                  type="button"
                  class="preset-card"
                  :class="{ active: activeMacroPreset === 'unified_single' }"
                  @click="applyMacroPreset('unified_single')"
                >
                  <div class="pc-top">
                    <HudIcon name="sparkles" :size="15" />
                    <strong>单全模态全包</strong>
                  </div>
                  <span>主对话选多模态连接兼顾看图，慢脑与观察哨走离线底座</span>
                </button>

                <button
                  type="button"
                  class="preset-card"
                  :class="{ active: activeMacroPreset === 'cost_split' }"
                  @click="applyMacroPreset('cost_split')"
                >
                  <div class="pc-top">
                    <HudIcon name="wallet" :size="15" />
                    <strong>多连接场景混搭</strong>
                  </div>
                  <span>聊天、看图、慢脑、观察哨各自绑定最合适的连接与模型</span>
                </button>

                <button
                  type="button"
                  class="preset-card"
                  :class="{ active: activeMacroPreset === 'pure_local' }"
                  @click="applyMacroPreset('pure_local')"
                >
                  <div class="pc-top">
                    <HudIcon name="shield" :size="15" />
                    <strong>纯本地零费用</strong>
                  </div>
                  <span>全部 5 大场景均走离线 Ollama 连接，零云端账单</span>
                </button>
              </div>

              <!-- 槽位 1: 高频对话主脑 -->
              <section class="cfg-card slot-box">
                <div class="slot-bar">
                  <div class="slot-meta">
                    <span class="slot-index">01</span>
                    <div>
                      <div class="slot-heading">
                        <strong>日常对话与控车工具</strong>
                        <span class="pill-tag cyan">高频主力</span>
                      </div>
                      <p>负责语音问答、动态改路线、随口记账、条件提醒与时间轴回溯</p>
                    </div>
                  </div>

                  <div class="slot-controls">
                    <div class="segmented-bar compact">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.chat.mode === 'cloud' }"
                        @click="form.chat.mode = 'cloud'"
                      >
                        指定 AI 连接
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.chat.mode === 'local_only' }"
                        @click="form.chat.mode = 'local_only'"
                      >
                        跟随离线底座
                      </button>
                    </div>
                    <button
                      type="button"
                      class="btn-test"
                      :disabled="slotTests.chat.testing"
                      @click="testSlot('chat')"
                    >
                      <HudIcon name="zap" :size="13" />
                      <span>测速</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="slotTests.chat.text"
                  class="slot-test-result"
                  :class="{ ok: slotTests.chat.ok, fail: slotTests.chat.ok === false }"
                >
                  {{ stripEmoji(slotTests.chat.text) }}
                </div>

                <template v-if="form.chat.mode === 'cloud'">
                  <div class="form-grid two">
                    <label class="form-field">
                      <span>选择 AI 连接</span>
                      <select v-model="form.chat.connection_id" @change="onSlotConnectionChange('chat')">
                        <option value="">-- 手动直填参数 --</option>
                        <option v-for="c in connections" :key="c.id" :value="c.id">
                          {{ c.name }} ({{ c.is_local ? '本地' : '云端' }} · {{ c.default_model || c.base_url }})
                        </option>
                      </select>
                    </label>
                    <label class="form-field">
                      <span>指定模型名称 (Model ID)</span>
                      <input v-model.trim="form.chat.model" type="text" placeholder="如 deepseek-chat / qwen-vl-plus" />
                    </label>
                  </div>

                  <div v-if="modelsForConnection(form.chat.connection_id).length > 0" class="template-strip">
                    <span class="strip-label">快捷选模型</span>
                    <div class="chip-list">
                      <button
                        v-for="m in modelsForConnection(form.chat.connection_id).slice(0, 18)"
                        :key="m"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: form.chat.model === m }"
                        @click="form.chat.model = m"
                      >
                        {{ m }}
                      </button>
                    </div>
                  </div>

                  <div v-if="!form.chat.connection_id" class="form-grid two">
                    <label class="form-field">
                      <span>接口地址 (Base URL)</span>
                      <input v-model.trim="form.chat.base_url" type="text" placeholder="https://.../v1" />
                    </label>
                    <div class="form-field">
                      <div class="field-head-row">
                        <span>API Key</span>
                        <button
                          v-if="form.chat.has_api_key"
                          type="button"
                          class="text-danger-btn"
                          @click="markClearKey('chat')"
                        >
                          清空已存密钥
                        </button>
                      </div>
                      <input
                        v-model.trim="form.chat.api_key"
                        type="password"
                        autocomplete="off"
                        :placeholder="keyPlaceholder('chat')"
                        @input="form.chat.clear_api_key = false"
                      />
                    </div>
                  </div>

                  <div class="setting-row compact-top">
                    <div class="sr-text">
                      <span class="sr-title">该模型原生支持图片理解</span>
                      <span class="sr-desc">开启后，「拍照看景」可直接复用本场景连接与模型</span>
                    </div>
                    <button
                      type="button"
                      class="ui-switch"
                      :class="{ on: form.chat.supports_vision }"
                      @click="form.chat.supports_vision = !form.chat.supports_vision"
                    >
                      <span class="ui-switch-knob"></span>
                    </button>
                  </div>
                </template>
              </section>

              <!-- 槽位 2: 车窗主动拍照看图 -->
              <section class="cfg-card slot-box">
                <div class="slot-bar">
                  <div class="slot-meta">
                    <span class="slot-index">02</span>
                    <div>
                      <div class="slot-heading">
                        <strong>车窗拍照识景与路况</strong>
                        <span class="pill-tag">按需触发</span>
                      </div>
                      <p>仅在点击「拍窗外」或口头要求看图时调用；L2 弱网自动转交离线底座</p>
                    </div>
                  </div>

                  <div class="slot-controls">
                    <div class="segmented-bar compact">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.vision.mode === 'inherit_chat' }"
                        @click="form.vision.mode = 'inherit_chat'"
                      >
                        复用主对话
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.vision.mode === 'custom' }"
                        @click="form.vision.mode = 'custom'"
                      >
                        指定 AI 连接
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.vision.mode === 'local_only' }"
                        @click="form.vision.mode = 'local_only'"
                      >
                        跟随离线底座
                      </button>
                    </div>
                    <button
                      type="button"
                      class="btn-test"
                      :disabled="slotTests.vision.testing"
                      @click="testSlot('vision')"
                    >
                      <HudIcon name="zap" :size="13" />
                      <span>测速</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="slotTests.vision.text"
                  class="slot-test-result"
                  :class="{ ok: slotTests.vision.ok, fail: slotTests.vision.ok === false }"
                >
                  {{ stripEmoji(slotTests.vision.text) }}
                </div>

                <template v-if="form.vision.mode === 'custom'">
                  <div class="form-grid two">
                    <label class="form-field">
                      <span>选择视觉 AI 连接</span>
                      <select v-model="form.vision.connection_id" @change="onSlotConnectionChange('vision')">
                        <option value="">-- 手动直填参数 --</option>
                        <option v-for="c in connections" :key="c.id" :value="c.id">
                          {{ c.name }} ({{ c.is_local ? '本地' : '云端' }} · {{ c.default_model || c.base_url }})
                        </option>
                      </select>
                    </label>
                    <label class="form-field">
                      <span>指定视觉模型名称</span>
                      <input v-model.trim="form.vision.model" type="text" placeholder="如 qwen-vl-max / glm-4v-flash" />
                    </label>
                  </div>

                  <div v-if="modelsForConnection(form.vision.connection_id).length > 0" class="template-strip">
                    <span class="strip-label">快捷选模型</span>
                    <div class="chip-list">
                      <button
                        v-for="m in modelsForConnection(form.vision.connection_id).slice(0, 18)"
                        :key="m"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: form.vision.model === m }"
                        @click="form.vision.model = m"
                      >
                        {{ m }}
                      </button>
                    </div>
                  </div>

                  <div v-if="!form.vision.connection_id" class="form-grid two">
                    <label class="form-field">
                      <span>视觉接口地址 (Base URL)</span>
                      <input v-model.trim="form.vision.base_url" type="text" placeholder="https://.../v1" />
                    </label>
                    <div class="form-field">
                      <div class="field-head-row">
                        <span>API Key（同平台可留空共用）</span>
                        <button
                          v-if="form.vision.has_api_key"
                          type="button"
                          class="text-danger-btn"
                          @click="markClearKey('vision')"
                        >
                          清空独立密钥
                        </button>
                      </div>
                      <input
                        v-model.trim="form.vision.api_key"
                        type="password"
                        autocomplete="off"
                        :placeholder="keyPlaceholder('vision', true)"
                        @input="form.vision.clear_api_key = false"
                      />
                    </div>
                  </div>
                </template>
              </section>

              <!-- 槽位 3: 慢脑后台提炼 -->
              <section class="cfg-card slot-box">
                <div class="slot-bar">
                  <div class="slot-meta">
                    <span class="slot-index">03</span>
                    <div>
                      <div class="slot-heading">
                        <strong>后台慢脑与每日编年史</strong>
                        <span class="pill-tag emerald">推荐本地或免费小模型</span>
                      </div>
                      <p>空闲时静默归纳共同记忆与每日总结，对延迟不敏感</p>
                    </div>
                  </div>

                  <div class="slot-controls">
                    <div class="segmented-bar compact">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.background.mode === 'local_only' }"
                        @click="form.background.mode = 'local_only'"
                      >
                        跟随离线底座
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.background.mode === 'inherit_chat' }"
                        @click="form.background.mode = 'inherit_chat'"
                      >
                        复用主对话
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.background.mode === 'custom' }"
                        @click="form.background.mode = 'custom'"
                      >
                        指定 AI 连接
                      </button>
                    </div>
                    <button
                      type="button"
                      class="btn-test"
                      :disabled="slotTests.background.testing"
                      @click="testSlot('background')"
                    >
                      <HudIcon name="zap" :size="13" />
                      <span>测速</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="slotTests.background.text"
                  class="slot-test-result"
                  :class="{ ok: slotTests.background.ok, fail: slotTests.background.ok === false }"
                >
                  {{ stripEmoji(slotTests.background.text) }}
                </div>

                <template v-if="form.background.mode === 'custom'">
                  <div class="form-grid two">
                    <label class="form-field">
                      <span>选择后台 AI 连接</span>
                      <select v-model="form.background.connection_id" @change="onSlotConnectionChange('background')">
                        <option value="">-- 手动直填参数 --</option>
                        <option v-for="c in connections" :key="c.id" :value="c.id">
                          {{ c.name }} ({{ c.is_local ? '本地' : '云端' }} · {{ c.default_model || c.base_url }})
                        </option>
                      </select>
                    </label>
                    <label class="form-field">
                      <span>指定轻量模型名称</span>
                      <input v-model.trim="form.background.model" type="text" placeholder="如 glm-4-flash / qwen-turbo" />
                    </label>
                  </div>

                  <div v-if="modelsForConnection(form.background.connection_id).length > 0" class="template-strip">
                    <span class="strip-label">快捷选模型</span>
                    <div class="chip-list">
                      <button
                        v-for="m in modelsForConnection(form.background.connection_id).slice(0, 18)"
                        :key="m"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: form.background.model === m }"
                        @click="form.background.model = m"
                      >
                        {{ m }}
                      </button>
                    </div>
                  </div>

                  <div v-if="!form.background.connection_id" class="form-grid two">
                    <label class="form-field">
                      <span>后台接口地址 (Base URL)</span>
                      <input v-model.trim="form.background.base_url" type="text" placeholder="https://.../v1" />
                    </label>
                    <div class="form-field">
                      <div class="field-head-row">
                        <span>API Key</span>
                        <button
                          v-if="form.background.has_api_key"
                          type="button"
                          class="text-danger-btn"
                          @click="markClearKey('background')"
                        >
                          清空独立密钥
                        </button>
                      </div>
                      <input
                        v-model.trim="form.background.api_key"
                        type="password"
                        autocomplete="off"
                        :placeholder="keyPlaceholder('background', true)"
                        @input="form.background.clear_api_key = false"
                      />
                    </div>
                  </div>
                </template>
              </section>

              <!-- 槽位 4: 视觉观察哨 -->
              <section class="cfg-card slot-box">
                <div class="slot-bar">
                  <div class="slot-meta">
                    <span class="slot-index">04</span>
                    <div>
                      <div class="slot-heading">
                        <strong>后台视觉观察哨 (Vision Scout)</strong>
                        <span class="pill-tag emerald">推荐本地多模态</span>
                      </div>
                      <p>跟慢车、超车完成双帧对比与沿途定时看景研判</p>
                    </div>
                  </div>

                  <div class="slot-controls">
                    <div class="segmented-bar compact">
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.scout.mode === 'local_only' }"
                        @click="form.scout.mode = 'local_only'"
                      >
                        本机多模态
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.scout.mode === 'inherit_chat' }"
                        @click="form.scout.mode = 'inherit_chat'"
                      >
                        复用主对话
                      </button>
                      <button
                        type="button"
                        class="seg-btn"
                        :class="{ active: form.scout.mode === 'custom' }"
                        @click="form.scout.mode = 'custom'"
                      >
                        指定 AI 连接
                      </button>
                    </div>
                    <button
                      type="button"
                      class="btn-test"
                      :disabled="slotTests.scout.testing"
                      @click="testSlot('scout')"
                    >
                      <HudIcon name="zap" :size="13" />
                      <span>测速</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="slotTests.scout.text"
                  class="slot-test-result"
                  :class="{ ok: slotTests.scout.ok, fail: slotTests.scout.ok === false }"
                >
                  {{ stripEmoji(slotTests.scout.text) }}
                </div>

                <template v-if="form.scout.mode === 'local_only'">
                  <div class="inline-local-row">
                    <span class="strip-label">观察哨本地模型</span>
                    <div v-if="installedLocalModels.length > 0" class="chip-list">
                      <button
                        v-for="mName in installedLocalModels"
                        :key="mName"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: form.scout.model === mName }"
                        @click="form.scout.model = mName"
                      >
                        {{ mName }}
                      </button>
                    </div>
                    <input
                      v-model.trim="form.scout.model"
                      class="compact-input"
                      type="text"
                      placeholder="qwen3.5:4b"
                    />
                  </div>
                </template>

                <template v-else-if="form.scout.mode === 'custom'">
                  <div class="form-grid two">
                    <label class="form-field">
                      <span>选择观察哨 AI 连接</span>
                      <select v-model="form.scout.connection_id" @change="onSlotConnectionChange('scout')">
                        <option value="">-- 手动直填参数 --</option>
                        <option v-for="c in connections" :key="c.id" :value="c.id">
                          {{ c.name }} ({{ c.is_local ? '本地' : '云端' }} · {{ c.default_model || c.base_url }})
                        </option>
                      </select>
                    </label>
                    <label class="form-field">
                      <span>指定视觉模型名</span>
                      <input v-model.trim="form.scout.model" type="text" placeholder="如 glm-4v-flash / qwen3.5:9b" />
                    </label>
                  </div>

                  <div v-if="modelsForConnection(form.scout.connection_id).length > 0" class="template-strip">
                    <span class="strip-label">快捷选模型</span>
                    <div class="chip-list">
                      <button
                        v-for="m in modelsForConnection(form.scout.connection_id).slice(0, 18)"
                        :key="m"
                        type="button"
                        class="ghost-chip"
                        :class="{ active: form.scout.model === m }"
                        @click="form.scout.model = m"
                      >
                        {{ m }}
                      </button>
                    </div>
                  </div>
                </template>
              </section>

              <!-- 槽位 5: L3 离线保底引擎 -->
              <section class="cfg-card slot-box">
                <div class="slot-bar">
                  <div class="slot-meta">
                    <span class="slot-index">05</span>
                    <div>
                      <div class="slot-heading">
                        <strong>L3 无人区断网与超时熔断底座</strong>
                        <span class="pill-tag cyan">100% 离线保底</span>
                      </div>
                      <p>隧道无信号或云端首包超时自动无缝接管（选择本机或局域网 Ollama 连接）</p>
                    </div>
                  </div>

                  <div class="slot-controls">
                    <button
                      type="button"
                      class="btn-test"
                      :disabled="slotTests.offline.testing"
                      @click="testSlot('offline')"
                    >
                      <HudIcon name="zap" :size="13" />
                      <span>测速</span>
                    </button>
                  </div>
                </div>

                <div
                  v-if="slotTests.offline.text"
                  class="slot-test-result"
                  :class="{ ok: slotTests.offline.ok, fail: slotTests.offline.ok === false }"
                >
                  {{ stripEmoji(slotTests.offline.text) }}
                </div>

                <div class="form-grid three">
                  <label class="form-field">
                    <span>绑定离线推理连接</span>
                    <select v-model="form.offline.connection_id" @change="onSlotConnectionChange('offline')">
                      <option value="">-- 手动填写本地地址 --</option>
                      <option v-for="c in connections" :key="c.id" :value="c.id">
                        {{ c.name }} ({{ c.base_url }})
                      </option>
                    </select>
                  </label>
                  <label class="form-field">
                    <span>离线多模态模型</span>
                    <input v-model.trim="form.offline.model" type="text" placeholder="qwen3.5:4b 或 qwen3.5:2b" />
                  </label>
                  <label class="form-field">
                    <span>云端首包熔断阈值 (秒)</span>
                    <input
                      v-model.number="form.offline.first_token_timeout_sec"
                      type="number"
                      step="0.2"
                      min="0.8"
                      max="15"
                    />
                  </label>
                </div>

                <div v-if="!form.offline.connection_id" class="form-grid one">
                  <label class="form-field">
                    <span>本地推理接口地址 (Ollama /v1)</span>
                    <input v-model.trim="form.offline.base_url" type="text" placeholder="http://127.0.0.1:11434/v1" />
                  </label>
                </div>

                <div v-if="modelsForConnection(form.offline.connection_id).length > 0" class="template-strip">
                  <span class="strip-label">可用本地模型</span>
                  <div class="chip-list">
                    <button
                      v-for="mName in modelsForConnection(form.offline.connection_id)"
                      :key="mName"
                      type="button"
                      class="ghost-chip"
                      :class="{ active: form.offline.model === mName }"
                      @click="form.offline.model = mName"
                    >
                      {{ mName }}
                    </button>
                  </div>
                </div>
              </section>
            </template>

            <!-- ==================== 分页 4.5: 语音引擎 (TTS / ASR) 与地图气象 API 热更新 ==================== -->
            <template v-else-if="activeSection === 'engines'">
              <!-- 分组 A: 文字转语音 (TTS) 引擎、模型与云端 API 热选择 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>文字转语音 (TTS) 引擎与 API 选择</h3>
                    <p>支持在线神经语音、火山豆包流式语音、局域网独显 CosyVoice 与本机离线 Kokoro 热切换并实时试听</p>
                  </div>
                  <span class="pill-tag" :class="enginesForm.tts.sherpa_tts_ready ? 'emerald' : 'cyan'">
                    {{
                      enginesForm.tts.active_offline_model
                        ? `离线底座: ${enginesForm.tts.active_offline_model}`
                        : '在线神经语音模式'
                    }}
                  </span>
                </div>

                <div class="form-grid two">
                  <label class="form-field">
                    <span>语音合成主力路由策略</span>
                    <select v-model="enginesForm.tts.preferred_engine">
                      <option value="auto">自动（默认优先 CosyVoice3 RL，离线备用 Kokoro）</option>
                      <option value="local_offline">纯本地离线直出（0 网络等待 · NAS / 弱网极速稳定推荐）</option>
                      <option value="edge_neural">微软 Edge Neural 优先（免 Key 神经语音，超时自动回退本地）</option>
                      <option value="volc_bigtts">火山引擎豆包 BigTTS 优先（超低延迟流式语音，断网回退本地）</option>
                      <option value="remote_cosyvoice">远程 / 局域网独显 CosyVoice 优先（离线自动回退本地）</option>
                    </select>
                  </label>

                  <label class="form-field">
                    <span>默认副驾音色预设</span>
                    <select v-model="enginesForm.tts.voice_preset">
                      <option v-for="vp in enginesForm.tts.voice_presets" :key="vp.id" :value="vp.id">
                        {{ vp.label }} ({{ vp.id }})
                      </option>
                    </select>
                  </label>

                  <label class="form-field">
                    <span>本地离线 TTS 模型包选择</span>
                    <select v-model="enginesForm.tts.preferred_offline_model">
                      <option value="auto">自动优选已安装最佳模型（Kokoro v1.0 优先）</option>
                      <option
                        v-for="om in enginesForm.tts.installed_offline_models"
                        :key="om.id"
                        :value="om.id"
                      >
                        {{ om.label }}
                      </option>
                    </select>
                  </label>

                  <label class="form-field">
                    <span>Edge 在线合成超时熔断阈值 (秒)</span>
                    <input
                      v-model.number="enginesForm.tts.edge_timeout_sec"
                      type="number"
                      min="0.5"
                      max="6.0"
                      step="0.15"
                    />
                  </label>

                  <label class="form-field full">
                    <span>局域网独显主机 CosyVoice / 自定义远程 TTS 接口地址（可选）</span>
                    <input
                      v-model.trim="enginesForm.tts.custom_remote_tts_url"
                      type="text"
                      placeholder="如 http://192.168.1.100:9880/tts（独显电脑开机自动借力，关机 0.35s 无感回退 NAS 本地 Kokoro）"
                    />
                  </label>
                </div>

                <!-- 火山引擎豆包流式语音 API 参数 -->
                <div class="divider-line"></div>
                <div class="form-grid two">
                  <label class="form-field">
                    <span>火山豆包语音 AppID（可选）</span>
                    <input v-model.trim="enginesForm.tts.volc_appid" type="text" placeholder="火山引擎语音合成 AppID" />
                  </label>
                  <label class="form-field">
                    <span>火山豆包音色 ID (Voice Type)</span>
                    <input
                      v-model.trim="enginesForm.tts.volc_voice_type"
                      type="text"
                      placeholder="如 zh_female_vv_uranus_bigtts"
                    />
                  </label>
                  <div class="form-field">
                    <div class="field-head-row">
                      <span>火山豆包 Access Token</span>
                      <button
                        v-if="enginesForm.tts.volc_has_token"
                        type="button"
                        class="text-danger-btn"
                        @click="enginesForm.tts.clear_volc_token = true; enginesForm.tts.volc_has_token = false"
                      >
                        清空 Token
                      </button>
                    </div>
                    <input
                      v-model.trim="enginesForm.tts.volc_access_token"
                      type="password"
                      autocomplete="off"
                      :placeholder="
                        enginesForm.tts.clear_volc_token
                          ? '保存后将清空已存 Token'
                          : enginesForm.tts.volc_has_token && enginesForm.tts.volc_token_masked
                            ? `已存 ${enginesForm.tts.volc_token_masked}（留空保持不变）`
                            : '粘贴火山语音 Access Token'
                      "
                      @input="enginesForm.tts.clear_volc_token = false"
                    />
                  </div>
                  <label class="form-field">
                    <span>火山集群标识 (Cluster)</span>
                    <input v-model.trim="enginesForm.tts.volc_cluster" type="text" placeholder="volcano_tts" />
                  </label>
                </div>

                <!-- 在线试听与延迟实测栏 -->
                <div class="divider-line"></div>
                <div class="vocab-input-bar">
                  <input
                    v-model="ttsPreviewText"
                    type="text"
                    class="vocab-flex-input"
                    placeholder="输入一句台词测试当前所选 TTS 引擎速度与音色…"
                    @keydown.enter="testAndPlayTts"
                  />
                  <button
                    type="button"
                    class="btn-accent"
                    :disabled="ttsTestState.testing"
                    @click="testAndPlayTts"
                  >
                    <HudIcon name="volume" :size="14" />
                    <span>{{ ttsTestState.testing ? '合成中…' : '测速并试听发声' }}</span>
                  </button>
                </div>
                <div
                  v-if="ttsTestState.text"
                  class="slot-test-result"
                  :class="{ ok: ttsTestState.ok, fail: ttsTestState.ok === false }"
                >
                  {{ ttsTestState.text }}
                </div>
              </section>

              <!-- 分组 B: 语音识别 (ASR) 与车舱前端音频模型热选择 -->
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>语音识别 (ASR) 与车舱音频模型选择</h3>
                    <p>切换识别模型量化精度、断句 VAD 与降噪/回声护盾，点击右上角保存即可在线热重载生效</p>
                  </div>
                  <div class="chip-list">
                    <span class="pill-tag" :class="enginesForm.asr.sherpa_ready ? 'emerald' : 'warn-pill'">
                      SenseVoice: {{ enginesForm.asr.sherpa_ready ? enginesForm.asr.active_precision.toUpperCase() : '未加载' }}
                    </span>
                    <span v-if="enginesForm.asr.kws_ready" class="pill-tag cyan">Zipformer 唤醒就绪</span>
                    <span v-if="enginesForm.asr.speaker_verify_ready" class="pill-tag cyan">3D-Speaker 声纹就绪</span>
                  </div>
                </div>

                <div class="form-grid two">
                  <label class="form-field">
                    <span>
                      SenseVoice 离线识别精度
                      <small v-if="enginesForm.asr.available_precisions.length > 0" class="inline-highlight">
                        （已安装: {{ enginesForm.asr.available_precisions.join(' / ').toUpperCase() }}）
                      </small>
                    </span>
                    <select v-model="enginesForm.asr.preferred_precision">
                      <option value="auto">自动优选（有 FP32 优先 FP32，否则 INT8）</option>
                      <option value="int8">INT8 极速量化（NAS / 车载迷你主机 CPU 速度快一倍，推荐）</option>
                      <option value="fp32">FP32 全精度（适合大内存桌面开发机）</option>
                    </select>
                  </label>

                  <label class="form-field">
                    <span>后端语音活动检测与打断引擎 (VAD)</span>
                    <select v-model="enginesForm.asr.preferred_vad_engine">
                      <option value="auto">自动优选（TEN-VAD 优先，当前: {{ enginesForm.asr.active_vad_engine }}）</option>
                      <option value="ten_vad">TEN-VAD（256 帧低延迟车规断句）</option>
                      <option value="silero_vad">Silero-VAD v5（512 帧经典通用断句）</option>
                    </select>
                  </label>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">GTCRN 车舱神经网络风噪 / 胎噪降噪</span>
                    <span class="sr-desc">高速行车或开窗场景建议开启；安静室内使用 NAS 测试时关闭可再省约 30ms 延迟</span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: enginesForm.asr.enable_gtcrn_denoiser }"
                    @click="enginesForm.asr.enable_gtcrn_denoiser = !enginesForm.asr.enable_gtcrn_denoiser"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>

                <div class="divider-line"></div>

                <div class="setting-row">
                  <div class="sr-text">
                    <span class="sr-title">3D-Speaker 扬声器外放自回声免疫护盾</span>
                    <span class="sr-desc">声纹 + 播报文本双模态比对，防止副驾平板外放声音被麦克风拾回触发自问自答</span>
                  </div>
                  <button
                    type="button"
                    class="ui-switch"
                    :class="{ on: enginesForm.asr.enable_echo_shield }"
                    @click="enginesForm.asr.enable_echo_shield = !enginesForm.asr.enable_echo_shield"
                  >
                    <span class="ui-switch-knob"></span>
                  </button>
                </div>
              </section>

              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>天气服务优先级</h3>
                    <p>从上到下依次尝试，跳过未配置或已停用的服务。失败后自动切换，冷却结束后重试优先服务。</p>
                  </div>
                  <span class="pill-tag">{{ enginesForm.external_apis.weather_status }}</span>
                </div>
                <div v-for="(id, i) in enginesForm.external_apis.weather_priority" :key="id" class="vocab-input-bar">
                  <strong style="flex:1">{{ i + 1 }} · {{ weatherNames[id] }}</strong>
                  <label><input v-model="enginesForm.external_apis.weather_disabled" type="checkbox" :value="id" /> 停用</label>
                  <button type="button" class="btn-secondary" :disabled="i === 0" @click="moveWeather(i, -1)">上移</button>
                  <button type="button" class="btn-secondary" :disabled="i === 2" @click="moveWeather(i, 1)">下移</button>
                </div>
                <div class="vocab-input-bar">
                  <input v-model.trim="enginesForm.external_apis.qweather_host" class="vocab-flex-input"
                    aria-label="和风天气 API Host" placeholder="和风 API Host，例如 abcxyz.qweatherapi.com" />
                </div>
                <div class="vocab-input-bar">
                  <input v-model.trim="enginesForm.external_apis.qweather_key" type="password" autocomplete="off"
                    aria-label="和风天气 API Key" class="vocab-flex-input"
                    :placeholder="enginesForm.external_apis.clear_qweather_key ? '保存后清空和风密钥' : enginesForm.external_apis.has_qweather_key ? '和风密钥已保存，留空保留' : '和风天气 API Key'"
                    @input="enginesForm.external_apis.clear_qweather_key = false" />
                  <button v-if="enginesForm.external_apis.has_qweather_key" type="button" class="btn-secondary"
                    @click="enginesForm.external_apis.clear_qweather_key = true; enginesForm.external_apis.qweather_key = ''">清空</button>
                </div>
                <div class="cfg-card-head">
                  <div>
                    <p>Open-Meteo 免费接口仅限非商业用途，免密钥。停用高德天气不影响地图与搜索。</p>
                    <p>数据来源 · <a href="https://open-meteo.com/" target="_blank" rel="noopener" style="color:inherit">Open-Meteo</a> · <a href="https://developer.qweather.com/attribution.html" target="_blank" rel="noopener" style="color:inherit">和风天气</a> · 高德</p>
                    <p v-if="weatherTest.text" aria-live="polite">{{ weatherTest.text }}</p>
                  </div>
                  <button type="button" class="btn-secondary" :disabled="weatherTest.busy" @click="testWeather">按顺序测试</button>
                </div>
              </section>
              <section class="cfg-card">
                <div class="cfg-card-head">
                  <div>
                    <h3>高德地图与天气密钥</h3>
                    <p>配置 Web 服务 Key 后，支持沿途垭口县城当日实时气温预囤、精确公路导航折线与真实加油站/充电桩/医院检索</p>
                  </div>
                  <span class="pill-tag" :class="enginesForm.external_apis.has_amap_key ? 'emerald' : 'warn-pill'">
                    {{ enginesForm.external_apis.has_amap_key ? '高德已配置' : '未配置 (使用静态离线库)' }}
                  </span>
                </div>

                <div class="vocab-input-bar">
                  <input
                    v-model.trim="enginesForm.external_apis.amap_web_key"
                    type="password"
                    autocomplete="off"
                    class="vocab-flex-input"
                    :placeholder="
                      enginesForm.external_apis.clear_amap_key
                        ? '保存后将清空高德 Key'
                        : enginesForm.external_apis.has_amap_key && enginesForm.external_apis.amap_key_masked
                          ? `已存密钥 ${enginesForm.external_apis.amap_key_masked}（留空保持不变，粘贴新 Key 覆盖）`
                          : '粘贴高德开放平台「Web服务」API Key'
                    "
                    @input="enginesForm.external_apis.clear_amap_key = false"
                  />
                  <button
                    v-if="enginesForm.external_apis.has_amap_key"
                    type="button"
                    class="btn-secondary"
                    @click="enginesForm.external_apis.clear_amap_key = true; enginesForm.external_apis.has_amap_key = false"
                  >
                    <span>清空</span>
                  </button>
                  <button
                    type="button"
                    class="btn-secondary"
                    :disabled="amapTestState.testing"
                    @click="testAmapKey"
                  >
                    <HudIcon name="zap" :size="14" />
                    <span>{{ amapTestState.testing ? '校验中…' : '仅测试高德天气' }}</span>
                  </button>
                </div>

                <div
                  v-if="amapTestState.text"
                  class="slot-test-result"
                  :class="{ ok: amapTestState.ok, fail: amapTestState.ok === false }"
                >
                  {{ amapTestState.text }}
                </div>
              </section>
            </template>

            <!-- ==================== 分页 5: 系统发车自检 ==================== -->
            <template v-else-if="activeSection === 'preflight'">
              <template v-if="report">
                <section class="cfg-card gps-mode">
                  <div class="cfg-card-head">
                    <h3>定位模式</h3>
                    <span role="status" :class="{ warning: gpsNotice }">
                      {{ gpsNotice || (gpsSaving ? '正在保存…' : '所有屏幕同步 · 重启后保留') }}
                    </span>
                  </div>
                  <div class="gps-options" role="group" aria-label="定位模式">
                    <button
                      v-for="option in gpsOptions" :key="option.value" type="button"
                      :aria-pressed="gpsMode === option.value" :disabled="gpsSaving"
                      @click="selectGpsMode(option.value)"
                    >
                      <span>{{ option.label }}</span>
                      <HudIcon v-if="gpsMode === option.value" name="check" :size="16" />
                    </button>
                  </div>
                  <p>{{ gpsOptions.find(option => option.value === gpsMode)?.hint }}</p>
                </section>
                <div class="pf-grid">
                  <div
                    v-for="item in report.items"
                    :key="item.id"
                    class="pf-item-card"
                    :class="item.status"
                  >
                    <div class="pf-item-head">
                      <span class="pf-dot" :class="item.status"></span>
                      <strong class="pf-name">{{ stripEmoji(item.name) }}</strong>
                      <span class="pf-status-pill" :class="item.status">{{ stripEmoji(item.badge) }}</span>
                    </div>
                    <p class="pf-detail">{{ item.detail }}</p>
                    <p v-if="item.fix_hint" class="pf-fix">建议：{{ item.fix_hint }}</p>
                  </div>
                </div>

                <!-- 外部手机北斗/GPS 直推指南与联调 -->
                <section class="cfg-card">
                  <div class="cfg-card-head">
                    <div>
                      <h3>手机离线北斗 / GPS 局域网直推</h3>
                      <p>同连车内热点时，手机可使用开源 GPSLogger / Traccar 锁屏常驻推送真实位置</p>
                    </div>
                    <div class="inline-actions">
                      <button type="button" class="btn-secondary" @click="sendSamplePhoneGps">
                        <HudIcon name="satellite" :size="13" />
                        <span>发送测试定位包</span>
                      </button>

                    </div>
                  </div>

                  <div v-if="testNote" class="slot-test-result ok">{{ testNote }}</div>

                  <div class="url-copy-box">
                    <code>{{ report.phone_gps_guide.gpslogger_url }}</code>
                    <button
                      type="button"
                      class="btn-secondary"
                      @click="copyUrl(report.phone_gps_guide.gpslogger_url, 'gpslogger')"
                    >
                      <HudIcon :name="copiedKey === 'gpslogger' ? 'check' : 'book'" :size="13" />
                      <span>{{ copiedKey === 'gpslogger' ? '已复制' : '复制地址' }}</span>
                    </button>
                  </div>
                </section>
              </template>
              <div v-else class="empty-state">正在读取系统自检报告…</div>
            </template>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.settings-backdrop {
  position: fixed;
  inset: 0;
  z-index: 80;
  background: rgba(4, 6, 11, 0.78);
  backdrop-filter: blur(10px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  padding: max(20px, env(safe-area-inset-top)) max(20px, env(safe-area-inset-right))
    max(20px, env(safe-area-inset-bottom)) max(20px, env(safe-area-inset-left));
  overflow: hidden;
}

.settings-modal {
  width: min(1100px, 100%);
  height: min(86dvh, 790px);
  max-height: 100%;
  background: #0b0f17;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 20px;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.72);
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  overflow: hidden;
  color: #f1f5f9;
}

/* ==================== 左侧导航栏 ==================== */
.settings-sidebar {
  background: #080b11;
  border-right: 1px solid rgba(148, 163, 184, 0.14);
  padding: 18px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  overflow: hidden;
}

.sidebar-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 2px 8px 12px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}

.brand-icon {
  color: #2dd4bf;
}

.brand-title {
  font-size: 15px;
  font-weight: 800;
  color: #f8fafc;
}

.brand-sub {
  font-size: 12px;
  color: #64748b;
  margin-top: 1px;
}

.sidebar-nav {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.28) transparent;
  padding-right: 2px;
}

.nav-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  text-align: left;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 12px;
  padding: 11px 12px;
  color: #94a3b8;
  cursor: pointer;
  transition: all 0.15s ease;
}

.nav-item:hover {
  background: rgba(20, 28, 43, 0.65);
  color: #e2e8f0;
}

.nav-item.active {
  background: rgba(45, 212, 191, 0.13);
  border-color: rgba(45, 212, 191, 0.36);
  color: #f8fafc;
}

.nav-icon {
  margin-top: 2px;
  color: #64748b;
}

.nav-item.active .nav-icon {
  color: #2dd4bf;
}

.nav-texts {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.nav-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.nav-title {
  font-size: 14px;
  font-weight: 700;
}

.nav-sub {
  font-size: 11.5px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.nav-item.active .nav-sub {
  color: #94a3b8;
}

.nav-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 99px;
  background: rgba(52, 211, 153, 0.16);
  color: #6ee7b7;
}

.nav-badge.warn {
  background: rgba(251, 191, 36, 0.18);
  color: #fde68a;
}

.sidebar-footer {
  padding-top: 10px;
  border-top: 1px solid rgba(148, 163, 184, 0.12);
}

.back-btn {
  width: 100%;
  height: 40px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  background: rgba(20, 28, 43, 0.72);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 10px;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.back-btn:hover {
  border-color: #94a3b8;
  color: #ffffff;
}

/* ==================== 右侧主工作区 ==================== */
.settings-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: #0b0f17;
}

.main-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 16px 24px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  background: #0d121c;
  flex-shrink: 0;
}

.mh-left {
  display: flex;
  align-items: baseline;
  gap: 12px;
  min-width: 0;
}

.mh-left h2 {
  font-size: 18px;
  font-weight: 800;
  color: #f8fafc;
  white-space: nowrap;
}

.mh-sub {
  font-size: 12.5px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mh-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.toast-banner {
  margin: 12px 24px 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 14px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
  background: rgba(16, 185, 129, 0.15);
  border: 1px solid rgba(52, 211, 153, 0.4);
  color: #a7f3d0;
  flex-shrink: 0;
}

.toast-banner.err {
  background: rgba(239, 68, 68, 0.16);
  border-color: rgba(248, 113, 113, 0.45);
  color: #fecaca;
}

.main-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  padding: 18px 24px 26px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.28) transparent;
}

.main-scroll > * {
  flex-shrink: 0;
}

.main-scroll::-webkit-scrollbar,
.sidebar-nav::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}

.main-scroll::-webkit-scrollbar-thumb,
.sidebar-nav::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.26);
  border-radius: 99px;
}

.main-scroll::-webkit-scrollbar-thumb:hover,
.sidebar-nav::-webkit-scrollbar-thumb:hover {
  background: rgba(148, 163, 184, 0.42);
}

.main-scroll::-webkit-scrollbar-track,
.sidebar-nav::-webkit-scrollbar-track {
  background: transparent;
}

/* ==================== 通用规整卡片与表单控件 ==================== */
.cfg-card {
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 14px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.cfg-card.row-card,
.cfg-card.danger-card {
  flex-direction: row;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}

.cfg-card.danger-card {
  border-color: rgba(251, 191, 36, 0.28);
  background: rgba(24, 20, 18, 0.72);
}

.cfg-card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.cfg-card-head h3,
.row-card-info h3 {
  font-size: 15px;
  font-weight: 800;
  color: #f8fafc;
}

.cfg-card-head p,
.row-card-info p {
  font-size: 12.5px;
  color: #94a3b8;
  margin-top: 3px;
  line-height: 1.45;
}

.inline-highlight {
  color: #5eead4;
}

.divider-line {
  height: 1px;
  background: rgba(148, 163, 184, 0.12);
}

/* 表单网格 */
.form-grid {
  display: grid;
  gap: 12px 14px;
}

.form-grid.one {
  grid-template-columns: 1fr;
}

.form-grid.two {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.form-grid.three {
  grid-template-columns: 1.4fr 1.1fr 0.8fr;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: #cbd5e1;
}

.form-field.full {
  grid-column: 1 / -1;
}

.cruise-mode-note {
  height: 38px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 12px;
  border-radius: 9px;
  background: rgba(45, 212, 191, 0.1);
  border: 1px dashed rgba(45, 212, 191, 0.38);
  color: #5eead4;
  font-size: 13px;
  font-weight: 700;
}

.field-head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.form-field input,
.form-field select,
.compact-input {
  height: 38px;
  background: #080b12;
  color: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 9px;
  padding: 0 12px;
  font-size: 13px;
  outline: none;
  transition: border-color 0.15s ease;
}

.form-field textarea {
  background: #080b12;
  color: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.5;
  outline: none;
  resize: vertical;
  font-family: inherit;
}

.form-field input:focus,
.form-field select:focus,
.form-field textarea:focus,
.compact-input:focus {
  border-color: #2dd4bf;
}

/* 列表式开关行 (iOS / HarmonyOS 风格) */
.setting-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}

.setting-row.compact-top {
  padding-top: 6px;
  border-top: 1px solid rgba(148, 163, 184, 0.12);
}

.sr-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.sr-title {
  font-size: 13.5px;
  font-weight: 700;
  color: #f1f5f9;
}

.sr-desc {
  font-size: 12px;
  color: #94a3b8;
}

.ui-switch {
  width: 46px;
  height: 26px;
  border-radius: 99px;
  background: rgba(51, 65, 85, 0.85);
  border: 1px solid rgba(148, 163, 184, 0.28);
  padding: 2px;
  cursor: pointer;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  transition: all 0.18s ease;
}

.ui-switch.on {
  background: rgba(16, 185, 129, 0.85);
  border-color: #34d399;
}

.ui-switch-knob {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #f8fafc;
  transform: translateX(0);
  transition: transform 0.18s ease;
}

.ui-switch.on .ui-switch-knob {
  transform: translateX(20px);
}

/* 分段选择器 */
.segmented-bar {
  display: inline-flex;
  background: #080b12;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 10px;
  padding: 3px;
  gap: 3px;
  flex-shrink: 0;
}

.seg-btn {
  background: transparent;
  color: #94a3b8;
  border: none;
  border-radius: 7px;
  padding: 6px 12px;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.segmented-bar.compact .seg-btn {
  padding: 5px 10px;
  font-size: 12px;
}

.seg-btn:hover {
  color: #e2e8f0;
}

.seg-btn.active {
  background: rgba(45, 212, 191, 0.2);
  color: #99f6e4;
}

/* 按钮体系 */
.btn-primary,
.btn-accent,
.btn-secondary,
.btn-warn,
.btn-danger,
.btn-test {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 14px;
  border-radius: 9px;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
  transition: all 0.15s ease;
}

.btn-primary {
  background: #0d9488;
  border: 1px solid #14b8a6;
  color: #ffffff;
}

.btn-primary:hover:not(:disabled) {
  background: #0f766e;
}

.btn-accent {
  background: rgba(45, 212, 191, 0.16);
  border: 1px solid rgba(45, 212, 191, 0.45);
  color: #99f6e4;
}

.btn-secondary {
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(148, 163, 184, 0.26);
  color: #cbd5e1;
}

.btn-secondary:hover {
  border-color: #94a3b8;
  color: #ffffff;
}

.btn-warn {
  background: rgba(245, 158, 11, 0.14);
  border: 1px solid rgba(251, 191, 36, 0.42);
  color: #fde68a;
}

.btn-danger {
  background: rgba(220, 38, 38, 0.28);
  border: 1px solid #f87171;
  color: #fecaca;
}

.btn-test {
  height: 32px;
  padding: 0 10px;
  font-size: 12px;
  background: rgba(30, 41, 59, 0.75);
  border: 1px solid rgba(148, 163, 184, 0.24);
  color: #cbd5e1;
}

.btn-test:hover:not(:disabled) {
  border-color: #2dd4bf;
  color: #99f6e4;
}

.icon-close-btn {
  width: 36px;
  height: 36px;
  border-radius: 9px;
  background: transparent;
  border: 1px solid rgba(148, 163, 184, 0.2);
  color: #94a3b8;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.icon-close-btn:hover {
  color: #ffffff;
  border-color: #94a3b8;
}

.btn-ghost-sm {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 7px;
  background: rgba(14, 116, 144, 0.22);
  border: 1px solid rgba(56, 189, 248, 0.34);
  color: #7dd3fc;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.btn-ghost-sm:disabled,
.form-field input:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.text-danger-btn {
  background: transparent;
  border: none;
  color: #fca5a5;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.inline-actions,
.confirm-pill-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

/* 标签胶囊与模板条 */
.chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.choice-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border-radius: 9px;
  background: #080b12;
  border: 1px solid rgba(148, 163, 184, 0.22);
  color: #cbd5e1;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
}

.choice-chip.active {
  background: rgba(45, 212, 191, 0.16);
  border-color: #2dd4bf;
  color: #f8fafc;
}

.chip-day {
  font-size: 11px;
  color: #99f6e4;
  background: rgba(45, 212, 191, 0.16);
  padding: 1px 6px;
  border-radius: 99px;
}

.template-strip,
.inline-local-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: rgba(8, 11, 18, 0.65);
  border: 1px solid rgba(148, 163, 184, 0.12);
  border-radius: 10px;
  padding: 8px 12px;
}

.strip-label {
  font-size: 12px;
  font-weight: 700;
  color: #64748b;
  white-space: nowrap;
}

.ghost-chip {
  background: rgba(30, 41, 59, 0.65);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 7px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.ghost-chip:hover,
.ghost-chip.active {
  border-color: #38bdf8;
  color: #e0f2fe;
  background: rgba(14, 116, 144, 0.28);
}

.sub-panel {
  background: #080b12;
  border: 1px dashed rgba(45, 212, 191, 0.4);
  border-radius: 12px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sub-panel-foot {
  display: flex;
  justify-content: flex-end;
}

.sub-panel-foot.gap-row {
  gap: 10px;
}

.conn-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.conn-item {
  background: #090d15;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 11px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  transition: border-color 0.15s ease;
}

.conn-item.editing,
.conn-item:hover {
  border-color: rgba(45, 212, 191, 0.45);
}

.conn-item-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.conn-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13.5px;
  color: #f8fafc;
}

.conn-icon {
  color: #2dd4bf;
}

.conn-meta-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #94a3b8;
}

.conn-meta-line code {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  color: #67e8f9;
  font-size: 12px;
}

.conn-models-preview strong {
  color: #e2e8f0;
}

.pill-tag.warn-pill {
  background: rgba(251, 191, 36, 0.18);
  color: #fde68a;
}

.btn-test.danger-hover:hover {
  border-color: #f87171;
  color: #fca5a5;
}

.btn-xs {
  height: 30px;
  padding: 0 10px;
  font-size: 12px;
}

.pill-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 99px;
  background: rgba(148, 163, 184, 0.16);
  color: #cbd5e1;
}

.pill-tag.cyan {
  background: rgba(56, 189, 248, 0.16);
  color: #7dd3fc;
}

.pill-tag.emerald {
  background: rgba(52, 211, 153, 0.16);
  color: #6ee7b7;
}

/* 黑匣子三联统计块 */
.stat-tiles {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.stat-tile {
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 14px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.st-label {
  font-size: 12px;
  font-weight: 700;
  color: #94a3b8;
}

.st-val {
  font-size: 26px;
  font-weight: 900;
  color: #f8fafc;
}

.st-val.cyan {
  color: #5eead4;
}

.st-val.amber {
  color: #fcd34d;
}

.st-val small {
  font-size: 13px;
  font-weight: 600;
  color: #94a3b8;
}

.st-sub {
  font-size: 11.5px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 大模型路由预设与槽位卡 */
.preset-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.preset-card {
  text-align: left;
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 12px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  cursor: pointer;
  color: #cbd5e1;
  transition: all 0.15s ease;
}

.preset-card:hover,
.preset-card.active {
  border-color: #2dd4bf;
  background: rgba(13, 148, 136, 0.15);
}

.pc-top {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  color: #f8fafc;
}

.preset-card span {
  font-size: 11.5px;
  color: #94a3b8;
  line-height: 1.4;
}

.slot-box {
  gap: 12px;
}

.slot-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.slot-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.slot-index {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: rgba(45, 212, 191, 0.12);
  border: 1px solid rgba(45, 212, 191, 0.3);
  color: #5eead4;
  font-size: 12.5px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.slot-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  color: #f8fafc;
}

.slot-meta p {
  font-size: 12px;
  color: #94a3b8;
  margin-top: 2px;
}

.slot-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.slot-test-result {
  font-size: 12px;
  font-weight: 600;
  padding: 6px 12px;
  border-radius: 8px;
  background: rgba(30, 41, 59, 0.7);
  color: #cbd5e1;
}

.slot-test-result.ok {
  background: rgba(16, 185, 129, 0.14);
  border: 1px solid rgba(52, 211, 153, 0.35);
  color: #6ee7b7;
}

.slot-test-result.fail {
  background: rgba(239, 68, 68, 0.14);
  border: 1px solid rgba(248, 113, 113, 0.35);
  color: #fca5a5;
}

.compact-input {
  width: 170px;
  margin-left: auto;
}

.gps-mode .cfg-card-head { align-items: center; flex-wrap: wrap; gap: 6px; }
.gps-mode [role="status"], .gps-mode p { color: #a9b8cf; font-size: 13px; line-height: 1.6; margin: 0; }
.gps-mode .warning { color: #fbbf24; }
.gps-options { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.gps-options button {
  display: flex; justify-content: center; align-items: center; gap: 5px;
  min-height: 46px; padding: 6px 2px; border-radius: 10px; cursor: pointer;
  background: #101622; color: #c9d4e5; border: 1px solid #303c50; font-size: 15px;
}
.gps-options button[aria-pressed="true"] { background: #0d2e30; border-color: #43cbb6; color: #76f3dc; }
.gps-options button:disabled { opacity: .65; }
@media (max-width: 520px) {
  .gps-options { gap: 4px; }
  .gps-options button { font-size: 13px; gap: 1px; }
}

/* 发车自检网格 */
.pf-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.pf-item-card {
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 12px;
  padding: 13px 15px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pf-item-card.ready {
  border-color: rgba(52, 211, 153, 0.28);
}

.pf-item-card.degraded {
  border-color: rgba(251, 191, 36, 0.34);
}

.pf-item-card.missing {
  border-color: rgba(248, 113, 113, 0.45);
}

.pf-item-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.pf-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.pf-dot.ready {
  background: #34d399;
  box-shadow: 0 0 8px rgba(52, 211, 153, 0.6);
}

.pf-dot.degraded {
  background: #fbbf24;
}

.pf-dot.missing {
  background: #f87171;
}

.pf-name {
  font-size: 13.5px;
  color: #f8fafc;
}

.pf-status-pill {
  margin-left: auto;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 99px;
}

.pf-status-pill.ready {
  background: rgba(52, 211, 153, 0.15);
  color: #6ee7b7;
}

.pf-status-pill.degraded {
  background: rgba(251, 191, 36, 0.16);
  color: #fde68a;
}

.pf-status-pill.missing {
  background: rgba(248, 113, 113, 0.2);
  color: #fecaca;
}

.pf-detail {
  font-size: 12px;
  color: #94a3b8;
  line-height: 1.45;
}

.pf-fix {
  font-size: 11.5px;
  color: #fcd34d;
  line-height: 1.4;
}

.url-copy-box {
  display: flex;
  align-items: center;
  gap: 10px;
  background: #080b12;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 10px;
  padding: 8px 12px;
}

.url-copy-box code {
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  white-space: nowrap;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  color: #67e8f9;
}

.empty-state {
  padding: 36px;
  text-align: center;
  color: #64748b;
  font-size: 13.5px;
}

/* 语音词库输入条与标签胶囊 */
.vocab-input-bar {
  display: flex;
  align-items: center;
  gap: 10px;
}

.vocab-flex-input {
  flex: 1;
  min-width: 0;
  height: 38px;
  background: #080b12;
  color: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 9px;
  padding: 0 12px;
  font-size: 13px;
  outline: none;
}

.vocab-flex-input:focus {
  border-color: #2dd4bf;
}

.pair-input-bar {
  display: grid;
  grid-template-columns: 1fr auto 1fr auto;
  align-items: center;
  gap: 10px;
}

.pair-input-bar input {
  height: 38px;
  background: #080b12;
  color: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 9px;
  padding: 0 12px;
  font-size: 13px;
  outline: none;
  min-width: 0;
}

.pair-input-bar input:focus {
  border-color: #2dd4bf;
}

.pair-arrow {
  font-size: 12.5px;
  font-weight: 700;
  color: #64748b;
}

.vocab-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 8px 0 12px;
  border-radius: 8px;
  background: #080b12;
  border: 1px solid rgba(45, 212, 191, 0.28);
  color: #e2e8f0;
  font-size: 12.5px;
  font-weight: 600;
}

.vocab-tag.pair {
  border-color: rgba(56, 189, 248, 0.3);
}

.wrong-txt {
  color: #94a3b8;
  text-decoration: line-through;
}

.pair-arrow-sm {
  color: #64748b;
  font-size: 11px;
}

.vocab-tag strong {
  color: #99f6e4;
}

.tag-del {
  width: 20px;
  height: 20px;
  border-radius: 5px;
  border: none;
  background: transparent;
  color: #64748b;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.tag-del:hover {
  background: rgba(239, 68, 68, 0.2);
  color: #fca5a5;
}

@media (max-width: 900px) {
  .settings-backdrop {
    padding: max(10px, env(safe-area-inset-top)) max(10px, env(safe-area-inset-right))
      max(10px, env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
  }
  .settings-modal {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
    height: min(92dvh, 790px);
  }
  .settings-sidebar {
    border-right: none;
    border-bottom: 1px solid rgba(148, 163, 184, 0.14);
    padding: 10px 12px 8px;
    gap: 7px;
    min-height: 0;
    overflow: visible;
  }
  .sidebar-brand {
    padding: 0 2px 8px;
  }
  .sidebar-nav {
    flex-direction: row;
    flex: 0 0 auto;
    gap: 6px;
    overflow-x: auto;
    overflow-y: hidden;
    padding-right: 0;
    padding-bottom: 2px;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
  }
  .sidebar-nav::-webkit-scrollbar {
    display: none;
  }
  .nav-item {
    flex: 0 0 auto;
    width: auto;
    align-items: center;
    padding: 7px 10px;
    gap: 6px;
    border-radius: 10px;
    border-color: rgba(148, 163, 184, 0.16);
    background: rgba(15, 23, 42, 0.6);
  }
  .nav-icon {
    margin-top: 0;
  }
  .nav-row {
    gap: 5px;
  }
  .nav-title {
    font-size: 13px;
    white-space: nowrap;
  }
  .nav-sub,
  .sidebar-footer {
    display: none;
  }
  .main-header {
    padding: 11px 12px;
    gap: 8px;
  }
  .mh-left {
    gap: 8px;
  }
  .mh-left h2 {
    font-size: 16px;
  }
  .mh-actions {
    gap: 6px;
  }
  .main-scroll {
    padding: 12px 12px 20px;
    gap: 12px;
  }
  .toast-banner {
    margin: 10px 12px 0;
  }
  .cfg-card {
    padding: 13px 12px;
    gap: 11px;
  }
  .cfg-card-head {
    flex-wrap: wrap;
    gap: 6px 10px;
  }
  .cfg-card-head .pill-tag,
  .chip-list .pill-tag {
    flex-shrink: 0;
  }
  .pill-tag {
    white-space: nowrap;
  }
  .field-head-row {
    flex-wrap: wrap;
    gap: 6px;
  }
  .inline-actions {
    flex-wrap: wrap;
  }
  .form-field input,
  .form-field select,
  .form-field textarea,
  .compact-input {
    width: 100%;
    max-width: 100%;
    min-width: 0;
  }
  .form-field select {
    font-size: 16px;
    height: 42px;
  }
  .form-field input,
  .form-field textarea {
    font-size: 16px;
  }
  .form-grid.two,
  .form-grid.three,
  .preset-cards,
  .stat-tiles,
  .pf-grid {
    grid-template-columns: 1fr;
  }
  .cfg-card.row-card,
  .cfg-card.danger-card,
  .setting-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 10px;
  }
  .setting-row .segmented-bar {
    max-width: 100%;
    flex-wrap: wrap;
  }
  .slot-bar {
    align-items: flex-start;
    gap: 8px;
  }
  .slot-controls {
    flex-wrap: wrap;
    width: 100%;
  }
  .compact-input {
    margin-left: 0;
  }
  .conn-meta-line code {
    word-break: break-all;
  }
  .vocab-input-bar {
    flex-wrap: wrap;
    gap: 8px;
  }
  .vocab-input-bar .vocab-flex-input {
    flex: 1 1 100%;
  }
  .vocab-flex-input {
    font-size: 16px;
    height: 42px;
  }
  .pair-input-bar {
    grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
    gap: 6px;
  }
  .pair-input-bar input {
    font-size: 16px;
    height: 42px;
  }
  .pair-input-bar .btn-primary,
  .pair-input-bar .btn-accent,
  .pair-input-bar > button {
    grid-column: 1 / -1;
    height: 40px;
  }
  .stat-tile {
    padding: 12px 14px;
  }
  .url-copy-box {
    flex-wrap: wrap;
  }
  .url-copy-box code {
    flex: 1 1 100%;
  }
}

@media (max-width: 560px) {
  .mh-sub {
    display: none;
  }
  .field-head-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 6px;
  }
  .segmented-bar {
    max-width: 100%;
    flex-wrap: wrap;
  }
  .slot-meta {
    gap: 8px;
  }
  .slot-heading {
    font-size: 13.5px;
  }
  .conn-item {
    padding: 11px 11px;
  }
  .companion-actions {
    gap: 8px;
  }
  .pf-item-head {
    flex-wrap: wrap;
  }
  .config-search-row,
  .inline-local-row {
    align-items: stretch;
  }
  .btn-primary,
  .btn-accent,
  .btn-secondary {
    height: 38px;
  }
}

/* 副驾名字与对主驾称呼卡片 */
.companion-preview-line {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: 9px;
  background: rgba(45, 212, 191, 0.08);
  border: 1px solid rgba(45, 212, 191, 0.24);
  font-size: 12.5px;
  color: #ccfbf1;
  line-height: 1.5;
}

.companion-preview-tag {
  flex: 0 0 auto;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(45, 212, 191, 0.18);
  border: 1px solid rgba(45, 212, 191, 0.4);
  color: #5eead4;
}

.companion-preview-text {
  min-width: 0;
  word-break: break-word;
}

.companion-wake-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #94a3b8;
  line-height: 1.6;
}

.companion-wake-hint b {
  color: #5eead4;
  font-weight: 600;
  margin-right: 2px;
}

.companion-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 12px;
}

.companion-tip {
  font-size: 12px;
  color: #64748b;
}

.inline-actions .btn-ghost-sm.active {
  border-color: rgba(45, 212, 191, 0.55);
  color: #99f6e4;
  background: rgba(45, 212, 191, 0.12);
}
</style>
