<script setup lang="ts">
import { computed, onBeforeUnmount, onUnmounted, ref, watch } from 'vue'
import CameraPreview from './CameraPreview.vue'
import CameraIndicators from './CameraIndicators.vue'
import AgentNotice from './AgentNotice.vue'
import HudIcon, { stripEmoji } from './HudIcon.vue'
import Live2dAvatarCanvas, {
  AVATAR_PRESETS,
  type AvatarModelId,
  type AvatarPreset,
  type VoiceChoiceId,
} from './Live2dAvatarCanvas.vue'
import MossCoreStage from './MossCoreStage.vue'
import ThreeAvatarCanvas from './ThreeAvatarCanvas.vue'
import { maoStates, maoLabels, type MaoAction } from './maoMotion'
import { isMaoRequest, type GestureEvent } from '../composables/dialogueGestures'
import type { CameraStatus, MouthVowels, PersonalityId, RecallBadgeItem } from '../composables/useTrailMateWs'
import { voiceTiming } from '../composables/voiceTiming'
import { useHandsFreeVad, type VoiceprintInfo, type WakewordInfo } from '../composables/useHandsFreeVad'

type VoicePresetId = VoiceChoiceId

const props = defineProps<{
  cameraStatus: CameraStatus | null
  availableSlots: string[]
  parkingPose?: string
  driveMotion?: import('./driveMotion').DrivePulse | null
  maoExpression: boolean
  expressionPicker: number
  expressionId: string
  expressionLabel: string
  expressionActive: boolean
  allowAttention?: boolean
  cruising?: boolean
  highCognitiveLoad?: boolean
  avatarModelId: string
  personalityPreset: PersonalityId
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  aiSpeakingOrTail?: boolean
  personaStance: 'chill_banter' | 'shared_awe' | 'focused_buddy'
  tripDay: number
  mouthOpen: number
  mouthVowels: MouthVowels
  voicePreset: VoicePresetId
  autoMossHazard: boolean
  mossTakeoverActive: boolean
  pendingGesture: GestureEvent | null
  taskTripId?: string
  taskConnected?: boolean
  toolActionBadge: string
  subtitle: string
  userTranscript: string
  recallBadge: RecallBadgeItem | null
  voiceprint?: VoiceprintInfo
  wakeword?: WakewordInfo
  assistantName?: string
}>()

const emit = defineEmits<{
  (e: 'send', text: string, capturePhoto?: boolean, cameraSlots?: string[]): void
  (e: 'interrupt'): void
  (e: 'holdSpeech', held: boolean): void
  (e: 'quietListener', enabled: boolean): void
  (e: 'speechOnset'): void
  (e: 'speechActive', active: boolean): void
  (e: 'softDuck', ducked: boolean): void
  (e: 'openVocab'): void
}>()

const VALID_IDS = AVATAR_PRESETS.map((p) => p.id)
const rawSaved =
  props.avatarModelId ||
  (typeof localStorage !== 'undefined' && (localStorage.getItem('trailmate_live2d') ?? localStorage.getItem('tibet_copilot_live2d'))) ||
  'mao_pro'
const activeAvatarId = ref<AvatarModelId>(
  VALID_IDS.includes(rawSaved as AvatarModelId) ? (rawSaved as AvatarModelId) : 'mao_pro',
)

// 统一收敛为清爽三标签「角色·声线·收音」抽屉 + 可选「快捷指令」微菜单
const activePopover = ref<'none' | 'studio' | 'prompts' | 'devices'>('none')
const studioTab = ref<'avatar' | 'voice' | 'audio' | 'expression'>('avatar')
const drawerFilter = ref<'all' | 'male' | 'female' | 'special'>('all')

// 渲染偏好只属于当前屏幕，不覆盖服务端形象、唤醒词或音色。
type AvatarMode = '2d' | '3d'
const avatarMode = ref<AvatarMode>('2d')
const threeModels = [
  { id: 'wish', name: '星愿' },
  { id: 'Vivi', name: '薇薇' },
  { id: 'Victoria_Rubin', name: '维多利亚' },
  { id: 'Sendagaya_Shino', name: '诗乃' },
  { id: 'Vita', name: '维塔' },
  { id: 'traveller', name: '旅行搭档' },
]
const selectedThree = ref(threeModels[threeModels.length - 1])
try {
  if (localStorage.getItem('trailmate_avatar_mode') === '3d') avatarMode.value = '3d'
  const saved = localStorage.getItem('trailmate_three_model')
  selectedThree.value = threeModels.find(m => m.id === saved) ?? selectedThree.value
} catch {}
const showThree = computed(() => avatarMode.value === '3d')
const modeNotice = ref('')
let noticeTimer = 0

function selectMode(mode: AvatarMode, model = selectedThree.value) {
  selectedThree.value = model
  clearTimeout(noticeTimer)
  modeNotice.value = ''
  avatarMode.value = mode
  activePopover.value = 'none'
  try {
    localStorage.setItem('trailmate_avatar_mode', mode)
    if (mode === '3d') localStorage.setItem('trailmate_three_model', model.id)
  } catch {}
}

function fallbackTo2d() {
  selectMode('2d')
  modeNotice.value = '3D 渲染暂不可用，已切回 2D'
  noticeTimer = window.setTimeout(() => { modeNotice.value = '' }, 4500)
}

const filteredPresets = computed(() => {
  if (drawerFilter.value === 'all') return AVATAR_PRESETS
  return AVATAR_PRESETS.filter((p) => p.category === drawerFilter.value)
})

const PERSONALITY_ORDER: Array<{ id: PersonalityId; short: string }> = [
  { id: 'lively_cute', short: '元气灵动' },
  { id: 'gentle_healing', short: '温柔治愈' },
  { id: 'witty_roast', short: '搞笑损友' },
  { id: 'calm_veteran', short: '沉稳博学' },
  { id: 'buddy', short: '直爽搭档' },
  { id: 'moss_scifi', short: 'MOSS 科幻' },
]

const VOICE_ORDER: Array<{ id: VoicePresetId; short: string }> = [
  { id: 'xiaoyi', short: '元气晓伊(女)' },
  { id: 'xiaoxiao', short: '温柔晓晓(女)' },
  { id: 'xiaoni', short: '陕味晓妮(女)' },
  { id: 'yunxi', short: '阳光云希(男)' },
  { id: 'yunjian', short: '沉稳云健(男)' },
  { id: 'moss', short: 'MOSS 科幻' },
]

const localVoiceId = ref<VoicePresetId>(props.voicePreset || 'xiaoyi')
const localPersonalityId = ref<PersonalityId>(props.personalityPreset || 'lively_cute')
const localAutoMoss = ref<boolean>(props.autoMossHazard)

watch(
  () => props.avatarModelId,
  (aid) => {
    if (aid && VALID_IDS.includes(aid as AvatarModelId)) {
      activeAvatarId.value = aid as AvatarModelId
    }
  },
)
watch(
  () => props.personalityPreset,
  (p) => {
    if (p) localPersonalityId.value = p
  },
)
watch(
  () => props.voicePreset,
  (v) => {
    if (v) localVoiceId.value = v
  },
)
watch(
  () => props.autoMossHazard,
  (v) => {
    localAutoMoss.value = v
  },
)
const quietMotion = computed(() => props.emotion === 'warn' || props.highCognitiveLoad ||
  props.personaStance === 'focused_buddy' || props.mossTakeoverActive)
watch([() => props.pendingGesture?.seq, quietMotion], ([seq, quiet], [previous]) => {
  const stage = avatarStageRef.value
  const kind = props.pendingGesture?.kind
  if (!stage) return
  if (props.pendingGesture?.automatic && !quiet &&
      (!props.allowAttention || !silentMoves.value || props.parkingPose === 'rest')) return
  if ('playMao' in stage && (quiet || kind === 'cancel' || isMaoRequest(kind))) {
    if (quiet || kind === 'cancel') stage.playMao()
    else if (seq !== previous && isMaoRequest(kind)) stage.playMao(kind)
    return
  }
  if ('respond' in stage) {
    if (quiet) stage.respond('cancel')
    else if (seq !== previous && kind) stage.respond(kind)
  } else if (kind && kind !== 'cancel' && seq !== previous && !quiet) {
    stage.playGesture(kind === 'wave' || kind === 'greeting' ? 'greeting' : 'special')
  }
}, { flush: 'post' })

const avatarStageRef = ref<InstanceType<typeof Live2dAvatarCanvas | typeof ThreeAvatarCanvas> | null>(null)
const customInput = ref('')
const showTextBar = ref(false)
const subtitleCollapsed = ref(false)

watch(
  () => [props.subtitle, props.userTranscript],
  () => {
    subtitleCollapsed.value = false
  },
)

const {
  asrMode,
  asrState,
  retryAsr,
  conversationMode,
  partial,
  nod,
  handsFreeActive,
  manualRecording,
  isUserSpeaking,
  isTranscribing,
  isEnrollingVoiceprint,
  micVolume,
  micState,
  micStatusNote,
  audioInputs,
  selectedMicDeviceId,
  refreshAudioDevices,
  selectMicDevice,
  toggleHandsFree,
  toggleManualRecording,
  enrollDriverVoiceprint,
} = useHandsFreeVad({
  onSpeechOnset: () => emit('speechOnset'),
  onBargeIn: () => emit('interrupt'),
  onHold: held => emit('holdSpeech', held),
  onSoftDuck: (ducked) => emit('softDuck', ducked),
  isAiSpeaking: () => Boolean(props.aiSpeakingOrTail || props.status === 'speaking'),
  isAiThinking: () => props.status === 'thinking',
  isVoiceprintLockActive: () => Boolean(props.voiceprint?.enrolled && props.voiceprint?.enabled),
  isWakewordEnabled: () => Boolean(props.wakeword?.enabled),
  isWakewordStandby: () => Boolean(props.wakeword?.enabled && !props.wakeword?.is_awake),
  getAssistantName: () => props.assistantName || '小豆',
})
watch([isUserSpeaking, manualRecording, isTranscribing], flags => {
  emit('speechActive', flags.some(Boolean))
})
onBeforeUnmount(() => emit('speechActive', false))
watch([conversationMode, handsFreeActive, manualRecording], ([mode, handsFree, manual]) => {
  emit('quietListener', mode === 'quiet' && (handsFree || manual))
})
onBeforeUnmount(() => emit('quietListener', false))

