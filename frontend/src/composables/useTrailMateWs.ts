import { motionFeed, type Forces } from '../components/phoneMotion'
import { speechRate, voiceTiming } from './voiceTiming'
import { isGesture, replyGesture, requestGesture, type Gesture, type GestureEvent } from './dialogueGestures'
import { onMounted, onUnmounted, reactive, ref } from 'vue'

export interface CameraStatus {
  live: string[]
  offline: string[]
  replay: string[]
}

export interface MilestoneItem {
  id: number
  route_order: number
  name: string
  category: string
  section_name: string
  altitude_m: number
  dist_to_lhasa_km: number
  winter_ice_risk: 'low' | 'medium' | 'high' | 'extreme'
  driving_tips: string
  cultural_story: string
  photo_spot_hint: string
  direct_dist_km: number
}

export interface SnapshotViewItem {
  camera_slot: string
  data_url: string
  captured_at?: string
  used_onset_latch?: boolean
}

export interface CapsuleMediaItem {
  camera_slot: string
  captured_at: string
  image_path: string
  thumb_data_url: string
  vlm_summary: string
}

export interface MemoryCapsuleItem {
  id: number
  trip_day: number
  created_at: string
  source_mode: string
  section_name: string
  nearest_milestone: string
  altitude_m: number
  user_raw_text: string
  ai_reflection: string
  mood_or_health_tag: string
  tags: string
  voice_clip_path: string
  media: CapsuleMediaItem[]
}

export interface DailyChronicleItem {
  trip_day: number
  trip_date: string
  route_span: string
  max_altitude_m: number
  capsule_count: number
  summary_text: string
  refined_by_cloud: number
}

export interface CompanionMemoryItem {
  category: string
  mem_key: string
  content: string
  origin_day: number
}

export interface RecallBadgeItem {
  label: string
  day: number
  detail: string
}

export interface TimelineEventItem {
  id: number
  trip_id: string
  trip_day: number
  event_time: string
  event_type: string
  title: string
  summary: string
  location_name: string
  altitude_m: number
  speed_kmh: number
  capsule_id?: number | null
  photo_path?: string
  thumb_data_url?: string
  starred?: number
}

export interface CustomTriggerItem {
  id: number
  trip_id: string
  trigger_kind: string
  label: string
  target_place: string
  radius_km: number
  clock_hhmm: string
  altitude_threshold_m: number
  remind_message: string
  status: string
}

export interface TripProfileSummary {
  driving_date?: string
  trip_id: string
  overnight_stop?: string
  trip_title: string
  origin_name: string
  destination_name: string
  vehicle_name: string
  started_date: string
  current_day: number
  auto_day_rollover: boolean
  route_mode: string
  is_cruise_mode?: boolean
  route_summary: string
  proactivity_level: 'quiet_guard' | 'standard_buddy' | 'lively_bestie'
  timelapse_interval_sec: number
  gps_dense_interval_sec: number
  enable_vision_scout: boolean
  archive_dir: string
  custom_guide_chars: number
}

export interface ArchiveStatsSummary {
  effective_archive_dir: string
  disk_free_gb: number
  disk_total_gb: number
  today_gps_points: number
  total_gps_points: number
  today_timelapse_count: number
  total_timelapse_count: string | number
}

export interface DaylightWindowSummary {
  status: 'safe_ample' | 'golden_hour' | 'caution_tight_lodging' | 'danger_night_pass'
  level_cls: 'ok' | 'golden' | 'warn' | 'danger'
  should_voice_warn: boolean
  hud_badge: string
  advice: string
  solar: {
    sunrise_hhmm: string
    golden_hour_start_hhmm: string
    sunset_hhmm: string
    civil_dusk_hhmm: string
    remaining_to_sunset_min: number
    remaining_to_dark_min: number
    phase: string
    phase_cn: string
  }
}

export interface RangeStatusSummary {
  configured: boolean
  configured_range_km: number
  full_range_km: number
  anchor_driven_km: number
  consumed_since_anchor_km: number
  live_remaining_range_km: number
  range_pct: number
  next_supply_km: number | null
  next_supply_name: string
  is_alert: boolean
  low_range_warning: string
}

export interface MouthVowels {
  aa: number
  ih: number
  ou: number
  ee: number
  oh: number
}

export type PersonalityId =
  | 'lively_cute'
  | 'gentle_healing'
  | 'witty_roast'
  | 'calm_veteran'
  | 'buddy'
  | 'moss_scifi'

export interface PreflightItem {
  id: string
  name: string
  status: 'ready' | 'degraded' | 'missing'
  badge: string
  detail: string
  fix_hint: string
  short_gap: string
}

export interface PreflightReport {
  ready_count: number
  total_count: number
  all_ready: boolean
  gaps: string[]
  items: PreflightItem[]
  spoken_brief: string
  phone_gps_guide: {
    lan_ip: string
    port: number
    gpslogger_url: string
    mdns_url: string
    traccar_url: string
  }
}

interface QueuedAudioItem {
  cosyStream: boolean
  buffer: ArrayBuffer
  decodedPromise?: Promise<AudioBuffer>
  turnId: string
  sentenceIndex: number
  text: string
  isSentenceTail: boolean
  nativeProsody: boolean
  voiceStyle: string
  mossTakeover?: boolean
}

interface PendingSentenceMeta {
  turnId: string
  sentenceIndex: number
  text: string
  brainProvider?: string
  personaStance?: 'chill_banter' | 'shared_awe' | 'focused_buddy'
  mossTakeover?: boolean
}