async function toggleVoiceprintLock() {
  if (!props.voiceprint?.enrolled) return
  try {
    await fetch('/api/audio/voiceprint/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !props.voiceprint.enabled }),
    })
  } catch {}
}

async function resetVoiceprint() {
  try {
    await fetch('/api/audio/voiceprint', { method: 'DELETE' })
  } catch {}
}

// 拍摄摄像头设备选择（车机主机直连 UVC / 内置摄像头 → 机位槽位实时热切换并持久化）
interface CameraSlotStatus {
  source: string
  mode: 'uvc' | 'video' | 'mock' | string
  live: boolean
}
interface CameraDeviceItem {
  index: string
  label: string
  available: boolean
  in_use?: boolean
  resolution?: string
}

const CAMERA_SLOT_OPTIONS = [
  { id: 'front', label: '前挡主摄' },
  { id: 'left', label: '左侧窗' },
  { id: 'right', label: '右侧窗' },
]
const CAMERA_SLOT_LABELS: Record<string, string> = {
  front: '前挡主摄',
  left: '左侧窗',
  right: '右侧窗',
}
const cameraSlots = ref<Record<string, CameraSlotStatus>>({})
const cameraDevices = ref<CameraDeviceItem[]>([])
const cameraSlotEditing = ref<string>('front')
const cameraLoading = ref(false)
const cameraSwitching = ref(false)
const cameraNote = ref('')
let cameraNoteTimer = 0
function showCameraNote(msg: string, autoClearMs = 3600) {
  cameraNote.value = msg
  if (cameraNoteTimer) clearTimeout(cameraNoteTimer)
  if (autoClearMs > 0) {
    cameraNoteTimer = window.setTimeout(() => {
      if (cameraNote.value === msg) cameraNote.value = ''
    }, autoClearMs)
  }
}

async function refreshCameraDevices(force = false) {
  if (cameraLoading.value) return
  cameraLoading.value = true
  try {
    const res = await fetch(`/api/camera/devices${force ? '?refresh=true' : ''}`)
    if (res.ok) {
      const data = await res.json()
      cameraSlots.value = data.slots || {}
      cameraDevices.value = data.devices || []
    }
  } catch {
    /* 静默降级：保持上次列表 */
  } finally {
    cameraLoading.value = false
  }
}

function currentCameraSource(slot: string): string {
  return cameraSlots.value[slot]?.source || 'mock'
}

function cameraSourceLabel(slot: string): string {
  const src = currentCameraSource(slot)
  if (src === 'mock') return '仿真画面'
  const dev = cameraDevices.value.find((d) => d.index === src)
  return dev ? `${dev.label}${dev.resolution ? ` · ${dev.resolution}` : ''}` : `摄像头 #${src}`
}

async function selectCameraSource(slot: string, source: string) {
  if (cameraSwitching.value) return
  cameraSwitching.value = true
  try {
    const res = await fetch('/api/camera/select', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot, source }),
    })
    const data = await res.json()
    if (data?.ok) {
      cameraSlots.value = data.slots || cameraSlots.value
      cameraDevices.value = data.devices || cameraDevices.value
      const label = source === 'mock' ? '仿真画面' : cameraDevices.value.find((d) => d.index === source)?.label || `摄像头 #${source}`
      showCameraNote(`${CAMERA_SLOT_LABELS[slot] || slot} 已切换为 ${label}`)
    } else if (data?.error === 'device_already_assigned') {
      showCameraNote('该摄像头已分配给其他机位，请先在该机位释放')
    } else if (data?.error === 'invalid_source') {
      showCameraNote('该摄像头当前不可用，请点刷新重新检测')
    } else {
      showCameraNote('切换失败，请确认摄像头已插稳')
    }
  } catch {
    showCameraNote('网络异常，切换未生效')
  } finally {
    cameraSwitching.value = false
  }
}

watch([activePopover, studioTab], ([pop, tab]) => {
  if (pop === 'studio' && tab === 'audio') {
    void refreshCameraDevices()
  }
})

onUnmounted(() => {
  clearTimeout(noticeTimer)
  if (cameraNoteTimer) clearTimeout(cameraNoteTimer)
})

const customWakeInput = ref(
  (props.wakeword?.custom_keywords && props.wakeword.custom_keywords.join('，')) || '小爱同学，小豆同学',
)
const wakeSaveNote = ref('')
let wakeNoteTimer = 0

watch(
  () => props.wakeword?.custom_keywords,
  (kws) => {
    if (Array.isArray(kws) && document.activeElement?.id !== 'custom-wake-input') {
      customWakeInput.value = kws.join('，')
    }
  },
)

function showWakeNote(msg: string) {
  wakeSaveNote.value = msg
  if (wakeNoteTimer) clearTimeout(wakeNoteTimer)
  wakeNoteTimer = window.setTimeout(() => {
    wakeSaveNote.value = ''
  }, 3200)
}

async function updateWakewordConfig(patch: Record<string, any>) {
  try {
    const res = await fetch('/api/audio/wakeword', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    })
    const data = await res.json()
    if (data?.wakeword?.invalid_keywords?.length > 0) {
      showWakeNote(`未收录词条已跳过: ${data.wakeword.invalid_keywords.join(', ')}`)
    } else if (patch.custom_keywords !== undefined) {
      showWakeNote('离线唤醒词图已热更新生效')
    }
    if (patch.enabled === true && !handsFreeActive.value) {
      await toggleHandsFree()
    }
  } catch {}
}

async function toggleWakewordModeQuick() {
  const nextEnabled = !Boolean(props.wakeword?.enabled)
  await updateWakewordConfig({ enabled: nextEnabled })
}

async function saveCustomWakewords() {
  await updateWakewordConfig({ custom_keywords: customWakeInput.value })
}

const lexiconSrcInput = ref('')
const lexiconDstInput = ref('')
const lexiconCustomEntries = ref<Record<string, string>>({})
const lexiconTotalCount = ref(75)
const lexiconNote = ref('')
let lexiconNoteTimer = 0

function showLexiconNote(msg: string) {
  lexiconNote.value = msg
  if (lexiconNoteTimer) clearTimeout(lexiconNoteTimer)
  lexiconNoteTimer = window.setTimeout(() => {
    lexiconNote.value = ''
  }, 3000)
}

async function fetchTtsLexicon() {
  try {
    const res = await fetch('/api/tts/lexicon')
    if (!res.ok) return
    const data = await res.json()
    if (data?.ok) {
      lexiconCustomEntries.value = data.custom_entries || {}
      lexiconTotalCount.value = data.total_active_count || 75
    }
  } catch {}
}

async function saveLexiconEntry(preview = true) {
  const src = lexiconSrcInput.value.trim()
  const dst = lexiconDstInput.value.trim()
  if (!src || !dst) {
    showLexiconNote('请填写原词与对应的同音读法')
    return
  }
  try {
    const res = await fetch('/api/tts/lexicon', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        entries: { [src]: dst },
        preview,
        preview_text: `词库已生效：${src}。`,
      }),
    })
    const data = await res.json()
    if (data?.ok) {
      lexiconCustomEntries.value = data.custom_entries || {}
      lexiconTotalCount.value = data.total_active_count || lexiconTotalCount.value
      lexiconSrcInput.value = ''
      lexiconDstInput.value = ''
      showLexiconNote(`已保存「${src} ➔ ${dst}」，仅改读音不改字幕`)
    }
  } catch {}
}

async function removeLexiconEntry(word: string) {
  try {
    const res = await fetch(`/api/tts/lexicon?word=${encodeURIComponent(word)}`, { method: 'DELETE' })
    const data = await res.json()
    if (data?.ok) {
      lexiconCustomEntries.value = data.custom_entries || {}
      lexiconTotalCount.value = data.total_active_count || lexiconTotalCount.value
    }
  } catch {}
}

watch(
  () => activePopover.value,
  (val) => {
    if (val === 'studio') {
      void fetchTtsLexicon()
    }
  },
)

const currentPreset = computed<AvatarPreset>(
  () => AVATAR_PRESETS.find((p) => p.id === activeAvatarId.value) || AVATAR_PRESETS[0],
)

const isMossVisualOrVoice = computed(
  () => activeAvatarId.value === 'moss_core' || localVoiceId.value === 'moss' || props.mossTakeoverActive,
)

const effectiveStatus = computed<'idle' | 'listening' | 'thinking' | 'speaking'>(() => {
  if (isUserSpeaking.value || manualRecording.value) return 'listening'
  if (isTranscribing.value) return 'thinking'
  return props.status
})

const auraColor = computed(() => {
  if (isMossVisualOrVoice.value) return '#ef4444'
  if (props.emotion === 'warn') return '#f87171'
  if (props.emotion === 'excited') return '#fbbf24'
  if (props.emotion === 'care') return '#38bdf8'
  if (effectiveStatus.value === 'listening' || handsFreeActive.value) return '#34d399'
  return '#2dd4bf'
})

const reactiveEnergy = computed(() => {
  if (effectiveStatus.value === 'speaking') return props.mouthOpen
  if (effectiveStatus.value === 'listening' || handsFreeActive.value) return micVolume.value
  return 0.06
})

const currentVoiceMeta = computed(
  () => VOICE_ORDER.find((v) => v.id === localVoiceId.value) || VOICE_ORDER[0],
)

const currentPersonalityMeta = computed(
  () => PERSONALITY_ORDER.find((p) => p.id === localPersonalityId.value) || PERSONALITY_ORDER[0],
)

const micBadge = computed(() => {
  const state = micState.value
  if (state === 'off') return { tone: 'idle', text: '未开启' }
  if (state !== 'live') {
    const faults = { muted: '音频输入暂停', lost: '设备已断开', error: '启动失败，请检查权限和设备' }
    return { tone: 'warning', text: faults[state] }
  }
  if (isEnrollingVoiceprint.value) return { tone: 'recording', text: '声纹录制中' }
  if (manualRecording.value) return { tone: 'recording', text: '录音中' }
  if (isUserSpeaking.value) return { tone: 'recording', text: '正在收音' }
  return { tone: 'live', text: handsFreeActive.value ? '免提监听中' : '已开启' }
})

const deviceLabel = computed(() => `麦克风${micBadge.value.text}`)

const statusLabel = computed(() => {
  if (manualRecording.value) return '收音中…'
  if (micStatusNote.value) return micStatusNote.value
  if (isUserSpeaking.value) {
    if (props.wakeword?.enabled && !props.wakeword?.is_awake) {
      return '听唤醒词…'
    }
    return '正在倾听…'
  }
  if (handsFreeActive.value && props.status === 'idle') {
    if (props.wakeword?.enabled) {
      if (props.wakeword.is_awake) {
        return `已唤醒 ${Math.max(1, Math.ceil(props.wakeword.awake_remaining_sec))}s`
      }
      return `喊「${props.wakeword.primary_keyword || (props.assistantName ? `${props.assistantName}${props.assistantName}` : '小豆小豆')}」`
    }
    return conversationMode.value === 'solo' ? '开口即聊' : '先喊「' + (props.assistantName || '小豆') + '」'
  }
  switch (props.status) {
    case 'listening':
      return '正在倾听…'
    case 'thinking':
      return isMossVisualOrVoice.value ? 'MOSS 推演中…' : '思考中…'
    case 'speaking':
      return '播报中·轻触打断'
    default:
      return currentPersonalityMeta.value.short
  }
})

async function setBackendVoice(
  preset: VoicePresetId,
  preview = true,
  extra?: { avatar_id?: string; personality?: PersonalityId },
) {
  localVoiceId.value = preset
  try {
    await fetch('/api/tts/voice', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset, preview, ...extra }),
    })
  } catch {}
}

interface ExpressionChoice {
  id: string
  label: string
  avatar: string
  voice: string
  personality: string
  style: string
}
const expressions = ref<ExpressionChoice[]>([])
const expressionNote = ref('')
const changingExpression = ref(false)
const pinMao = ref(false)
const silentMoves = ref(true)
try { silentMoves.value = localStorage.getItem('trailmate_mao_silent') !== 'off' } catch {}
watch(silentMoves, enabled => {
  try { localStorage.setItem('trailmate_mao_silent', enabled ? 'on' : 'off') } catch {}
})
const starActions: MaoAction[] = ['cover', 'look_left', 'look_right']
function previewMao(action: MaoAction) {
  const stage = avatarStageRef.value
  if (!stage || !('playMao' in stage) || quietMotion.value) return
  closeExpressions()
  stage.playMao(action)
}
const currentExpression = computed(() => expressions.value.find(item => item.id === props.expressionId))
const faces: Record<string, string> = {
  joy: 'M6 10q2-4 4 0m4 0q2-4 4 0M7 13q5 10 10 0Z',
  gentle: 'M6 9q2 3 4 0m4 0q2 3 4 0M9 15q3 2 6 0',
  playful: 'M6 8l4 2-4 1m10-3v3M8 14q5 5 9-1m-5 3q4 6 5-2',
  serious: 'M6 8l4 1m4 0 4-1M8 11v1m8-1v1M9 16h6',
  sweet: 'M7 9v2m10-2v2M8 14q2 4 4 1 2 3 4-1',
  cool: 'M4 9h16M5 9l1 4h4l1-4m2 0 1 4h4l1-4M10 17l4-1',
  shy: 'M6 10l3 1m6 0 3-1M6 14l1-1m1 1 1-1m6 1 1-1m1 1 1-1M11 16h2',
  buddy: 'M6 8h3m6 0h3M8 10v1m8-1v1M6 14h12q-6 9-12 0Z',
  sad: 'M6 10l3-2m6 0 3 2M8 12v1m8-1v1M9 17q3-3 6 0',
}
let pickerTimer: ReturnType<typeof setTimeout> | undefined
function openExpressions(voice = false) {
  clearTimeout(pickerTimer)
  studioTab.value = 'expression'
  activePopover.value = 'studio'
  if (voice) pickerTimer = setTimeout(closeExpressions, 20000)
}
function closeExpressions() {
  clearTimeout(pickerTimer)
  if (studioTab.value === 'expression') activePopover.value = 'none'
}
watch(() => props.expressionPicker, request => {
  if (!request) closeExpressions()
  else if (!props.highCognitiveLoad) openExpressions(true)
})
watch(() => props.expressionId, closeExpressions)
watch(() => props.highCognitiveLoad, high => { if (high) closeExpressions() })
onBeforeUnmount(() => clearTimeout(pickerTimer))

async function loadExpressions() {
  expressionNote.value = ''
  try {
    const response = await fetch('/api/tts/expressions', { signal: AbortSignal.timeout(5000) })
    const data = await response.json()
    if (!response.ok || !Array.isArray(data)) throw Error()
    expressions.value = data
  } catch {
    expressionNote.value = '状态列表暂不可用'
  }
}

watch([activePopover, studioTab], ([pop, tab]) => {
  if (pop !== 'studio' || tab !== 'expression') clearTimeout(pickerTimer)
  else {
    pinMao.value = !showThree.value && (props.maoExpression || (props.expressionId === 'auto' && activeAvatarId.value === 'mao_pro'))
    if (!expressions.value.length) void loadExpressions()
  }
})

async function selectExpression(id: string) {
  if (changingExpression.value) return
  changingExpression.value = true
  expressionNote.value = ''
  try {
    const pinned = pinMao.value && id !== 'auto'
    const replay = pinned && props.expressionId === id && activeAvatarId.value === 'mao_pro'
    const res = await fetch('/api/tts/expressions/' + id + '?mao=' + pinned, { method: 'POST', signal: AbortSignal.timeout(6000) })
    if (!res.ok || !(await res.json()).ok) throw Error()
    if (pinned && showThree.value) selectMode('2d')
    if (replay) previewMao(maoStates[id])
    activePopover.value = 'none'
  } catch {
    expressionNote.value = '暂未确认切换，请重试'
  } finally {
    changingExpression.value = false
  }
}

async function selectAvatarModel(preset: AvatarPreset) {
  activeAvatarId.value = preset.id
  selectMode('2d')
  try {
    localStorage.setItem('trailmate_live2d', preset.id)
  } catch {}

  const nextP: PersonalityId =
    preset.id === 'moss_core'
      ? 'moss_scifi'
      : preset.category === 'male'
        ? 'calm_veteran'
        : 'lively_cute'
  localPersonalityId.value = nextP

  await setBackendVoice(preset.recommendedVoice, true, {
    avatar_id: preset.id,
    personality: nextP,
  })
}

async function selectPersonality(pid: PersonalityId) {
  localPersonalityId.value = pid
  const exitMoss = pid !== 'moss_scifi' && activeAvatarId.value === 'moss_core'
  const nextVoice = pid === 'moss_scifi' ? 'moss' : pid === 'buddy' ? 'yunxi'
    : localVoiceId.value === 'moss' ? 'xiaoyi' : localVoiceId.value
  const avatar_id = exitMoss ? (pid === 'buddy' ? 'mark' : 'hiyori') : undefined
  if (avatar_id) activeAvatarId.value = avatar_id
  await setBackendVoice(nextVoice, false, { personality: pid, avatar_id })
}

async function toggleAutoMossHazard() {
  const nextVal = !localAutoMoss.value
  localAutoMoss.value = nextVal
  try {
    await fetch('/api/tts/voice', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_moss_hazard: nextVal, preview: nextVal }),
    })
  } catch {}
}

function handleStageTap(position = .5) {
  if (activePopover.value !== 'none') {
    activePopover.value = 'none'
    return
  }
  if (props.status === 'speaking') {
    emit('interrupt')
  } else if (quietMotion.value || props.parkingPose === 'rest') {
    return
  } else if (!showThree.value && activeAvatarId.value === 'mao_pro') {
    if (position < .22 || position > .78) previewMao(position < .22 ? 'look_left' : 'look_right')
    else if (maoStates[props.expressionId]) previewMao(maoStates[props.expressionId])
    else avatarStageRef.value?.playGesture(Math.random() < .5 ? 'greeting' : 'special')
  } else {
    avatarStageRef.value?.playGesture(Math.random() < 0.5 ? 'greeting' : 'special')
  }
}

function submitText(withPhoto = false) {
  const t = customInput.value.trim()
  if (!t) return
  emit('speechOnset')
  emit('send', t, withPhoto)
  customInput.value = ''
  activePopover.value = 'none'
}

function runQuickPrompt(text: string, withPhoto = false, slots?: string[]) {
  activePopover.value = 'none'
  if (withPhoto) avatarStageRef.value?.playGesture('special')
  emit('speechOnset')
  emit('send', text, withPhoto, slots)
}
</script>