export function useTrailMateWs() {
  const connected = ref(false)
  const trailMateStatus = ref<'idle' | 'listening' | 'thinking' | 'speaking'>('idle')
  const avatarEmotion = ref<'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'>('happy')
  const networkTier = ref<'L1' | 'L2' | 'L3'>('L1')
  const rttMs = ref(65)
  const quietRemainingMin = ref(0)
  const activeBrain = ref('ready')
  const activeTts = ref('ready')
  const avatarModelId = ref<string>(
    (typeof localStorage !== 'undefined' && (localStorage.getItem('trailmate_live2d') ?? localStorage.getItem('tibet_copilot_live2d'))) || 'mao_pro',
  )
  const expressionPicker = ref(0)
  const personalityPreset = ref<PersonalityId>('lively_cute')
  const voicePreset = ref<'xiaoyi' | 'xiaoxiao' | 'xiaoni' | 'yunxi' | 'yunjian' | 'moss'>('xiaoyi')
  const autoMossHazard = ref(false)
  const mossTakeoverActive = ref(false)
  // 伴侣身份视图（后端 resolve_identity 统一下发，热更新）
  const companionIdentity = reactive({
    mao_expression: false,
    expression: 'auto',
    expression_label: '',
    expression_emotion: '' as '' | 'excited' | 'happy' | 'care' | 'calm',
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
  const pendingGesture = ref<GestureEvent | null>(null)
  const toolActionBadge = ref<string>('')
  let gestureSeq = 0
  // submit_dialogue sends interrupt before each new turn. Coalesce the transcript,
  // tool result and spoken confirmation into a single movement for that turn.
  let performed = false
  let initiative: {turn: string; kind: string} | undefined
  function cue(kind?: Gesture, automatic = false) {
    if (!kind || (performed && kind !== 'cancel')) return
    performed = true
    pendingGesture.value = { kind, seq: ++gestureSeq, automatic }
  }

  function cueSentence(turnId: string, text: string, provider?: string, moss?: boolean) {
    if (performed || moss || turnId.startsWith('preview_') || provider === 'local_resume' ||
        isTurnAborted(turnId)) return
    if (initiative?.turn === turnId) {
      if (blackboard.cognitive_load !== 'low' || blackboard.persona_stance === 'focused_buddy') return
      const kind = initiative.kind
      if (avatarModelId.value === 'mao_pro' && ['scout_periodic_discovery', 'scout_tunnel_exit'].includes(kind)) {
        const left = kind === 'scout_periodic_discovery' && latestSnapshot.value?.camera_slot === 'left'
        cue(left ? 'look_left' : 'look_right', true)
      } else if (['travel_story', 'morning_departure_brief', 'travel_wish'].includes(kind)) {
        cue('greeting', true)
      }
      return
    }
    cue(replyGesture(text))
  }
  let toolBadgeTimer = 0

  const subtitle = ref('哈喽！今天坐你副驾陪你自在出发！沿途想改路线、设提醒、拍风景或记碎碎念随时喊我~')
  const userTranscript = ref('')
  const recallBadge = ref<RecallBadgeItem | null>(null)

  const mouthOpen = ref(0)
  const mouthSmile = ref(0.35)
  const mouthVowels = reactive<MouthVowels>({
    aa: 0,
    ih: 0,
    ou: 0,
    ee: 0,
    oh: 0,
  })

  const telemetry = reactive({
    lat: 0,
    lng: 0,
    altitude_m: 0,
    altitude_source: 'unknown',
    last_measured_altitude_m: null as number | null,
    speed_kmh: 0,
    heading_deg: 0,
    satellites: 0,
    gps_snr_db: null as number | null,
    gps_accuracy_m: null as number | null,
    gps_fix_fresh: undefined as boolean | undefined,
    drive_motion: null as import('../components/driveMotion').DrivePulse | null,
    continuous_driving_min: 0,
    trip_day: 1,
    simulated: false,
    gps_mode: 'real' as 'real' | 'simulation' | 'auto',
    gps_source: 'waiting' as 'waiting' | 'phone_push' | 'usb_serial' | 'mock_g318',
    phone_device: '',
    phone_push_age_sec: -1,
    scenario_name: 'zheduoshan',
    forced_network_tier: null as string | null,
  })

  const preflight = ref<PreflightReport | null>(null)
  const voiceprint = reactive({
    enrolled: false,
    enabled: false,
    sample_count: 0,
    speaker_count: 0,
    speakers: [] as Array<{ role: string; label: string; sample_count: number }>,
    threshold: 0.38,
    engine_ready: false,
    gtcrn_denoiser_ready: false,
    ten_vad_ready: false,
  })

  const wakeword = reactive({
    enabled: false,
    engine: 'sherpa-onnx-kws-zipformer-zh-en-3M',
    kws_ready: false,
    state: 'always_listen' as 'always_listen' | 'standby' | 'awake',
    is_awake: true,
    awake_remaining_sec: 0,
    awake_window_sec: 25,
    follow_avatar: true,
    sensitivity: 'standard' as 'high' | 'standard' | 'strict',
    custom_keywords: ['小爱同学', '小豆同学'] as string[],
    active_keywords: ['小豆小豆', '你好小豆', '小爱同学', '小豆同学'] as string[],
    primary_keyword: '小豆小豆',
    invalid_keywords: [] as string[],
    last_woken_keyword: '',
  })

  const parking = reactive({ daily: null as null | { today: { drives: number; km: number; seconds: number }; visits: number; simulated: boolean }, phase: "driving", label: "", pose: "", duration: 0, alarm_left: 0, reason: "", degraded: false })
  const blackboard = reactive({
    trip_id: '202701_xian_lhasa_g318',
    trip_day: 1,
    local_time: '12:00',
    cognitive_load: 'low' as 'low' | 'medium' | 'high',
    yaw_change_2min_deg: 0,
    persona_stance: 'chill_banter' as 'chill_banter' | 'shared_awe' | 'focused_buddy',
    available_cameras: ['front', 'left', 'right'] as string[],
    prefetched_brief: '',
  })

  const capabilities = reactive({
    local_ollama_qwen35: false,
    local_sherpa_asr: false,
    local_sherpa_kws: false,
    local_silero_vad: false,
    local_sherpa_tts: false,
    camera_status: null as CameraStatus | null,
    live_uvc_cameras: [] as string[],
  })

  const climb30m = ref(0)
  const routeContext = reactive({
    current_section: '等待定位',
    destination_name: '自由巡航',
    cruise_mode: true,
    temporary_stop: null as { name: string; direct_dist_km?: number } | null,
    local_weather: '',
    current_address: '',
    current_place: '',
    nearest_meal: null as any,
    nearest_parking: null as any,
    nearest_viewpoint: null as any,
    nearest_scenic: null as any,
    nearest_service: null as any,
    dist_to_lhasa_km: null as number | null,
    nearest: null as MilestoneItem | null,
    ahead: [] as MilestoneItem[],
    nearest_gas: null as any,
    nearest_charger: null as any,
    nearest_hospital: null as any,
    corridor_offset_km: 0,
    route_progress_pct: 0,
    off_route: false,
    off_route_hint: '',
    no_photo_zone: false,
    daylight_window: null as DaylightWindowSummary | null,
  })

  const altitudeHistory = ref<Array<{ time: string; altitude_m: number; speed_kmh: number }>>([])
  const scenarios = ref<Record<string, string>>({})
  const latestSnapshot = ref<{
    data_url: string
    filename: string
    altitude_m: number
    milestone_name: string
    size_kb: number
    camera_slot?: string
    used_onset_latch?: boolean
    all_views?: SnapshotViewItem[]
  } | null>(null)

  const capsules = ref<MemoryCapsuleItem[]>([])
  const chronicles = ref<DailyChronicleItem[]>([])
  const companionMemories = ref<CompanionMemoryItem[]>([])
  const timelineEvents = ref<TimelineEventItem[]>([])
  const customTriggers = ref<CustomTriggerItem[]>([])
  const tripProfile = reactive<TripProfileSummary>({
    trip_id: '202701_xian_lhasa_g318',
    trip_title: '日常驾驶',
    origin_name: '当前位置',
    destination_name: '自由巡航',
    vehicle_name: '我的自驾座驾',
    started_date: '',
    current_day: 1,
    auto_day_rollover: true,
    route_mode: 'cruise',
    is_cruise_mode: true,
    route_summary: '',
    proactivity_level: 'standard_buddy',
    timelapse_interval_sec: 20,
    gps_dense_interval_sec: 2.5,
    enable_vision_scout: true,
    archive_dir: '',
    custom_guide_chars: 0,
  })
  const archiveStats = reactive<ArchiveStatsSummary>({
    effective_archive_dir: 'data/trips',
    disk_free_gb: 0,
    disk_total_gb: 0,
    today_gps_points: 0,
    total_gps_points: 0,
    today_timelapse_count: 0,
    total_timelapse_count: 0,
  })
  const rangeStatus = reactive<RangeStatusSummary>({
    configured: false,
    configured_range_km: 0,
    full_range_km: 600,
    anchor_driven_km: 0,
    consumed_since_anchor_km: 0,
    live_remaining_range_km: 0,
    range_pct: 0,
    next_supply_km: null,
    next_supply_name: '',
    is_alert: false,
    low_range_warning: '',
  })
  const scoutReport = ref<Record<string, any>>({})
  const aiSpeakingOrTail = ref(false)

  let ws: WebSocket | null = null
  let reconnectTimer: number | null = null
  let audioCtx: AudioContext | null = null
  let analyser: AnalyserNode | null = null
  let masterGain: GainNode | null = null
  let directDestGain: GainNode | null = null
  let streamDest: MediaStreamAudioDestinationNode | null = null
  let aecAudioEl: HTMLAudioElement | null = null
  let aecPcTx: RTCPeerConnection | null = null
  let aecPcRx: RTCPeerConnection | null = null
  let aecRxReceiver: RTCRtpReceiver | null = null
  let aecRxStream: MediaStream | null = null
  let aecBridgeReady = false
  let lastRtcPlayoutLagMs = 65
  let aiTailTimer = 0
  let mossInputNode: AudioNode | null = null
  let currentSource: AudioBufferSourceNode | null = null
  let currentSourceResolve: (() => void) | null = null
  let subtitleSyncTimer = 0
  let queueSessionId = 0
  let releaseStartupBuffer: (() => void) | undefined
  const audioQueue: QueuedAudioItem[] = []
  const pendingSentences = new Map<string, PendingSentenceMeta>()
  const playedSentenceKeys = new Set<string>()
  const abortedTurnIds = new Set<string>()
  let isPlayingQueue = false
  let activeTurnId = ''
  let preDisplayedTurnId = ''
  let currentPlayingTurnId = ''
  let currentPlayingSentenceIdx = -1
  let turnCompletedId = ''
  let silentSubtitleTimer = 0
  let lastChimedTurnId = ''
  let rafId = 0

  function markTurnAborted(tid: string) {
    if (!tid) return
    abortedTurnIds.add(tid)
    if (abortedTurnIds.size > 16) {
      const oldest = abortedTurnIds.values().next().value
      if (oldest) abortedTurnIds.delete(oldest)
    }
  }

  function isTurnAborted(tid: string): boolean {
    return Boolean(tid && abortedTurnIds.has(tid))
  }

  function clearSubtitleSyncTimer() {
    if (subtitleSyncTimer) {
      clearTimeout(subtitleSyncTimer)
      subtitleSyncTimer = 0
    }
  }

  function clearSilentSubtitleTimer() {
    if (silentSubtitleTimer) {
      clearTimeout(silentSubtitleTimer)
      silentSubtitleTimer = 0
    }
  }

  function applySubtitleForSentence(
    turnId: string,
    sentenceIndex: number,
    fallbackText: string,
    fallbackMoss?: boolean,
  ) {
    const key = `${turnId}:${sentenceIndex}`
    const meta = pendingSentences.get(key)
    const nextText = (meta?.text || fallbackText || '').trim()
    cueSentence(turnId, nextText, meta?.brainProvider, meta?.mossTakeover ?? fallbackMoss)
    if (nextText) {
      subtitle.value = nextText
    }
    if (meta?.brainProvider) {
      activeBrain.value = meta.brainProvider
    }
    if (meta?.personaStance) {
      blackboard.persona_stance = meta.personaStance
    }
    if (typeof meta?.mossTakeover === 'boolean') {
      mossTakeoverActive.value = meta.mossTakeover
    } else if (typeof fallbackMoss === 'boolean') {
      mossTakeoverActive.value = fallbackMoss
    }
    currentPlayingTurnId = turnId
    currentPlayingSentenceIdx = sentenceIndex
    playedSentenceKeys.add(key)
    pendingSentences.delete(key)
  }

  function flushSilentPendingSubtitles(forTurnId: string) {
    if (!forTurnId || isTurnAborted(forTurnId)) return
    if (isPlayingQueue || audioQueue.length > 0) return
    clearSilentSubtitleTimer()
    const first = pendingSentences.get(`${forTurnId}:${currentPlayingSentenceIdx}`)
    if (first && currentPlayingTurnId === forTurnId) {
      cueSentence(forTurnId, first.text, first.brainProvider, first.mossTakeover)
    }

    const remaining = Array.from(pendingSentences.values())
      .filter(
        (m) =>
          m.turnId === forTurnId &&
          !playedSentenceKeys.has(`${m.turnId}:${m.sentenceIndex}`) &&
          (m.turnId !== currentPlayingTurnId || m.sentenceIndex > currentPlayingSentenceIdx),
      )
      .sort((a, b) => a.sentenceIndex - b.sentenceIndex)

    if (remaining.length === 0) return

    const stepNext = () => {
      if (isPlayingQueue || audioQueue.length > 0 || isTurnAborted(forTurnId)) {
        silentSubtitleTimer = 0
        return
      }
      const nextMeta = remaining.shift()
      if (!nextMeta) {
        silentSubtitleTimer = 0
        return
      }
      applySubtitleForSentence(
        nextMeta.turnId,
        nextMeta.sentenceIndex,
        nextMeta.text,
        nextMeta.mossTakeover,
      )
      if (remaining.length > 0) {
        const readMs = Math.min(4500, Math.max(1400, nextMeta.text.length * 185))
        silentSubtitleTimer = window.setTimeout(stepNext, readMs)
      } else {
        silentSubtitleTimer = 0
      }
    }

    // 若首句刚静态上屏（无音频兜底模式），留出首句阅读时间再切下一句
    const initialDelay =
      currentPlayingTurnId === forTurnId
        ? Math.min(4200, Math.max(1300, (subtitle.value || '').length * 180))
        : 0
    if (initialDelay > 0) {
      silentSubtitleTimer = window.setTimeout(stepNext, initialDelay)
    } else {
      stepNext()
    }
  }

  function markAiSpeakingActive() {
    if (aiTailTimer) {
      clearTimeout(aiTailTimer)
      aiTailTimer = 0
    }
    aiSpeakingOrTail.value = true
  }

  function scheduleAiSpeakingTailEnd(delayMs: number) {
    if (aiTailTimer) clearTimeout(aiTailTimer)
    aiTailTimer = window.setTimeout(() => {
      aiTailTimer = 0
      if (!isPlayingQueue) {
        aiSpeakingOrTail.value = false
      }
    }, delayMs)
  }

  function boostOpusSdpQuality(sdp: string): string {
    return sdp.replace(/a=fmtp:(\d+)\s+([^\r\n]+)/g, (line, pt, params) => {
      if (!/minptime=/i.test(params)) return line
      let next = params
      if (!/maxaveragebitrate=/i.test(next)) next += ';maxaveragebitrate=128000'
      if (!/usedtx=/i.test(next)) next += ';usedtx=0'
      return `a=fmtp:${pt} ${next}`
    })
  }

  function enforceZeroRtcPlayoutDelay() {
    if (!aecRxReceiver) return
    try {
      ;(aecRxReceiver as any).playoutDelayHint = 0
      if ('jitterBufferTarget' in aecRxReceiver) {
        ;(aecRxReceiver as any).jitterBufferTarget = 0
      }
    } catch {}
  }

  function syncAecElementLiveEdge() {
    enforceZeroRtcPlayoutDelay()
    if (!aecBridgeReady || !aecAudioEl || !aecRxStream) return
    try {
      const buf = aecAudioEl.buffered
      if (buf && buf.length > 0) {
        const liveEnd = buf.end(buf.length - 1)
        const lagSec = liveEnd - aecAudioEl.currentTime
        // 一旦后台标签页节流导致 <audio> 累积 >120ms 历史静音缓冲，立即跳回实时边缘消除音画错位
        if (Number.isFinite(lagSec) && lagSec > 0.12) {
          aecAudioEl.currentTime = Math.max(0, liveEnd - 0.015)
        }
      }
      if (aecAudioEl.paused) {
        tryActivateAecAudioElement()
      }
    } catch {}
  }

  function refreshRtcPlayoutLagEstimate() {
    if (!aecBridgeReady || !aecRxReceiver || typeof aecRxReceiver.getStats !== 'function') {
      lastRtcPlayoutLagMs = 0
      return
    }
    aecRxReceiver
      .getStats()
      .then((report) => {
        report.forEach((stat: any) => {
          if (
            stat.type === 'inbound-rtp' &&
            typeof stat.jitterBufferDelay === 'number' &&
            typeof stat.jitterBufferEmittedCount === 'number' &&
            stat.jitterBufferEmittedCount > 0
          ) {
            const avgJbMs = (stat.jitterBufferDelay / stat.jitterBufferEmittedCount) * 1000
            // 叠加 Opus 20ms 帧打包 + <audio> 渲染管线固定余量
            lastRtcPlayoutLagMs = Math.min(380, Math.max(45, Math.round(avgJbMs + 48)))
          }
        })
      })
      .catch(() => {})
  }

  function getSubtitlePlayoutAlignMs(): number {
    if (!audioCtx) return 0
    const ctxOutMs =
      typeof (audioCtx as any).outputLatency === 'number'
        ? Math.round((audioCtx as any).outputLatency * 1000)
        : 25
    const bridgeMs = aecBridgeReady ? lastRtcPlayoutLagMs : 0
    return Math.min(420, Math.max(0, ctxOutMs + bridgeMs))
  }

  function tryActivateAecAudioElement() {
    if (!aecAudioEl || !audioCtx || !directDestGain) return
    if (!aecAudioEl.srcObject || !aecPcRx) return
    enforceZeroRtcPlayoutDelay()
    aecAudioEl
      .play()
      .then(() => {
        if (!aecAudioEl || aecAudioEl.paused || !audioCtx || !directDestGain || !aecPcRx) return
        aecBridgeReady = true
        // 已成功切入低延迟 WebRTC RTCPeerConnection AEC 参考流，静音 AudioContext 直出通路避免双声叠加
        directDestGain.gain.setValueAtTime(0, audioCtx.currentTime)
      })
      .catch(() => {
        // 首次手势解锁前保持 AudioContext 直出兜底，绝不丢声
        aecBridgeReady = false
        if (directDestGain && audioCtx) {
          directDestGain.gain.setValueAtTime(1.0, audioCtx.currentTime)
        }
      })
  }

  async function setupBrowserAecOutputBridge() {
    if (!audioCtx || !masterGain || typeof document === 'undefined') return
    try {
      streamDest = audioCtx.createMediaStreamDestination()
      masterGain.connect(streamDest)

      const el = document.createElement('audio')
      el.autoplay = true
      el.setAttribute('playsinline', 'true')
      el.setAttribute('webkit-playsinline', 'true')
      el.setAttribute('aria-hidden', 'true')
      el.style.display = 'none'
      document.body.appendChild(el)
      aecAudioEl = el

      // 修复 Chromium Bug #687574：将 WebAudio 合成总线经页内 127.0.0.1 零网络离线 RTCPeerConnection 环回送入 <audio>，
      // 使浏览器底层 C++ WebRTC AEC3 回声消除器拿到精确的 TTS 参考信号；
      // 注意：严禁退化为 raw `streamDest.stream -> <audio>`（既不进 WebRTC AEC3 又会产生 1~2.5s <audio> 缓冲漂移导致字幕抢跑）！
      if (typeof RTCPeerConnection !== 'undefined') {
        const pc1 = new RTCPeerConnection({ iceServers: [] })
        const pc2 = new RTCPeerConnection({ iceServers: [] })
        aecPcTx = pc1
        aecPcRx = pc2

        let settled = false
        const fallbackToDirectWebAudio = () => {
          if (settled) return
          settled = true
          aecBridgeReady = false
          aecRxReceiver = null
          aecRxStream = null
          try {
            pc1.close()
            pc2.close()
          } catch {}
          aecPcTx = null
          aecPcRx = null
          if (aecAudioEl) {
            try {
              aecAudioEl.pause()
              aecAudioEl.srcObject = null
            } catch {}
          }
          if (directDestGain && audioCtx) {
            directDestGain.gain.setValueAtTime(1.0, audioCtx.currentTime)
          }
        }

        const fallbackTimer = window.setTimeout(fallbackToDirectWebAudio, 3200)

        pc1.onicecandidate = (e) => {
          if (e.candidate) pc2.addIceCandidate(e.candidate).catch(() => {})
        }
        pc2.onicecandidate = (e) => {
          if (e.candidate) pc1.addIceCandidate(e.candidate).catch(() => {})
        }
        pc2.ontrack = (ev) => {
          if (!aecAudioEl) return
          aecRxReceiver = ev.receiver || null
          enforceZeroRtcPlayoutDelay()
          const rxStream = ev.streams?.[0] || new MediaStream([ev.track])
          aecRxStream = rxStream
          aecAudioEl.srcObject = rxStream
          tryActivateAecAudioElement()
        }
        const checkConnected = () => {
          const iceSt = pc2.iceConnectionState
          const connSt = pc2.connectionState
          if (
            iceSt === 'connected' ||
            iceSt === 'completed' ||
            connSt === 'connected'
          ) {
            settled = true
            clearTimeout(fallbackTimer)
            enforceZeroRtcPlayoutDelay()
            tryActivateAecAudioElement()
          } else if (iceSt === 'failed' || connSt === 'failed') {
            clearTimeout(fallbackTimer)
            fallbackToDirectWebAudio()
          }
        }
        pc2.oniceconnectionstatechange = checkConnected
        pc2.onconnectionstatechange = checkConnected

        for (const track of streamDest.stream.getAudioTracks()) {
          pc1.addTrack(track, streamDest.stream)
        }
        const offer = await pc1.createOffer()
        await pc1.setLocalDescription({ type: 'offer', sdp: boostOpusSdpQuality(offer.sdp || '') })
        await pc2.setRemoteDescription(pc1.localDescription!)
        const answer = await pc2.createAnswer()
        await pc2.setLocalDescription({ type: 'answer', sdp: boostOpusSdpQuality(answer.sdp || '') })
        await pc1.setRemoteDescription(pc2.localDescription!)
      }
    } catch {
      aecBridgeReady = false
      if (directDestGain && audioCtx) {
        directDestGain.gain.setValueAtTime(1.0, audioCtx.currentTime)
      }
    }
  }

  function ensureAudioContext() {
    if (!audioCtx) {
      const Ctx = window.AudioContext || (window as any).webkitAudioContext
      audioCtx = new Ctx()
      analyser = audioCtx.createAnalyser()
      analyser.fftSize = 512
      analyser.smoothingTimeConstant = 0.58
      masterGain = audioCtx.createGain()
      masterGain.gain.value = 1.0
      directDestGain = audioCtx.createGain()
      directDestGain.gain.value = 1.0
      analyser.connect(masterGain)
      masterGain.connect(directDestGain)
      directDestGain.connect(audioCtx.destination)

      // 构建《流浪地球》MOSS 550W 连续空间站控制室声学母线（93% 无相位失真直达声 + 7% 36ms预延迟跨句连续微空间卷积混响，避免分块截断与梳状空心失真）
      const subCut = audioCtx.createBiquadFilter()
      subCut.type = 'highpass'
      subCut.frequency.value = 52
      subCut.Q.value = 0.707

      const dryBus = audioCtx.createGain()
      dryBus.gain.value = 0.94

      const sr = audioCtx.sampleRate
      const irLen = Math.floor(sr * 0.85)
      const preSamples = Math.floor(sr * 0.036)
      const irBuf = audioCtx.createBuffer(1, irLen, sr)
      const irData = irBuf.getChannelData(0)
      let seed = 550550
      for (let i = preSamples; i < irLen; i++) {
        seed = (seed * 1664525 + 1013904223) >>> 0
        const white = (seed / 2147483648.0) - 1.0
        const t = (i - preSamples) / sr
        irData[i] = white * Math.exp(-t / 0.22) * 0.18
      }
      for (const [ms, amp] of [[36, 0.42], [51, 0.28], [68, 0.18]] as const) {
        const idx = Math.floor(sr * ms * 0.001)
        if (idx < irLen) irData[idx] += amp * 0.22
      }
      const spaceConv = audioCtx.createConvolver()
      spaceConv.buffer = irBuf

      const revHp = audioCtx.createBiquadFilter()
      revHp.type = 'highpass'
      revHp.frequency.value = 240
      const revLp = audioCtx.createBiquadFilter()
      revLp.type = 'lowpass'
      revLp.frequency.value = 4200
      const wetBus = audioCtx.createGain()
      wetBus.gain.value = 0.085

      const safetyLimiter = audioCtx.createDynamicsCompressor()
      safetyLimiter.threshold.value = -2.5
      safetyLimiter.knee.value = 4
      safetyLimiter.ratio.value = 10.0
      safetyLimiter.attack.value = 0.002
      safetyLimiter.release.value = 0.08

      subCut.connect(dryBus)
      dryBus.connect(safetyLimiter)

      subCut.connect(spaceConv)
      spaceConv.connect(revHp)
      revHp.connect(revLp)
      revLp.connect(wetBus)
      wetBus.connect(safetyLimiter)

      safetyLimiter.connect(analyser)

      mossInputNode = subCut
      startLipSyncLoop()
      void setupBrowserAecOutputBridge()
    }
    if (audioCtx.state === 'suspended') {
      audioCtx.resume().catch(() => {})
    }
    if (!aecBridgeReady || (aecAudioEl && aecAudioEl.paused)) {
      tryActivateAecAudioElement()
    }
  }

  function playMossTelemetryChime() {
    if (!audioCtx || !analyser) return
    try {
      const now = audioCtx.currentTime
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.type = 'sine'
      osc.frequency.setValueAtTime(740, now)
      osc.frequency.setValueAtTime(1110, now + 0.045)

      gain.gain.setValueAtTime(0.001, now)
      gain.gain.linearRampToValueAtTime(0.055, now + 0.012)
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.115)

      osc.connect(gain)
      gain.connect(analyser)
      osc.start(now)
      osc.stop(now + 0.12)
    } catch {}
  }

  function playWakeAlertChime(isSleep = false) {
    ensureAudioContext()
    if (!audioCtx || !analyser) return
    try {
      const now = audioCtx.currentTime
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.type = 'sine'
      if (isSleep) {
        osc.frequency.setValueAtTime(660, now)
        osc.frequency.setValueAtTime(440, now + 0.06)
      } else {
        osc.frequency.setValueAtTime(587.33, now)
        osc.frequency.setValueAtTime(880, now + 0.055)
      }
      gain.gain.setValueAtTime(0.001, now)
      gain.gain.linearRampToValueAtTime(isSleep ? 0.045 : 0.075, now + 0.015)
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14)
      osc.connect(gain)
      gain.connect(analyser)
      osc.start(now)
      osc.stop(now + 0.145)
    } catch {}
  }

  function startLipSyncLoop() {
    const bins = new Uint8Array(256)
    const tick = () => {
      if (analyser && isPlayingQueue) {
        analyser.getByteFrequencyData(bins)
        // 三频段共振峰提取 (适配 44.1/48kHz WebAudio -> VRM 五元音 aa/ih/ou/ee/oh 0ms 驱动)
        let f1Sum = 0 // ~180-750Hz 第一共振峰 (开口度: aa / oh)
        let f2LowSum = 0 // ~840-1850Hz 中频圆唇/后元音 (ou / oh / aa)
        let f2HighSum = 0 // ~1950-4200Hz 高频展唇/前元音 (ee / ih)
        for (let i = 2; i <= 8; i++) f1Sum += bins[i]
        for (let i = 9; i <= 20; i++) f2LowSum += bins[i]
        for (let i = 21; i <= 45; i++) f2HighSum += bins[i]

        const eLow = f1Sum / (7 * 255)
        const eMid = f2LowSum / (12 * 255)
        const eHigh = f2HighSum / (25 * 255)
        const energy = eLow * 0.5 + eMid * 0.32 + eHigh * 0.18
        const targetOpen = Math.min(1, Math.max(0, (energy - 0.035) * 3.0))
        mouthOpen.value = mouthOpen.value * 0.32 + targetOpen * 0.68

        if (targetOpen > 0.04) {
          const tAa = Math.min(1, Math.max(0, (eLow * 1.15 + eMid * 0.45 - 0.06) * 2.4))
          const tOh = Math.min(1, Math.max(0, (eLow * 0.9 + eMid * 0.85 - eHigh * 0.4 - 0.08) * 1.85))
          const tOu = Math.min(1, Math.max(0, (eLow * 0.75 - eMid * 0.25 - eHigh * 0.5 - 0.05) * 1.9))
          const tEe = Math.min(1, Math.max(0, (eMid * 0.55 + eHigh * 1.35 - 0.05) * 2.3))
          const tIh = Math.min(1, Math.max(0, (eHigh * 1.55 - eLow * 0.2 - 0.04) * 2.2))

          // 归一化抑制过曝，防止多个元音同时拉满导致嘴部网格拉伸过度
          const totalWeight = tAa + tOh + tOu + tEe + tIh + 0.001
          const norm = totalWeight > 1.25 ? 1.25 / totalWeight : 1.0

          mouthVowels.aa = mouthVowels.aa * 0.34 + tAa * norm * 0.66
          mouthVowels.oh = mouthVowels.oh * 0.38 + tOh * norm * 0.62
          mouthVowels.ou = mouthVowels.ou * 0.4 + tOu * norm * 0.6
          mouthVowels.ee = mouthVowels.ee * 0.36 + tEe * norm * 0.64
          mouthVowels.ih = mouthVowels.ih * 0.36 + tIh * norm * 0.64
        } else {
          mouthVowels.aa *= 0.55
          mouthVowels.oh *= 0.55
          mouthVowels.ou *= 0.55
          mouthVowels.ee *= 0.55
          mouthVowels.ih *= 0.55
        }
      } else {
        mouthOpen.value = mouthOpen.value * 0.62
        if (mouthOpen.value < 0.01) mouthOpen.value = 0
        mouthVowels.aa = mouthVowels.aa > 0.01 ? mouthVowels.aa * 0.6 : 0
        mouthVowels.oh = mouthVowels.oh > 0.01 ? mouthVowels.oh * 0.6 : 0
        mouthVowels.ou = mouthVowels.ou > 0.01 ? mouthVowels.ou * 0.6 : 0
        mouthVowels.ee = mouthVowels.ee > 0.01 ? mouthVowels.ee * 0.6 : 0
        mouthVowels.ih = mouthVowels.ih > 0.01 ? mouthVowels.ih * 0.6 : 0
      }
      rafId = requestAnimationFrame(tick)
    }
    rafId = requestAnimationFrame(tick)
  }

  let held = false
  let localHold = false
  const peerHolds = new Set<string>()
  let currentRate = 1
  let tired = false

  // Freeze the source cursor as well as the output. A false alarm must not ACK skipped speech.
  function holdSpeech(value: boolean) {
    if (localHold === value) return
    localHold = value
    applyHolds()
    if (activeTurnId && ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt', phase: value ? 'hold' : 'release', turn_id: activeTurnId }))
    }
  }

  function applyHolds() {
    held = localHold || peerHolds.size > 0
    if (currentSource) currentSource.playbackRate.value = held ? 0 : currentRate
    setAudioDucked(false)
  }

  function setAudioDucked(ducked: boolean) {
    if (!audioCtx || !masterGain) return
    try {
      // -26dB (0.05) 极速增益调制：纯扬声器回声在 60ms 内等比衰减 95%，而真实主驾人声保持不变
      const target = held ? 0 : ducked ? 0.05 : 1.0
      const tc = held ? 0.002 : ducked ? 0.012 : 0.022
      masterGain.gain.cancelScheduledValues(audioCtx.currentTime)
      masterGain.gain.setTargetAtTime(target, audioCtx.currentTime, tc)
    } catch {}
  }

  function stopAudioImmediately() {
    pendingGesture.value = { kind: 'cancel', seq: ++gestureSeq }
    performed = false
    initiative = undefined
    mossTakeoverActive.value = false
    held = localHold = false
    peerHolds.clear()
    tired = false
    queueSessionId += 1
    releaseStartupBuffer?.()
    clearSilentSubtitleTimer()
    clearSubtitleSyncTimer()
    // 通过 WebAudio 总线瞬时静音，严禁设置 aecAudioEl.muted = true（否则触发 Chromium 静音媒体节流积压缓冲导致后续音画错位）！
    if (audioCtx && masterGain) {
      try {
        masterGain.gain.cancelScheduledValues(audioCtx.currentTime)
        masterGain.gain.setValueAtTime(0.0001, audioCtx.currentTime)
      } catch {}
    }
    if (activeTurnId) markTurnAborted(activeTurnId)
    if (currentPlayingTurnId) markTurnAborted(currentPlayingTurnId)
    for (const qItem of audioQueue) {
      if (qItem.turnId) markTurnAborted(qItem.turnId)
    }
    audioQueue.length = 0
    pendingSentences.clear()
    playedSentenceKeys.clear()
    preDisplayedTurnId = ''
    currentPlayingTurnId = ''
    currentPlayingSentenceIdx = -1
    if (currentSource) {
      try {
        currentSource.onended = null
        currentSource.stop()
        currentSource.disconnect()
      } catch {}
      currentSource = null
    }
    if (currentSourceResolve) {
      const r = currentSourceResolve
      currentSourceResolve = null
      r()
    }
    isPlayingQueue = false
    scheduleAiSpeakingTailEnd(180)
    if (trailMateStatus.value === 'speaking') {
      trailMateStatus.value = 'idle'
    }
    mouthOpen.value = 0
    mouthVowels.aa = 0
    mouthVowels.ih = 0
    mouthVowels.ou = 0
    mouthVowels.ee = 0
    mouthVowels.oh = 0
  }

  function sendSentenceAck(turnId: string, sentenceIndex: number, text: string) {
    if (!turnId || isTurnAborted(turnId)) return
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'sentence_ack',
          turn_id: turnId,
          sentence_index: sentenceIndex,
          spoken_text: text,
        }),
      )
    }
  }

  async function enqueueBase64Audio(
    b64: string,
    turnId: string,
    sentenceIndex: number,
    text: string,
    isSentenceTail: boolean,
    nativeProsody: boolean,
    voiceStyle = 'xiaoyi',
    mossTakeover?: boolean,
    cosyStream = false,
  ) {
    // 已被主驾开口打断的旧轮次，严禁任何在途残余分片重新入队发声！
    if (isTurnAborted(turnId)) return
    if (turnId) activeTurnId = turnId
    clearSilentSubtitleTimer()
    ensureAudioContext()
    const binStr = atob(b64)
    const bytes = new Uint8Array(binStr.length)
    for (let i = 0; i < binStr.length; i++) {
      bytes[i] = binStr.charCodeAt(i)
    }
    const rawBuf = bytes.buffer
    // 入队瞬间立即在后台线程预解码 AudioBuffer，消除上一句播完 onended 后的异步解码卡顿空窗！
    const decodedPromise = audioCtx ? audioCtx.decodeAudioData(rawBuf.slice(0)) : undefined
    decodedPromise?.catch(() => {})
    audioQueue.push({
      cosyStream,
      buffer: rawBuf,
      decodedPromise,
      turnId,
      sentenceIndex,
      text,
      isSentenceTail,
      nativeProsody,
      voiceStyle,
      mossTakeover,
    })
    releaseStartupBuffer?.()
    if (!isPlayingQueue) {
      void drainAudioQueue()
    }
  }

  async function drainAudioQueue() {
    if (isPlayingQueue || !audioCtx || !analyser) return
    const session = queueSessionId
    isPlayingQueue = true

    if (masterGain) {
      try {
        masterGain.gain.cancelScheduledValues(audioCtx.currentTime)
        masterGain.gain.setValueAtTime(held ? 0 : 1, audioCtx.currentTime)
      } catch {}
    }
    if (aecAudioEl && aecPcRx) {
      if (!aecBridgeReady || aecAudioEl.paused) {
        tryActivateAecAudioElement()
      } else {
        syncAecElementLiveEdge()
      }
      refreshRtcPlayoutLagEstimate()
    }
    markAiSpeakingActive()
    trailMateStatus.value = 'speaking'

    while (audioQueue.length > 0 && session === queueSessionId) {
      const item = audioQueue.shift()!
      if (isTurnAborted(item.turnId)) {
        continue
      }
      try {
        markAiSpeakingActive()
        const audioBuffer = item.decodedPromise
          ? await item.decodedPromise
          : await audioCtx.decodeAudioData(item.buffer.slice(0))
        if (session !== queueSessionId || isTurnAborted(item.turnId)) {
          if (session !== queueSessionId) return
          continue
        }

        // Give unusually short CosyVoice opening fragments a little headroom.
        // A new packet or local interrupt releases the wait immediately.
        if (item.cosyStream && !item.isSentenceTail && item.sentenceIndex === 0 &&
            currentPlayingTurnId !== item.turnId && !audioQueue.length && audioBuffer.duration < 0.75) {
          const waitMs = Math.min(180, (0.75 - audioBuffer.duration) * 1000)
          await new Promise<void>((resolve) => {
            const timer = window.setTimeout(release, waitMs)
            function release() {
              window.clearTimeout(timer)
              releaseStartupBuffer = undefined
              resolve()
            }
            releaseStartupBuffer = release
          })
          if (session !== queueSessionId) return
          if (isTurnAborted(item.turnId)) continue
        }

        if (audioCtx.state === 'suspended') {
          await Promise.race([
            audioCtx.resume().catch(() => {}),
            new Promise<void>((r) => window.setTimeout(r, 110)),
          ])
          if (session !== queueSessionId) return
        }

        // 帧级音画对齐：补偿 WebAudio 硬件输出 + WebRTC 环回管线传输延迟，确保上一句最后一个音节真正从扬声器播完才切下一句字幕！
        const needSwitchSubtitle =
          item.turnId !== currentPlayingTurnId ||
          item.sentenceIndex !== currentPlayingSentenceIdx
        if (needSwitchSubtitle) {
          clearSubtitleSyncTimer()
          const isFirstRenderedSentenceOfTurn = currentPlayingTurnId !== item.turnId
          const alignDelayMs = isFirstRenderedSentenceOfTurn ? 0 : getSubtitlePlayoutAlignMs()
          if (alignDelayMs <= 16 || audioCtx.state !== 'running') {
            applySubtitleForSentence(
              item.turnId,
              item.sentenceIndex,
              item.text,
              item.mossTakeover,
            )
          } else {
            // 先登记当前逻辑句号避免同一长句后续分片重复触发定时器，到扬声器真实出声时刻再更新屏幕文字
            currentPlayingTurnId = item.turnId
            currentPlayingSentenceIdx = item.sentenceIndex
            subtitleSyncTimer = window.setTimeout(() => {
              subtitleSyncTimer = 0
              if (session !== queueSessionId || isTurnAborted(item.turnId)) return
              applySubtitleForSentence(
                item.turnId,
                item.sentenceIndex,
                item.text,
                item.mossTakeover,
              )
            }, alignDelayMs)
          }
        } else {
          const key = `${item.turnId}:${item.sentenceIndex}`
          const first = pendingSentences.get(key)
          if (!playedSentenceKeys.has(key)) {
            cueSentence(item.turnId, first?.text || item.text, first?.brainProvider, item.mossTakeover)
          }
          playedSentenceKeys.add(key)
          pendingSentences.delete(key)
        }

        if (item.voiceStyle === 'moss' && item.sentenceIndex === 0 && item.turnId !== lastChimedTurnId) {
          lastChimedTurnId = item.turnId
          playMossTelemetryChime()
        }

        let finishedNormally = false
        if (audioCtx.state !== 'running') {
          // 首次点击解锁前的自动播报兜底：按该段音频真实秒数匀速展示字幕，杜绝队列死锁或瞬间闪完
          const waitMs = Math.min(12000, Math.max(450, Math.round(audioBuffer.duration * 1000)))
          await new Promise<void>((r) => window.setTimeout(r, waitMs))
          if (session !== queueSessionId) return
          // 字幕计时不代表音频已播放，不能发送 sentence_ack。
        } else {
          await new Promise<void>((resolve) => {
            if (!audioCtx || !analyser || session !== queueSessionId) return resolve()
            const src = audioCtx.createBufferSource()
            src.buffer = audioBuffer
            currentRate = item.voiceStyle === 'moss' || blackboard.cognitive_load === 'high'
              ? 1 : speechRate(item.nativeProsody ? 'neutral' : avatarEmotion.value,
                !item.nativeProsody && tired, voiceTiming.pace)
            src.playbackRate.value = held ? 0 : currentRate
            const destNode = item.voiceStyle === 'moss' && mossInputNode ? mossInputNode : analyser
            src.connect(destNode)
            currentSource = src
            currentSourceResolve = resolve
            src.onended = () => {
              if (currentSource === src) {
                currentSource = null
                finishedNormally = true
              }
              if (currentSourceResolve === resolve) {
                currentSourceResolve = null
              }
              resolve()
            }
            src.start(0)
            if (!held && voiceTiming.accepted && !voiceTiming.played) {
              voiceTiming.played = performance.now()
            }
          })
          if (session !== queueSessionId) return
        }
        if (finishedNormally && item.isSentenceTail) {
          refreshRtcPlayoutLagEstimate()
          sendSentenceAck(item.turnId, item.sentenceIndex, item.text)
        }
      } catch {
        if (session !== queueSessionId) return
        // 若某句音频解码异常，仍确保对应字幕已对齐展示，不吞字
        applySubtitleForSentence(item.turnId, item.sentenceIndex, item.text, item.mossTakeover)
      }
    }

    if (session !== queueSessionId) return
    isPlayingQueue = false
    // 若最后一句刚结束时仍有在途管线对齐定时器，确保其立即落盘展示
    const tailWaitMs = getSubtitlePlayoutAlignMs()
    // 保留 680ms+管线余量 房间混响与声学飞行尾音保护窗，防止最后半个字在空气中的残响被 VAD 当作新提问上传
    scheduleAiSpeakingTailEnd(680 + tailWaitMs)
    mossTakeoverActive.value = false
    if (trailMateStatus.value === 'speaking') {
      trailMateStatus.value = 'idle'
    }
    if (turnCompletedId && turnCompletedId === activeTurnId) {
      flushSilentPendingSubtitles(turnCompletedId)
    }
  }

  function applyMemoryOverview(ov: any) {
    if (!ov) return
    if (ov.trip_day) blackboard.trip_day = ov.trip_day
    if (ov.trip_profile) Object.assign(tripProfile, ov.trip_profile)
    if (ov.archive_stats) Object.assign(archiveStats, ov.archive_stats)
    if (ov.ledger_summary?.range_status) Object.assign(rangeStatus, ov.ledger_summary.range_status)
    if (Array.isArray(ov.capsules)) capsules.value = ov.capsules
    if (Array.isArray(ov.chronicles)) chronicles.value = ov.chronicles
    if (Array.isArray(ov.companion_memories)) companionMemories.value = ov.companion_memories
    if (Array.isArray(ov.timeline_events)) timelineEvents.value = ov.timeline_events
    if (Array.isArray(ov.custom_triggers)) customTriggers.value = ov.custom_triggers
    if (typeof ov.prefetched_brief === 'string') blackboard.prefetched_brief = ov.prefetched_brief
  }

  async function refreshMemoryOverview() {
    try {
      const r = await fetch('/api/agent/memory')
      if (r.ok) {
        const data = await r.json()
        applyMemoryOverview(data)
      }
    } catch {}
  }

  let speechActive = false
  function setSpeechActive(active: boolean) {
    speechActive = active
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'speech_active', active }))
  }

  let quietListener = false
  function setQuietListener(enabled: boolean) {
    quietListener = enabled
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'quiet_listener', enabled }))
  }

  function connect() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${proto}//${location.host}/ws/hud`
    ws = new WebSocket(wsUrl)

    ws.onopen = () => {
      connected.value = true
      if (quietListener) setQuietListener(true)
      if (speechActive) setSpeechActive(true)
    }

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        handleMessage(msg)
      } catch {}
    }

    ws.onclose = (ev) => {
      connected.value = false
      peerHolds.clear()
      applyHolds()
      if (ev.code === 4403) {
        window.dispatchEvent(new Event('tc-shutdown'))
        return
      }
      if (ev.code === 4401) {
        // 服务端开启了访问密码闸门且当前未登录/会话过期：停止自动重连，通知界面弹出密码登录
        window.dispatchEvent(new Event('tc-auth-required'))
        return
      }
      reconnectTimer = window.setTimeout(connect, 1800)
    }
  }

  function handleMessage(msg: any) {
    switch (msg.type) {
      case 'agent_task_changed':
      case 'agent_proposal_ready':
      case 'agent_artifact_ready':
        window.dispatchEvent(new CustomEvent('trailmate-agent', { detail: msg }))
        break
      case 'system_shutdown':
        window.dispatchEvent(new Event('tc-shutdown'))
        break
      case 'imu_status':
        window.dispatchEvent(new CustomEvent('imu-ack',{ detail:msg.accepted }))
        break
      case 'imu_motion':
        motionFeed.remote = msg.data ? {...msg.data, at:performance.now()} : undefined
        break
      case 'telemetry_tick': {
        if (!isPlayingQueue) {
          trailMateStatus.value = msg.copilot_status || 'idle'
        }
        networkTier.value = msg.network_tier || 'L1'
        rttMs.value = msg.rtt_ms ?? 65
        quietRemainingMin.value = msg.quiet_remaining_min ?? 0
        if (msg.voice_preset) voicePreset.value = msg.voice_preset
        if (msg.personality) personalityPreset.value = msg.personality
        if (typeof msg.auto_moss_hazard === 'boolean') autoMossHazard.value = msg.auto_moss_hazard
        climb30m.value = msg.climb_30m ?? 0
        Object.assign(telemetry, msg.telemetry || {})
        Object.assign(routeContext, {
          temporary_stop: null, local_weather: '', current_address: '', current_place: '',
          nearest_meal: null, nearest_parking: null, nearest_viewpoint: null, nearest_scenic: null, nearest_service: null,
        }, msg.route_context || {})
        Object.assign(blackboard, msg.blackboard || {})
        if (msg.parking) Object.assign(parking, msg.parking)
        Object.assign(capabilities, msg.capabilities || {})
        if (msg.trip_profile) Object.assign(tripProfile, msg.trip_profile)
        if (msg.archive_stats) Object.assign(archiveStats, msg.archive_stats)
        if (msg.range_status) Object.assign(rangeStatus, msg.range_status)
        if (msg.scout_report) scoutReport.value = msg.scout_report
        if (msg.preflight) preflight.value = msg.preflight
        if (msg.voiceprint) Object.assign(voiceprint, msg.voiceprint)
        if (msg.wakeword) Object.assign(wakeword, msg.wakeword)
        if (msg.companion_identity) Object.assign(companionIdentity, msg.companion_identity)
        altitudeHistory.value = msg.altitude_history || []
        scenarios.value = msg.scenarios || {}
        break
      }
      case 'voiceprint_sync': {
        if (msg.voiceprint) Object.assign(voiceprint, msg.voiceprint)
        break
      }
      case 'wakeword_sync': {
        if (msg.wakeword) Object.assign(wakeword, msg.wakeword)
        break
      }
      case 'companion_identity_sync': {
        if (msg.companion_identity) Object.assign(companionIdentity, msg.companion_identity)
        if (msg.wakeword) Object.assign(wakeword, msg.wakeword)
        break
      }
      case 'wakeword_event': {
        if (msg.wakeword) Object.assign(wakeword, msg.wakeword)
        if (msg.event === 'woken' || msg.event === 'woken_with_command') {
          playWakeAlertChime(false)
        } else if (msg.event === 'standby') {
          playWakeAlertChime(true)
        }
        break
      }
      case 'event_places': {
        if (msg.trip_id !== tripProfile.trip_id) break
        for (const change of msg.changes) {
          const event = timelineEvents.value.find(item => item.id === change.id)
          if (event) Object.assign(event, change)
          else if (change.trip_day === blackboard.trip_day) timelineEvents.value.push(change)
        }
        timelineEvents.value = timelineEvents.value.sort((a, b) => b.id - a.id).slice(0, 40)
        window.dispatchEvent(new CustomEvent('trailmate:event-places', { detail: msg }))
        break
      }
      case 'drive_events': {
        const incoming = (msg.events as TimelineEventItem[]).filter(e =>
          e.trip_id === tripProfile.trip_id && e.trip_day === blackboard.trip_day)
        if (incoming.length) {
          const unique = new Map([...timelineEvents.value, ...incoming].map(e => [e.id, e]))
          timelineEvents.value = Array.from(unique.values()).sort((a, b) => b.id - a.id).slice(0, 40)
        }
        break
      }
      case 'memory_sync': {
        applyMemoryOverview(msg.overview)
        break
      }
      case 'capsule_created': {
        const cap = msg.capsule as MemoryCapsuleItem
        if (cap && cap.id) {
          const idx = capsules.value.findIndex((c) => c.id === cap.id)
          if (idx >= 0) {
            capsules.value[idx] = cap
          } else {
            capsules.value.unshift(cap)
            if (capsules.value.length > 15) capsules.value.pop()
          }
        }
        break
      }
      case 'memory_recall_badge': {
        recallBadge.value = msg.badge || null
        break
      }
      case 'expression_picker_close':
        expressionPicker.value = 0
        break
      case 'expression_picker':
        expressionPicker.value++
        break
      case 'cockpit_control': {
        const notes: string[] = []
        if (msg.avatar_id) {
          avatarModelId.value = msg.avatar_id
          try {
            localStorage.setItem('trailmate_live2d', msg.avatar_id)
          } catch {}
          notes.push(`形象➔${msg.avatar_label || msg.avatar_id}`)
        }
        if (msg.voice_preset) {
          voicePreset.value = msg.voice_preset
          if (msg.voice_label) notes.push(`音色➔${msg.voice_label}`)
        }
        if (msg.personality) {
          personalityPreset.value = msg.personality
          if (msg.personality_label) notes.push(`性格➔${msg.personality_label}`)
        }
        if (typeof msg.auto_moss_hazard === 'boolean' && !msg.avatar_id) {
          autoMossHazard.value = msg.auto_moss_hazard
          notes.push(`险段MOSS➔${msg.auto_moss_hazard ? '开' : '关'}`)
        } else if (typeof msg.auto_moss_hazard === 'boolean') {
          autoMossHazard.value = msg.auto_moss_hazard
        }
        if (msg.wakeword) {
          Object.assign(wakeword, msg.wakeword)
        }
        if (msg.companion_identity) {
          Object.assign(companionIdentity, msg.companion_identity)
        }
        if (isGesture(msg.gesture)) {
          cue(msg.gesture)
          if (notes.length === 0) notes.push('触发互动动作')
        }
        if (notes.length > 0) {
          toolActionBadge.value = `🛠️ AI工具执行: ${notes.join(' · ')}`
          if (toolBadgeTimer) clearTimeout(toolBadgeTimer)
          toolBadgeTimer = window.setTimeout(() => {
            toolActionBadge.value = ''
          }, 9000)
        }
        break
      }
      case 'playback_hold': {
        if (msg.held && msg.turn_id === activeTurnId) peerHolds.add(msg.owner)
        else peerHolds.delete(msg.owner)
        applyHolds()
        break
      }
      case 'interrupt': {
        stopAudioImmediately()
        trailMateStatus.value = 'listening'
        break
      }
      case 'status': {
        if (!isPlayingQueue) {
          trailMateStatus.value = msg.copilot_status || 'idle'
        }
        if (msg.copilot_status === 'thinking') {
          avatarEmotion.value = 'thinking'
        }
        break
      }
      case 'user_transcript': {
        userTranscript.value = msg.text || ''
        performed = false
        cue(requestGesture(userTranscript.value, companionIdentity.assistant_name))
        tired = msg.voice_emotion === 'tired'
        if (msg.voice_id && msg.voice_id === voiceTiming.id) voiceTiming.accepted = performance.now()
        else voiceTiming.id = ''
        break
      }
      case 'avatar_emotion': {
        avatarEmotion.value = msg.emotion || 'happy'
        activeBrain.value = msg.brain_provider || ''
        if (msg.network_tier) networkTier.value = msg.network_tier
        mouthSmile.value = msg.emotion === 'warn' ? -0.15 : msg.emotion === 'care' ? 0.1 : 0.42
        break
      }
      case 'assistant_sentence': {
        if (isTurnAborted(msg.turn_id)) break
        const turnId = msg.turn_id || ''
        const sIdx = msg.sentence_index ?? 0
        if (turnId && turnId !== activeTurnId) {
          if (!isPlayingQueue && audioQueue.length === 0) {
            pendingSentences.clear()
            playedSentenceKeys.clear()
            turnCompletedId = ''
          }
          activeTurnId = turnId
        }

        const meta: PendingSentenceMeta = {
          turnId,
          sentenceIndex: sIdx,
          text: msg.text || '',
          brainProvider: msg.brain_provider,
          personaStance: msg.persona_stance,
          mossTakeover: typeof msg.moss_takeover === 'boolean' ? msg.moss_takeover : undefined,
        }
        pendingSentences.set(`${turnId}:${sIdx}`, meta)

        // 仅在本轮首句且当前喇叭空闲时提前上屏消除首包等待感；后续第 2、3… 句一律挂起，等上一句语音真实播完再同步切屏！
        if (!isPlayingQueue && audioQueue.length === 0 && preDisplayedTurnId !== turnId) {
          preDisplayedTurnId = turnId
          subtitle.value = meta.text
          if (meta.brainProvider) activeBrain.value = meta.brainProvider
          if (meta.personaStance) blackboard.persona_stance = meta.personaStance
          if (typeof meta.mossTakeover === 'boolean') mossTakeoverActive.value = meta.mossTakeover
          currentPlayingTurnId = turnId
          currentPlayingSentenceIdx = sIdx
        }
        break
      }
      case 'audio_chunk': {
        activeTts.value = msg.tts_provider || ''
        if (msg.audio_b64) {
          if (msg.initiative && !isTurnAborted(msg.turn_id)) {
            initiative = {turn: msg.turn_id, kind: msg.initiative}
          }
          enqueueBase64Audio(
            msg.audio_b64,
            msg.turn_id || '',
            msg.sentence_index ?? 0,
            msg.text || '',
            Boolean(msg.is_sentence_tail),
            msg.tts_provider === 'local_sherpa_onnx' || msg.tts_provider?.startsWith('edge_neural_'),
            msg.voice_style || voicePreset.value,
            typeof msg.moss_takeover === 'boolean' ? msg.moss_takeover : undefined,
            msg.tts_provider === 'local_cosyvoice2_gpu',
          )
        }
        break
      }
      case 'silent_glance':
        if (avatarModelId.value === 'mao_pro' && trailMateStatus.value === 'idle' &&
            !quietListener && blackboard.cognitive_load === 'low' && blackboard.persona_stance !== 'focused_buddy' &&
            (msg.slot === 'left' || msg.slot === 'right')) {
          pendingGesture.value = { kind: msg.slot === 'left' ? 'look_left' : 'look_right', seq: ++gestureSeq, automatic: true }
        }
        break
      case 'window_snapshot': {
        latestSnapshot.value = {
          data_url: msg.data_url,
          filename: msg.filename,
          altitude_m: msg.altitude_m,
          milestone_name: msg.milestone_name,
          size_kb: msg.size_kb,
          camera_slot: msg.camera_slot,
          used_onset_latch: msg.used_onset_latch,
          all_views: msg.all_views,
        }
        break
      }
      case 'turn_complete': {
        turnCompletedId = msg.turn_id || activeTurnId
        if (!isPlayingQueue && audioQueue.length === 0) {
          trailMateStatus.value = 'idle'
          flushSilentPendingSubtitles(turnCompletedId)
        }
        break
      }
    }
  }

  function sendImu(data: Forces|null) {
    if (ws?.readyState !== WebSocket.OPEN || ws.bufferedAmount > 4096) return false
    ws.send(JSON.stringify({type:'imu',data}))
    return true
  }

  function notifySpeechOnset() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'speech_onset' }))
    } else {
      fetch('/api/speech/onset', { method: 'POST' }).catch(() => {})
    }
  }

  function sendUserText(text: string, capturePhoto = false, cameraSlots?: string[]) {
    ensureAudioContext()
    stopAudioImmediately()
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'user_text',
          text,
          capture_photo: capturePhoto,
          camera_slots: cameraSlots,
        }),
      )
    } else {
      fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, capture_photo: capturePhoto, camera_slots: cameraSlots }),
      }).catch(() => {})
    }
  }

  function sendInterrupt() {
    ensureAudioContext()
    stopAudioImmediately()
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt' }))
    } else {
      fetch('/api/interrupt', { method: 'POST' }).catch(() => {})
    }
  }

  function handleVisibilityChange() {
    if (typeof document !== 'undefined' && document.visibilityState === 'visible' && !isPlayingQueue) {
      enforceZeroRtcPlayoutDelay()
      // 从后台切回前台且当前空闲时，热重置一次 <audio> MediaStream 渲染队列，彻底清空后台节流可能积压的静音帧
      if (aecBridgeReady && aecAudioEl && aecRxStream) {
        try {
          aecAudioEl.srcObject = aecRxStream
          tryActivateAecAudioElement()
        } catch {}
      }
    }
  }

  onMounted(() => {
    connect()
    refreshMemoryOverview()
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }
  })

  onUnmounted(() => {
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
    if (reconnectTimer) clearTimeout(reconnectTimer)
    if (aiTailTimer) clearTimeout(aiTailTimer)
    clearSilentSubtitleTimer()
    clearSubtitleSyncTimer()
    if (rafId) cancelAnimationFrame(rafId)
    if (ws) {
      ws.onclose = null
      ws.close()
    }
    stopAudioImmediately()
    void audioCtx?.close().catch(() => {})
    try {
      aecPcTx?.close()
      aecPcRx?.close()
    } catch {}
    if (aecAudioEl?.parentNode) {
      aecAudioEl.parentNode.removeChild(aecAudioEl)
    }
  })

  return {
    connected,
    trailMateStatus,
    aiSpeakingOrTail,
    avatarEmotion,
    networkTier,
    rttMs,
    quietRemainingMin,
    activeBrain,
    activeTts,
    avatarModelId,
    personalityPreset,
    voicePreset,
    autoMossHazard,
    mossTakeoverActive,
    companionIdentity,
    expressionPicker,
    pendingGesture,
    toolActionBadge,
    subtitle,
    userTranscript,
    recallBadge,
    mouthOpen,
    mouthSmile,
    mouthVowels,
    telemetry,
    preflight,
    voiceprint,
    wakeword,
    blackboard,
    parking,
    capabilities,
    climb30m,
    routeContext,
    altitudeHistory,
    scenarios,
    latestSnapshot,
    capsules,
    chronicles,
    companionMemories,
    timelineEvents,
    customTriggers,
    tripProfile,
    archiveStats,
    rangeStatus,
    scoutReport,
    ensureAudioContext,
    setAudioDucked,
    holdSpeech,
    setQuietListener,
    setSpeechActive,
    sendImu,
    notifySpeechOnset,
    sendUserText,
    sendInterrupt,
    refreshMemoryOverview,
  }
}