<template>
  <section class="avatar-pane" :class="{ 'moss-theme': isMossVisualOrVoice, 'drawer-open': activePopover === 'studio' }">
    <button class="portrait-expression" v-if="!highCognitiveLoad && activePopover === 'none'"
      aria-label="表情状态选择" @click.stop="openExpressions()">
      {{ expressionLabel || '表情' }} ﹀
    </button>
    <header class="avatar-header">
      <div class="persona-info">
        <span
          class="pulse-dot"
          :class="{ live: handsFreeActive || effectiveStatus === 'speaking' }"
          :style="{ background: auraColor, boxShadow: `0 0 10px ${auraColor}` }"
        ></span>
        <button class="persona-name" aria-label="表情状态选择" title="表情状态选择"
          :aria-expanded="activePopover === 'studio' && studioTab === 'expression'"
          @click.stop="activePopover === 'studio' && studioTab === 'expression' ? closeExpressions() : openExpressions()">
          {{ showThree ? (assistantName || '小豆') + ' · 3D' : currentPreset.name.split(' ')[0] }}
          <b>{{ expressionLabel || '表情' }} ﹀</b>
        </button>
        <span class="status-pill">{{ stripEmoji(statusLabel) }}</span>
      </div>

      <CameraIndicators
        :status="cameraStatus"
        :slots="availableSlots"
        :blocked="activePopover !== 'none'"
        @activate="activePopover = 'none'"
      />
      <button class="hud-action device-status" :title="deviceLabel" :aria-label="deviceLabel"
        :aria-expanded="activePopover === 'devices'"
        @click.stop="activePopover = activePopover === 'devices' ? 'none' : 'devices'"
        @keydown.esc="activePopover = 'none'">
        <span :class="micBadge.tone"><HudIcon name="mic" :size="19" /></span>
      </button>
      <div v-if="activePopover === 'devices'" class="device-info" @click="activePopover = 'none'">
        <div><b>麦克风</b>{{ micBadge.text }}</div>
      </div>
      <button
        class="hud-action studio-trigger"
        :aria-expanded="activePopover === 'studio'"
        aria-label="角色·声音"
        title="角色·声音"
        :class="{ active: activePopover === 'studio', moss: isMossVisualOrVoice }"
        @click.stop="activePopover = activePopover === 'studio' ? 'none' : 'studio'"
      >
        <HudIcon :name="activePopover === 'studio' ? 'close' : 'sliders'" :size="20" />
      </button>
    </header>

    <!-- 纯净大视野角色舞台（无悬浮杂物遮挡角色头部） -->
    <div class="character-stage">
      <AgentNotice v-if="taskTripId && personaStance !== 'focused_buddy'" :trip-id="taskTripId" :connected="!!taskConnected" />
      <!-- 规整三标签「副驾形象 / 声线与性格 / 收音与唤醒」设置面板 -->
      <div v-if="activePopover === 'studio'" class="studio-drawer" @click.stop>
        <nav class="studio-tabs">
          <button
            type="button"
            class="st-tab"
            :class="{ active: studioTab === 'avatar' }"
            @click="studioTab = 'avatar'"
          >
            <HudIcon name="user" :size="14" />
            <span>副驾形象</span>
          </button>
          <button
            type="button"
            class="st-tab"
            :class="{ active: studioTab === 'expression' }"
            @click="studioTab = 'expression'"
          >表情状态</button>
          <button
            type="button"
            class="st-tab"
            :class="{ active: studioTab === 'voice' }"
            @click="studioTab = 'voice'"
          >
            <HudIcon name="volume" :size="14" />
            <span>声线与性格</span>
          </button>
          <button
            type="button"
            class="st-tab"
            :class="{ active: studioTab === 'audio' }"
            @click="studioTab = 'audio'"
          >
            <HudIcon name="mic" :size="14" />
            <span>设备与唤醒</span>
          </button>
        </nav>

        <!-- 分页 1: 副驾形象选择 -->
        <div v-if="studioTab === 'avatar'" class="studio-body">
          <div class="avatar-modes" role="group" aria-label="数字人显示模式">
            <button type="button" :aria-pressed="avatarMode === '2d'" @click="selectMode('2d')">
              2D · {{ currentPreset.name.split(' ')[0] }}
            </button>
            <button type="button" :aria-pressed="avatarMode === '3d'" @click="selectMode('3d')">
              3D · {{ selectedThree.name }}
            </button>
          </div>
          <span class="sec-label">3D 形象库（{{ threeModels.length }} 款）</span>
          <div class="three-grid">
            <button v-for="model in threeModels" :key="model.id" type="button"
              class="model-card" :aria-pressed="showThree && selectedThree.id === model.id"
              :class="{ selected: showThree && selectedThree.id === model.id }"
              @click="selectMode('3d', model)">
              <img :src="`/models/vrm/${model.id}.png`" alt="" />
              {{ model.name }}
            </button>
          </div>
          <div class="sec-head">
            <span class="sec-label">2D 形象库（{{ AVATAR_PRESETS.length }} 款）</span>
            <div class="filter-tabs">
              <button class="ftab" :class="{ active: drawerFilter === 'all' }" @click="drawerFilter = 'all'">全部</button>
              <button class="ftab" :class="{ active: drawerFilter === 'female' }" @click="drawerFilter = 'female'">女生</button>
              <button class="ftab" :class="{ active: drawerFilter === 'male' }" @click="drawerFilter = 'male'">男生</button>
              <button class="ftab" :class="{ active: drawerFilter === 'special' }" @click="drawerFilter = 'special'">科幻·萌宠</button>
            </div>
          </div>

          <div class="model-grid">
            <button
              v-for="item in filteredPresets"
              :key="item.id"
              class="model-card"
              :class="{
                selected: avatarMode === '2d' && item.id === activeAvatarId,
                'moss-card': item.id === 'moss_core',
              }"
              @click="selectAvatarModel(item)"
            >
              <div class="card-thumb">
                <img
                  :src="`/models/previews/${item.id}.webp`"
                  :alt="item.name"
                  loading="lazy"
                  decoding="async"
                  draggable="false"
                />
                <span class="card-tag">{{ item.badge }}</span>
              </div>
              <div class="card-info">
                <div class="card-top">
                  <HudIcon :name="item.id === 'moss_core' ? 'eye' : 'user'" :size="13" />
                  <span class="card-title">{{ item.name }}</span>
                </div>
                <div class="card-desc">{{ item.desc }}</div>
              </div>
            </button>
          </div>
        </div>

        <div v-else-if="studioTab === 'expression'" class="studio-body">
          <div class="vp-box">
            <div class="sec-head">
              <span class="sec-label">表情状态选择</span>
              <button class="opt-pill" :disabled="changingExpression || expressionId === 'auto'"
                @click="selectExpression('auto')">恢复自动表情</button>
            </div>
            <div class="expression-summary" role="status">
              <strong>{{ expressionLabel || '自动' }} · {{ currentPersonalityMeta.short }}</strong>
              <span>{{ currentExpression?.style || '随对话自然变化' }}</span>
            </div>
            <div class="star-controls">
              <button class="opt-pill" :class="{active:pinMao}" :aria-pressed="pinMao"
                :disabled="changingExpression" @click="pinMao = !pinMao">固定星瞳 {{ pinMao ? '✓' : '' }}</button>
              <button v-if="pinMao || (!showThree && activeAvatarId === 'mao_pro')" class="opt-pill"
                :class="{ active: silentMoves }" :aria-pressed="silentMoves" @click="silentMoves = !silentMoves">
                自主小动作 {{ silentMoves ? '开' : '关' }}
              </button>
              <template v-if="!showThree && activeAvatarId === 'mao_pro'">
                <button v-for="action in starActions" :key="action" class="opt-pill" :disabled="quietMotion"
                  @click="previewMao(action)">{{ maoLabels[action] }}</button>
              </template>
            </div>
            <div class="expression-grid">
              <button v-for="item in expressions" :key="item.id" class="expression-choice"
                :title="item.style"
                :class="{ active: expressionId === item.id }" :aria-pressed="expressionId === item.id"
                :disabled="changingExpression" @click="selectExpression(item.id)">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="10.5" /><path :d="faces[item.id]" />
                </svg>
                <strong>{{ item.label }}</strong>
                <span>{{ item.personality }}</span>
                <small v-if="pinMao">{{ maoLabels[maoStates[item.id]] }}</small>
                <small v-else>{{ item.avatar }} · {{ VOICE_ORDER.find(v => v.id === item.voice)?.short.slice(2,4) }}</small>
              </button>
            </div>
            <span v-if="expressionNote" class="vp-desc" role="status">{{ expressionNote }}
              <button v-if="!expressions.length" class="ftab" @click="loadExpressions">重试</button>
            </span>
            <span v-if="pinMao" class="vp-desc">选好表情，轻点星瞳重播动作，点舞台两侧看窗外。也可以说“星瞳，捂脸”。</span>
            <span v-else class="vp-desc">说“表情状态，豪爽”即可联动形象、声线与性格。恢复自动可还原原来的搭配。</span>
          </div>
        </div>

        <!-- 分页 2: 声线与性格 -->
        <div v-else-if="studioTab === 'voice'" class="studio-body">
          <div class="vp-box">
            <div class="sec-label">播报语音声线</div>
            <div class="two-col-pills">
              <button
                v-for="v in VOICE_ORDER"
                :key="v.id"
                class="opt-pill"
                :class="{ active: localVoiceId === v.id, moss: v.id === 'moss' && localVoiceId === 'moss' }"
                @click="setBackendVoice(v.id, true)"
              >
                {{ v.short }}
              </button>
            </div>
          </div>

          <div class="vp-box">
            <div class="sec-label">对话性格</div>
            <span class="vp-desc">单独选性格会退出表情联动。想一起换形象和声线，请选「表情状态」。</span>
            <div class="two-col-pills">
              <button
                v-for="p in PERSONALITY_ORDER"
                :key="p.id"
                class="opt-pill"
                :class="{ active: localPersonalityId === p.id }"
                @click="selectPersonality(p.id)"
              >
                {{ p.short }}
              </button>
            </div>
          </div>

          <div class="vp-box row-between">
            <div class="vp-status">
              <span class="vp-badge">高危险段自动切换 MOSS 领航</span>
              <span class="vp-desc">进入暗冰垭口或高负荷弯道时自动切为冷静科幻提示音</span>
            </div>
            <button
              type="button"
              class="mini-switch"
              :class="{ on: localAutoMoss }"
              @click="toggleAutoMossHazard"
            >
              <span class="mini-switch-knob"></span>
            </button>
          </div>
        </div>

        <!-- 分页 3: 麦克风、声纹锁与离线唤醒词 -->
        <div v-else class="studio-body">
          <div class="vp-box">
            <label class="sec-label" for="asr-mode">语音识别位置</label>
            <select id="asr-mode" v-model="asrMode" class="mic-select">
              <option value="host">主机端 · SenseVoice</option>
              <option value="browser">浏览器端 · SenseVoice</option>
            </select>
            <span v-if="asrMode === 'host'" class="vp-desc">录音发送到主机识别，适合局域网和低功耗平板。</span>
            <template v-else>
              <span class="vp-desc">
                {{ asrState === 'ready' ? '浏览器模型已就绪。' : asrState === 'failed' ?
                  '浏览器模型不可用，已回退主机。' : '正在加载约 239 MB 本地模型，暂由主机识别。' }}
                {{ voiceprint?.enabled || wakeword?.enabled ? '声纹或唤醒已开启，仍发送录音核验。' :
                  '识别成功时只发文字和情绪，无法保存本句原声。' }}
                超时、识别为空或超过 30 秒时回退主机并发送录音。
              </span>
              <button v-if="asrState === 'failed'" class="opt-pill" @click="retryAsr">重新加载模型</button>
            </template>
          </div>
          <div class="vp-box">
            <label class="sec-label" for="conversation-mode">免提对话对象</label>
            <select id="conversation-mode" v-model="conversationMode" class="mic-select">
              <option value="solo">独驾 · 开口即聊</option>
              <option value="group">多人 · 点名或回答提问</option>
              <option value="quiet">安静驾驶 · 每次点名</option>
            </select>
            <span class="vp-desc">
              {{ conversationMode === 'solo' ? '开启唤醒词后需先唤醒。' :
                '先喊“' + (assistantName || '小豆') + '”再说指令，也可点说。' }}
              {{ conversationMode === 'group' ? '提问后 12 秒内可直接简答。' : '' }}
              {{ conversationMode === 'quiet' ? '免提期间暂停主动闲聊，保留紧急提醒与停车闹钟。' : '' }}
            </span>
            <span v-if="voiceTiming.played && voiceTiming.accepted && voiceTiming.id" class="vp-desc">
              最近一次停顿 {{ Math.round(voiceTiming.sent - voiceTiming.end) }} ms ·
              识别与传输 {{ Math.round(voiceTiming.accepted - voiceTiming.sent) }} ms ·
              回复到起播 {{ Math.round(voiceTiming.played - voiceTiming.accepted) }} ms ·
              合计 {{ Math.round(voiceTiming.played - voiceTiming.end) }} ms
            </span>
            <span v-if="voiceTiming.bargeMs >= 0" class="vp-desc">
              人声满 250 ms 到本地暂停约 {{ voiceTiming.bargeMs.toFixed(1) }} ms（按帧估算）
            </span>
          </div>
          <div class="vp-box">
            <div class="sec-head">
              <span class="sec-label">收音麦克风设备</span>
              <button class="ftab" @click="refreshAudioDevices">
                <HudIcon name="refresh" :size="11" />
                <span>刷新</span>
              </button>
            </div>
            <select
              class="mic-select"
              :value="selectedMicDeviceId"
              @change="selectMicDevice(($event.target as HTMLSelectElement).value)"
            >
              <option value="">自动默认（本机麦 / 系统默认外接麦）</option>
              <option v-for="m in audioInputs" :key="m.deviceId" :value="m.deviceId">
                {{ m.isWirelessOrExternal ? '[外接] ' : '[本机] ' }}{{ m.label }}
              </option>
            </select>
          </div>

          <div class="vp-box">
            <div class="sec-head">
              <span class="sec-label">拍摄摄像头设备</span>
              <button class="ftab" :disabled="cameraLoading" @click="refreshCameraDevices(true)">
                <HudIcon name="refresh" :size="11" />
                <span>{{ cameraLoading ? '检测中…' : '刷新' }}</span>
              </button>
            </div>
            <div class="camera-slot-pills">
              <button
                v-for="s in CAMERA_SLOT_OPTIONS"
                :key="s.id"
                type="button"
                class="opt-pill"
                :class="{ active: cameraSlotEditing === s.id }"
                @click="cameraSlotEditing = s.id"
              >
                {{ s.label }}
                <span v-if="cameraSlots[s.id]?.live" class="camera-live-dot"></span>
              </button>
            </div>
            <div class="camera-preview-box">
              <CameraPreview
                :key="cameraSlotEditing + ':' + currentCameraSource(cameraSlotEditing)"
                :camera="cameraSlotEditing"
              />
              <div class="camera-preview-tag" :class="{ live: cameraSlots[cameraSlotEditing]?.live }">
                {{ CAMERA_SLOT_LABELS[cameraSlotEditing] || cameraSlotEditing }} ·
                {{
                  cameraSlots[cameraSlotEditing]?.live
                    ? '实时'
                    : cameraSlots[cameraSlotEditing]?.mode === 'mock'
                      ? '仿真画面'
                      : '等待画面'
                }}
              </div>
            </div>
            <select
              class="mic-select"
              :value="currentCameraSource(cameraSlotEditing)"
              :disabled="cameraSwitching"
              @change="selectCameraSource(cameraSlotEditing, ($event.target as HTMLSelectElement).value)"
            >
              <option value="mock">仿真画面（未接物理摄像头）</option>
              <option
                v-for="d in cameraDevices.filter((x) => x.available)"
                :key="d.index"
                :value="d.index"
              >
                {{ d.label }}{{ d.resolution ? ` · ${d.resolution}` : '' }}
              </option>
              <option
                v-if="
                  currentCameraSource(cameraSlotEditing) !== 'mock' &&
                  !cameraDevices.some((d) => d.index === currentCameraSource(cameraSlotEditing) && d.available)
                "
                :value="currentCameraSource(cameraSlotEditing)"
              >
                当前配置：{{ cameraSourceLabel(cameraSlotEditing) }}
              </option>
            </select>
            <div class="camera-status-row">
              <span
                v-for="s in CAMERA_SLOT_OPTIONS"
                :key="s.id"
                class="vp-badge"
                :class="{ on: cameraSlots[s.id]?.live }"
              >
                {{ s.label }}：
                {{
                  cameraSlots[s.id]?.live
                    ? '实时画面'
                    : cameraSlots[s.id]?.mode === 'mock'
                      ? '仿真'
                      : cameraSlots[s.id]
                        ? '等待画面'
                        : '未加载'
                }}
              </span>
            </div>
            <span class="vp-desc">
              选择车机主机直连的 USB / 内置摄像头（对应前挡、左侧窗、右侧窗机位），切换后立即生效并持久保存
            </span>
            <span v-if="cameraNote" class="vp-badge on">{{ cameraNote }}</span>
          </div>

          <div class="vp-box">
            <div class="vp-status">
              <template v-if="voiceprint?.enrolled">
                <span class="vp-badge" :class="{ on: voiceprint.enabled }">
                  {{
                    voiceprint.enabled
                      ? `同行声纹护盾已开启（${voiceprint.speaker_count || 1} 人 / ${voiceprint.sample_count} 条样本）`
                      : '声纹护盾已暂停（放行所有人声）'
                  }}
                </span>
                <span class="vp-desc">
                  <template v-if="voiceprint.speakers && voiceprint.speakers.length > 0">
                    已授权：{{ voiceprint.speakers.map((s) => `${s.label}(${s.sample_count})`).join(' · ') }}
                  </template>
                  <template v-else>自动过滤车机音乐歌手与导航播报女声</template>
                </span>
              </template>
              <template v-else>
                <span class="vp-badge">主副驾声纹护盾（当前未录入）</span>
                <span class="vp-desc">录入主驾与家人声纹后，可过滤车机放歌与导航播报串音</span>
              </template>
            </div>
            <div class="option-pills">
              <button
                class="opt-pill active"
                :disabled="isEnrollingVoiceprint"
                @click="enrollDriverVoiceprint('driver')"
              >
                {{ isEnrollingVoiceprint ? '采集中 (4s)…' : '录主驾声纹' }}
              </button>
              <button
                class="opt-pill"
                :disabled="isEnrollingVoiceprint"
                @click="enrollDriverVoiceprint('copilot')"
              >
                录副驾声纹
              </button>
              <button v-if="voiceprint?.enrolled" class="opt-pill" @click="toggleVoiceprintLock">
                {{ voiceprint.enabled ? '暂停过滤' : '恢复开启' }}
              </button>
              <button v-if="voiceprint?.enrolled" class="opt-pill" @click="resetVoiceprint">
                清除
              </button>
            </div>
          </div>

          <div class="vp-box">
            <div class="row-between">
              <div class="vp-status">
                <span class="vp-badge" :class="{ on: Boolean(wakeword?.enabled) }">
                  离线唤醒词模式（{{ wakeword?.kws_ready ? 'Zipformer KWS' : '拼音匹配' }}）
                </span>
                <span class="vp-desc">
                  {{
                    wakeword?.enabled
                      ? `当前需喊「${(wakeword?.active_keywords || ['小豆小豆']).slice(0, 2).join(' / ')}」才响应，防聊天误插嘴`
                      : '当前为免唤醒全双工直聊（开口即听）'
                  }}
                </span>
              </div>
              <button
                type="button"
                class="mini-switch"
                :class="{ on: Boolean(wakeword?.enabled) }"
                @click="updateWakewordConfig({ enabled: !Boolean(wakeword?.enabled) })"
              >
                <span class="mini-switch-knob"></span>
              </button>
            </div>

            <div class="row-between sub-line">
              <span class="vp-desc">自动将当前角色名字加入唤醒词</span>
              <button
                type="button"
                class="mini-switch"
                :class="{ on: wakeword?.follow_avatar !== false }"
                @click="updateWakewordConfig({ follow_avatar: !(wakeword?.follow_avatar !== false) })"
              >
                <span class="mini-switch-knob"></span>
              </button>
            </div>

            <div class="wake-input-row">
              <input
                id="custom-wake-input"
                v-model="customWakeInput"
                class="wake-input"
                type="text"
                placeholder="自定义唤醒词（逗号分隔）"
                @keydown.enter="saveCustomWakewords"
              />
              <button class="opt-pill active" @click="saveCustomWakewords">保存</button>
            </div>
            <span v-if="wakeSaveNote" class="vp-badge on">{{ wakeSaveNote }}</span>

            <div class="sec-label">连续对话窗口</div>
            <div class="four-col-pills">
              <button
                v-for="w in [
                  { sec: 0, label: '单句' },
                  { sec: 15, label: '15秒' },
                  { sec: 25, label: '25秒' },
                  { sec: 45, label: '45秒' },
                ]"
                :key="w.sec"
                class="opt-pill"
                :class="{ active: Math.round(wakeword?.awake_window_sec ?? 25) === w.sec }"
                @click="updateWakewordConfig({ awake_window_sec: w.sec })"
              >
                {{ w.label }}
              </button>
            </div>

            <div class="sec-label">唤醒灵敏度</div>
            <div class="three-col-pills">
              <button
                v-for="s in [
                  { id: 'high', label: '灵敏' },
                  { id: 'standard', label: '标准' },
                  { id: 'strict', label: '防误触' },
                ]"
                :key="s.id"
                class="opt-pill"
                :class="{ active: (wakeword?.sensitivity || 'standard') === s.id }"
                @click="updateWakewordConfig({ sensitivity: s.id })"
              >
                {{ s.label }}
              </button>
            </div>
          </div>

          <div class="vp-box">
            <div class="vp-status">
              <span class="vp-badge on">多音字与专有词发音词库（已激活 {{ lexiconTotalCount }} 条）</span>
              <span class="vp-desc">
                内置川藏线➔川葬线 · 550W➔五五零W · G318➔G三一八 · 新都桥➔新督桥（仅纠读音，字幕保持原词）
              </span>
            </div>

            <div class="wake-input-row">
              <input
                v-model="lexiconSrcInput"
                class="wake-input"
                type="text"
                placeholder="易读错原词（如：色季拉）"
              />
              <input
                v-model="lexiconDstInput"
                class="wake-input"
                type="text"
                placeholder="同音注音词（如：瑟季拉）"
                @keydown.enter="saveLexiconEntry(true)"
              />
              <button class="opt-pill active" @click="saveLexiconEntry(true)">添加试读</button>
            </div>
            <span v-if="lexiconNote" class="vp-badge on">{{ lexiconNote }}</span>

            <div v-if="Object.keys(lexiconCustomEntries).length > 0" class="option-pills">
              <button
                v-for="(dstVal, srcKey) in lexiconCustomEntries"
                :key="srcKey"
                class="opt-pill"
                title="点击移除该自定义词条"
                @click="removeLexiconEntry(String(srcKey))"
              >
                {{ srcKey }} ➔ {{ dstVal }} ×
              </button>
            </div>
          </div>

          <button
            type="button"
            class="vocab-jump-btn"
            @click="
              () => {
                activePopover = 'none'
                emit('openVocab')
              }
            "
          >
            <HudIcon name="book" :size="14" />
            <span>语音总识别错？去添加识别热词与纠错词库</span>
            <HudIcon name="chevron-right" :size="14" />
          </button>
        </div>
      </div>

      <!-- 呼吸声波光环 -->
      <div
        v-if="!showThree && activeAvatarId !== 'moss_core'"
        class="aura-halo"
        :style="{
          borderColor: `${auraColor}66`,
          transform: `scale(${1 + reactiveEnergy * 0.14})`,
          boxShadow: `0 0 ${24 + reactiveEnergy * 46}px ${auraColor}30`,
        }"
      ></div>

      <span v-if="modeNotice" role="status" class="mode-notice">{{ modeNotice }}</span>
      <MossCoreStage
        v-if="!showThree && activeAvatarId === 'moss_core'"
        :parking-pose="parkingPose"
        :emotion="emotion"
        :status="effectiveStatus"
        :mouth-open="mouthOpen"
        :mouth-vowels="mouthVowels"
        :mic-volume="micVolume"
        @stage-tap="handleStageTap"
      />
      <component
        v-else
        :is="showThree ? ThreeAvatarCanvas : Live2dAvatarCanvas"
        :key="showThree ? selectedThree.id : 'live2d'"
        v-bind="showThree ? { modelId: selectedThree.id, modelName: selectedThree.name } : {
          allowAttention: silentMoves && allowAttention && activePopover === 'none' && !aiSpeakingOrTail,
          cruising,
          allowImu: silentMoves && activePopover === 'none',
          driveMotion: silentMoves && activePopover === 'none' ? driveMotion : null,
        }"
        :quiet-motion="quietMotion"
        ref="avatarStageRef"
        @unavailable="fallbackTo2d"
        :nod="nod && personaStance !== 'focused_buddy'"
        :avatar-id="activeAvatarId"
        :expression-id="expressionActive || !showThree ? expressionId : undefined"
        :parking-pose="parkingPose"
        :emotion="emotion"
        :status="effectiveStatus"
        :mouth-open="mouthOpen"
        :mouth-vowels="mouthVowels"
        :mic-volume="micVolume"
        @stage-tap="handleStageTap"
      />

      <!-- 大字高对比行车字幕层（轻触可折叠为微标，有新消息自动展开） -->
      <div
        v-if="partial && personaStance !== 'focused_buddy'"
        class="subtitle-box"
      >
        <div class="user-line">正在听 · {{ partial.slice(-42) }}</div>
      </div>
      <div
        v-else-if="subtitle && !subtitleCollapsed"
        class="subtitle-box"
        :class="{ 'moss-border': isMossVisualOrVoice }"
        title="轻触收起当前字幕"
        @click.stop="subtitleCollapsed = true"
      >
        <div v-if="toolActionBadge || recallBadge || mossTakeoverActive" class="badge-row">
          <span v-if="toolActionBadge" class="mini-badge green">{{ stripEmoji(toolActionBadge) }}</span>
          <span v-if="mossTakeoverActive" class="mini-badge red">MOSS 领航接管</span>
          <span v-if="recallBadge" class="mini-badge amber">{{ stripEmoji(recallBadge.label) }}</span>
        </div>
        <div v-if="userTranscript" class="user-line">{{ userTranscript }}</div>
        <div class="assistant-line">{{ subtitle }}</div>
      </div>
      <button
        v-else-if="subtitle && subtitleCollapsed"
        class="subtitle-restore-chip"
        @click.stop="subtitleCollapsed = false"
      >
        <HudIcon name="message" :size="13" />
        <span>字幕</span>
      </button>

      <!-- 按需弹出的快捷测试指令微菜单 -->
      <div v-if="activePopover === 'prompts'" class="prompts-popover" @click.stop>
        <button class="p-item" @click="runQuickPrompt('查一下我现在具体在哪条街、外面实时多少度？附近哪有加油站？')">
          查当前街道、实时气温与附近加油站
        </button>
        <button class="p-item" @click="runQuickPrompt('拍一下左边窗外风景，记一句旅途碎碎念手账！', true, ['left'])">
          拍车窗风景记手账
        </button>
        <button class="p-item" @click="runQuickPrompt('开车有点困了，把人物换成公子达达利亚，性格切换成搞笑损友陪我唠两句！')">
          语音换男搭档 + 搞笑损友性格
        </button>
        <button class="p-item moss" @click="runQuickPrompt('切换成流浪地球MOSS模型和科幻音色，汇报当前海拔与前方路况！')">
          语音变身流浪地球 MOSS
        </button>
        <button class="p-item" @click="runQuickPrompt('帮我跑一遍发车自检，看看还有哪些接口没配好？')">
          语音播报系统自检
        </button>
      </div>
    </div>

    <!-- 按需展开的驻车键盘输入条 -->
    <div v-if="showTextBar" class="keyboard-bar">
      <input
        v-model="customInput"
        class="chat-input"
        type="text"
        placeholder="输入指令或问题，回车发送…"
        @keydown.enter="submitText(false)"
      />
      <button v-if="customInput.trim()" class="send-btn" @click="submitText(false)">
        <HudIcon name="send" :size="14" />
        <span>发送</span>
      </button>
      <button
        class="icon-btn"
        :class="{ active: activePopover === 'prompts' }"
        title="展开常用语音示例指令"
        @click.stop="activePopover = activePopover === 'prompts' ? 'none' : 'prompts'"
      >
        <HudIcon name="sparkles" :size="14" />
        <span>示例</span>
      </button>
    </div>

    <!-- 底部车载大盲操语音坞 -->
    <footer class="dock-bar">
      <button
        class="call-btn"
        :class="{ active: handsFreeActive, speaking: isUserSpeaking }"
        :style="
          handsFreeActive
            ? {
                boxShadow: `0 0 ${8 + Math.round(micVolume * 22)}px rgba(52, 211, 153, ${0.22 + micVolume * 0.65})`,
              }
            : undefined
        "
        title="开启或关闭全双工免提语音监听"
        @click="toggleHandsFree"
      >
        <HudIcon :name="handsFreeActive ? 'radio' : 'mic'" :size="17" />
        <span>
          {{
            handsFreeActive
              ? isTranscribing
                ? '识别中…'
                : isUserSpeaking
                  ? wakeword?.enabled && !wakeword?.is_awake
                    ? '听唤醒…'
                    : '正在听…'
                  : '免提在线'
              : '开启免提'
          }}
        </span>
      </button>

      <button
        v-if="handsFreeActive"
        class="icon-btn wake-btn"
        :class="{
          active: Boolean(wakeword?.enabled),
          awake: Boolean(wakeword?.enabled && wakeword?.is_awake),
        }"
        :title="
          wakeword?.enabled
            ? `唤醒词已开启（喊：${(wakeword?.active_keywords || []).slice(0, 3).join(' / ')}）· 点击切回免唤醒`
            : '点击开启离线唤醒词'
        "
        @click="toggleWakewordModeQuick"
      >
        <HudIcon :name="wakeword?.enabled ? 'bell' : 'radio'" :size="15" />
        <span>
          {{
            wakeword?.enabled
              ? wakeword.is_awake
                ? `已唤醒 ${Math.max(1, Math.ceil(wakeword.awake_remaining_sec))}s`
                : '待唤醒'
              : conversationMode === 'solo' ? '免唤醒' : '需点名'
          }}
        </span>
      </button>

      <button
        class="icon-btn ptt-btn"
        :class="{ active: manualRecording }"
        title="单次点一下说话"
        @click="toggleManualRecording"
      >
        <HudIcon :name="manualRecording ? 'stop' : 'mic'" :size="15" />
        <span>{{ manualRecording ? '结束' : '点说' }}</span>
      </button>

      <button
        class="icon-btn kbd-toggle"
        :class="{ active: showTextBar || activePopover === 'prompts' }"
        title="展开键盘打字与示例指令"
        @click="
          () => {
            showTextBar = !showTextBar
            if (!showTextBar && activePopover === 'prompts') activePopover = 'none'
          }
        "
      >
        <HudIcon name="keyboard" :size="17" />
      </button>
    </footer>
  </section>
</template>

<style scoped>
.avatar-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: radial-gradient(circle at 50% 38%, #122438 0%, #0b111e 48%, #090a0f 82%);
  border-right: 1px solid var(--border-subtle);
  padding: 12px 14px;
  gap: 10px;
  transition: background 0.35s ease;
}

.avatar-pane.moss-theme {
  background: radial-gradient(circle at 50% 38%, #280c11 0%, #12080c 50%, #090a0f 82%);
}

.avatar-header {
  position: relative;
  display: flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.device-status { width: 40px; }
.device-status span { position: relative; display: flex; }
.device-status .idle { color: #94a3b8; }
.device-status .live, .device-status .recording { color: #5eead4; }
.device-status .warning { color: #fbbf24; }

.device-status .warning::after, .device-status .recording::after {
  content: '';
  position: absolute;
  top: -2px;
  right: -3px;
  width: 6px;
  height: 6px;
  background: currentColor;
  border-radius: 50%;
}
.device-status .recording::after { background: #fb7185; }

.device-info {
  position: absolute;
  z-index: 30;
  right: 0;
  top: 100%;
  max-width: 100%;
  padding: 10px 14px;
  background: var(--bg-panel-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  color: #e2e8f0;
  font-size: 14px;
  line-height: 1.8;
}

.device-info b { margin-right: 12px; color: #94a3b8; }

.persona-info {
  flex: 1 1 0;
  min-width: min(24%, 110px);
  display: flex;
  align-items: center;
  gap: 9px;
}

.pulse-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}

.pulse-dot.live {
  animation: livePulse 1.4s infinite ease-in-out;
}

@keyframes livePulse {
  0%,
  100% {
    transform: scale(0.9);
  }
  50% {
    transform: scale(1.25);
  }
}

.portrait-expression { display: none; }
.persona-name b { color: #78e8d3; font-size: 13px; }
.persona-name {
  background: transparent;
  padding: 0;
  border: 0;
  min-height: 38px;
  cursor: pointer;
  flex-shrink: 0;
  max-width: calc(100% - 19px);
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 800;
  font-size: 16px;
  color: #f8fafc;
  white-space: nowrap;
}

.status-pill {
  font-size: 12.5px;
  font-weight: 700;
  color: #cbd5e1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.character-stage:has(.three-avatar.wide) { flex-direction: column; }
.character-stage .three-avatar.wide { position: relative; width: 100%; flex: 1; }
.character-stage:has(.three-avatar.wide) .subtitle-box {
  position: relative;
  inset: auto;
  width: calc(100% - 16px);
  margin-bottom: 8px;
}
.studio-trigger.moss {
  color: #fecaca;
}

.character-stage {
  position: relative;
  flex: 1 1 260px;
  min-height: 240px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 16px;
  overflow: hidden;
}

/* 规整三标签角色与收音设置抽屉 */
.studio-drawer {
  position: absolute;
  inset: 4px;
  z-index: 10;
  background: rgba(11, 15, 24, 0.97);
  border: 1px solid rgba(148, 163, 184, 0.24);
  backdrop-filter: blur(18px);
  border-radius: 15px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.star-controls { display: flex; gap: 6px; flex-wrap: wrap; }
.star-controls .opt-pill { min-height: 36px; flex: 1 0 auto; padding: 0 8px; }
.expression-summary { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; font-size: 13px; color: #b0bbcf; }
.expression-summary strong { color: #72e8d3; font-size: 15px; }
.expression-grid { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 8px; container-type: inline-size; }
.expression-choice {
  color: #dce6f6;
  background: #111927;
  border: 1px solid #2a374b;
  border-radius: 14px;
  display: grid;
  justify-items: center;
  align-content: center;
  gap: 3px;
  padding: 10px 2px;
  cursor: pointer;
  position: relative;
}
.expression-choice svg { width: 32px; height: 32px; stroke: #9ab9ea; fill: none; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.expression-choice strong { font-size: 18px; }
.expression-choice span { font-size: 13px; }
.expression-choice small { font-size: 11px; color: #aabbd0; }
.expression-choice:hover, .expression-choice:focus-visible { border-color: #7ac7cb; }
.expression-choice.active { background: #0b302e; color: #9dffec; border-color: #50dfc5; }
.expression-choice.active svg { stroke: currentColor; }
.expression-choice.active::after { content: '✓'; position: absolute; top: 5px; right: 8px; font-weight: bold; }
@container (max-width: 320px) {
  .expression-choice small { display: none; }
  .expression-choice svg { width: 26px; height: 26px; }
}
.studio-tabs {
  container-type: inline-size;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 5px;
  background: #070a10;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 11px;
  padding: 4px;
  flex-shrink: 0;
}

.st-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  border-radius: 8px;
  border: none;
  background: transparent;
  color: #94a3b8;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.15s ease;
}

@container (max-width: 410px) {
  .st-tab { padding: 0; font-size: 12px; }
  .st-tab :deep(svg) { display: none; }
}

.st-tab.active {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
}

.studio-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  touch-action: pan-y;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 2px;
}

.sec-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.avatar-modes {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.avatar-modes button {
  min-height: 44px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  background: #111c2a;
  color: #cbd5e1;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.avatar-modes button[aria-pressed="true"], .mode-notice {
  color: #99f6e4;
  border: 1px solid #2dd4bf;
  background: #103334;
}

.mode-notice {
  position: absolute;
  z-index: 4;
  top: 10px;
  border-radius: 99px;
  padding: 6px 12px;
  font-size: 13px;
  pointer-events: none;
}

.sec-label {
  font-size: 12.5px;
  font-weight: 700;
  color: #cbd5e1;
}

.filter-tabs {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.ftab {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: rgba(30, 41, 59, 0.72);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 7px;
  padding: 4px 9px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}

.ftab.active {
  background: rgba(13, 148, 136, 0.35);
  border-color: #2dd4bf;
  color: #ffffff;
}

.three-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}
.three-grid .model-card {
  color: #e2e8f0;
  font-size: 13px;
  text-align: center;
  padding-bottom: 6px;
}
.three-grid img { width: 100%; height: clamp(108px, 15vh, 158px); object-fit: contain; display: block; margin-bottom: 5px; }

.model-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.model-card {
  text-align: left;
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 11px;
  padding: 0;
  overflow: hidden;
  cursor: pointer;
  transition: all 0.14s ease;
  display: flex;
  flex-direction: column;
}

.model-card:hover {
  border-color: rgba(45, 212, 191, 0.45);
}

.model-card.selected {
  border-color: #2dd4bf;
  background: rgba(13, 148, 136, 0.2);
}

.model-card.moss-card {
  grid-column: span 2;
  border-color: rgba(239, 68, 68, 0.36);
  background: rgba(69, 10, 10, 0.32);
}

.card-thumb {
  position: relative;
  width: 100%;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  background: radial-gradient(circle at 50% 35%, #162032 0%, #0a0d15 72%);
}

.card-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: center 30%;
  display: block;
  transition: transform 0.18s ease;
}

.model-card:hover .card-thumb img {
  transform: scale(1.045);
}

.moss-card .card-thumb {
  aspect-ratio: 16 / 7;
}

.moss-card .card-thumb img {
  object-position: center 52%;
}

.card-info {
  padding: 8px 10px 9px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.card-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.card-title {
  font-size: 13px;
  font-weight: 700;
  color: #f8fafc;
}

.card-tag {
  position: absolute;
  right: 6px;
  top: 6px;
  font-size: 10.5px;
  padding: 2px 7px;
  border-radius: 99px;
  background: rgba(6, 10, 18, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.2);
  color: #cbd5e1;
  backdrop-filter: blur(4px);
  max-width: calc(100% - 12px);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.card-desc {
  font-size: 11px;
  color: #94a3b8;
  line-height: 1.35;
}

.option-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.two-col-pills {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}

.three-col-pills {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.four-col-pills {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.opt-pill {
  background: #090d16;
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  text-align: center;
}

.opt-pill.active {
  background: rgba(13, 148, 136, 0.28);
  border-color: #2dd4bf;
  color: #ffffff;
}

.opt-pill.moss {
  background: rgba(185, 28, 28, 0.32);
  border-color: #ef4444;
  color: #fecaca;
}

.mic-select {
  width: 100%;
  height: 36px;
  background: #080b12;
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 8px;
  padding: 0 10px;
  font-size: 12.5px;
  outline: none;
}

.camera-slot-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.camera-slot-pills .opt-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.camera-live-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #22c55e;
  box-shadow: 0 0 6px rgba(34, 197, 94, 0.85);
}

.camera-status-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.camera-preview-box {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  background: #05070c;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 10px;
  overflow: hidden;
}

.camera-preview-tag {
  position: absolute;
  left: 8px;
  bottom: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: #cbd5e1;
  background: rgba(8, 12, 20, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.28);
}

.camera-preview-tag.live {
  color: #86efac;
  border-color: rgba(34, 197, 94, 0.55);
}

.vp-box {
  background: #101622;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 12px;
  padding: 11px 13px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.sub-line {
  padding-top: 8px;
  border-top: 1px solid rgba(148, 163, 184, 0.12);
}

.mini-switch {
  width: 42px;
  height: 24px;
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

.mini-switch.on {
  background: rgba(16, 185, 129, 0.85);
  border-color: #34d399;
}

.mini-switch-knob {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #f8fafc;
  transform: translateX(0);
  transition: transform 0.18s ease;
}

.mini-switch.on .mini-switch-knob {
  transform: translateX(18px);
}

.vocab-jump-btn {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  background: rgba(45, 212, 191, 0.12);
  border: 1px solid rgba(45, 212, 191, 0.35);
  color: #99f6e4;
  border-radius: 11px;
  padding: 10px 13px;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
}

.vocab-jump-btn:hover {
  background: rgba(45, 212, 191, 0.22);
  color: #ffffff;
}

.vp-status {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vp-badge {
  font-size: 12px;
  font-weight: 700;
  color: #cbd5e1;
}

.vp-badge.on {
  color: #6ee7b7;
}

.vp-desc {
  font-size: 11px;
  color: #94a3b8;
}

.wake-input-row {
  display: flex;
  gap: 6px;
  align-items: center;
}

.wake-input {
  flex: 1;
  min-width: 0;
  background: rgba(9, 10, 15, 0.9);
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 8px;
  padding: 6px 10px;
  color: #f1f5f9;
  font-size: 12px;
  outline: none;
}

.wake-input:focus {
  border-color: var(--accent-cyan);
}

.wake-btn.active {
  border-color: rgba(251, 191, 36, 0.55);
  color: #fde68a;
  background: rgba(245, 158, 11, 0.16);
}

.wake-btn.awake {
  border-color: #34d399;
  color: #ecfdf5;
  background: rgba(16, 185, 129, 0.28);
  box-shadow: 0 0 12px rgba(52, 211, 153, 0.32);
}

.aura-halo {
  position: absolute;
  width: 236px;
  height: 236px;
  top: 12%;
  border-radius: 50%;
  border: 1.5px solid var(--accent-cyan);
  transition: transform 0.08s ease-out, box-shadow 0.08s ease-out;
  pointer-events: none;
  z-index: 0;
}

.subtitle-box {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 8px;
  z-index: 3;
  max-height: 36%;
  overflow-y: auto;
  touch-action: pan-y;
  background: rgba(9, 10, 15, 0.86);
  border: 1px solid rgba(148, 163, 184, 0.22);
  backdrop-filter: blur(12px);
  border-radius: 15px;
  padding: 11px 15px;
  cursor: pointer;
}

.subtitle-box.moss-border {
  border-color: rgba(239, 68, 68, 0.48);
}

.subtitle-restore-chip {
  position: absolute;
  right: 10px;
  bottom: 10px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: rgba(14, 19, 29, 0.88);
  color: #94a3b8;
  border: 1px solid var(--border-subtle);
  border-radius: 99px;
  padding: 6px 13px;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
}

.badge-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 5px;
}

.mini-badge {
  font-size: 11.5px;
  font-weight: 800;
  padding: 2px 9px;
  border-radius: 99px;
}

.mini-badge.green {
  color: #6ee7b7;
  background: rgba(16, 185, 129, 0.2);
}

.mini-badge.red {
  color: #fecaca;
  background: rgba(185, 28, 28, 0.3);
}

.mini-badge.amber {
  color: #fde68a;
  background: rgba(245, 158, 11, 0.18);
}

.user-line {
  font-size: 12.5px;
  color: var(--accent-cyan);
  margin-bottom: 4px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.assistant-line {
  font-size: 17px;
  font-weight: 700;
  line-height: 1.42;
  color: #f8fafc;
}

.prompts-popover {
  position: absolute;
  right: 8px;
  bottom: 8px;
  width: min(320px, calc(100% - 16px));
  z-index: 9;
  background: rgba(12, 17, 28, 0.96);
  border: 1px solid rgba(45, 212, 191, 0.35);
  border-radius: 12px;
  padding: 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.7);
}

.p-item {
  text-align: left;
  background: rgba(30, 41, 59, 0.6);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 12px;
  cursor: pointer;
}

.p-item:hover {
  border-color: var(--accent-cyan);
  background: rgba(13, 148, 136, 0.24);
}

.p-item.moss {
  border-color: rgba(239, 68, 68, 0.35);
  color: #fecaca;
}

.keyboard-bar {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-shrink: 0;
}

.dock-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.call-btn {
  flex: 1.35;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgba(16, 185, 129, 0.18);
  color: #6ee7b7;
  border: 1px solid rgba(52, 211, 153, 0.45);
  border-radius: 13px;
  padding: 0 16px;
  font-weight: 800;
  font-size: 15.5px;
  cursor: pointer;
  height: 50px;
  white-space: nowrap;
  transition: all 0.16s ease;
}

.call-btn.active {
  background: rgba(16, 185, 129, 0.3);
  color: #ecfdf5;
  border-color: #34d399;
}

.call-btn.speaking {
  background: rgba(16, 185, 129, 0.45);
  box-shadow: 0 0 16px rgba(52, 211, 153, 0.45);
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  border-radius: 13px;
  padding: 0 14px;
  font-weight: 700;
  font-size: 14px;
  cursor: pointer;
  height: 50px;
  white-space: nowrap;
}

.wake-btn,
.ptt-btn {
  flex: 0.9;
}

.kbd-toggle {
  padding: 0 13px;
  flex-shrink: 0;
}

.icon-btn.active {
  border-color: var(--accent-cyan);
  color: #99f6e4;
  background: rgba(45, 212, 191, 0.16);
}

.chat-input {
  flex: 1;
  min-width: 0;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 11px;
  padding: 0 12px;
  color: var(--text-primary);
  font-size: 13px;
  height: 42px;
  outline: none;
}

.chat-input:focus {
  border-color: var(--accent-cyan);
}

.send-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: #0d9488;
  color: #ffffff;
  border: none;
  border-radius: 11px;
  padding: 0 14px;
  font-weight: 700;
  font-size: 13px;
  height: 44px;
  cursor: pointer;
  white-space: nowrap;
}

/* ==================== 手机竖屏适配 ==================== */
@media (max-width: 860px) {
  .avatar-pane {
    height: auto;
    width: 100%;
    overflow: visible;
    padding: 10px 12px;
    gap: 8px;
  }
  .avatar-pane.drawer-open {
    min-height: min(88dvh, 760px);
  }
  .avatar-header {
    min-height: 44px;
  }
  .character-stage {
    flex: 1 1 auto;
    min-height: 260px;
  }
  .studio-drawer {
    inset: 0;
  }
  .keyboard-bar {
    flex-wrap: wrap;
  }
  .chat-input {
    height: 44px;
    font-size: 16px;
  }
  .wake-input-row {
    flex-wrap: wrap;
  }
  .wake-input-row .wake-input {
    flex: 1 1 120px;
  }
  .wake-input {
    font-size: 16px;
  }
}
@media (max-width: 860px) and (orientation: landscape) {
  .character-stage {
    flex: none;
    height: calc(100dvh - 130px);
    min-height: 200px;
  }
  .drawer-open .character-stage { min-height: 360px; }
}
@media (max-width: 460px) {
  .dock-bar { gap: 5px; }
  .dock-bar button { padding-inline: 6px; gap: 4px; }
  .dock-bar .kbd-toggle { width: 44px; justify-content: center; }
}
@media (orientation: portrait) {
  .avatar-pane, .avatar-pane.drawer-open {
    height: 100%;
    min-height: 0;
    overflow-y: auto;
    border-right: 0;
  }
  .avatar-pane.immersive {
    padding: 0;
    overflow: hidden;
  }
  .immersive:not(.drawer-open) .avatar-header,
  .immersive .subtitle-box,
  .immersive .subtitle-restore-chip,
  .immersive .prompts-popover,
  .immersive .keyboard-bar,
  .immersive .dock-bar { display: none; }
  .immersive .character-stage { min-height: 0; }
  .immersive .portrait-expression {
    display: block;
    position: absolute;
    z-index: 5;
    top: 12px;
    right: 14px;
    min-height: 44px;
    padding: 0 14px;
    border-radius: 22px;
    border: 1px solid #2d514e;
    background: #090e17dc;
    color: #96f0dc;
    font-size: 15px;
    font-weight: 700;
  }
  .immersive.drawer-open .avatar-header { padding: 6px 12px 0; }
}
</style>
