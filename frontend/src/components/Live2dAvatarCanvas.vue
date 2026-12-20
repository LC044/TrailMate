<script lang="ts">
export type AvatarModelId =
  | 'hiyori'
  | 'hoshino_ai'
  | 'senko'
  | 'mao_pro'
  | 'haru'
  | 'zhongli'
  | 'gongzi'
  | 'natori'
  | 'mark'
  | 'wanko'
  | 'moss_core'

export type VoiceChoiceId = 'xiaoyi' | 'xiaoxiao' | 'xiaoni' | 'yunxi' | 'yunjian' | 'moss'
export type GestureName = 'greeting' | 'special'

export interface AvatarPreset {
  id: AvatarModelId
  name: string
  badge: string
  desc: string
  icon: string
  category: 'male' | 'female' | 'special'
  kind: 'live2d' | 'moss'
  url: string
  portraitRatio: number
  topOffsetRatio: number
  maxWidthFactor?: number
  forcePortraitZoom?: boolean
  recommendedVoice: VoiceChoiceId
}

export const AVATAR_PRESETS: AvatarPreset[] = [
  {
    id: 'natori',
    name: '名取飒马',
    badge: '西装绅士领航官',
    desc: 'Live2D官方旗舰男主 · 11套表情+8套绅士动作',
    icon: '🎩',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/natori/Natori.model3.json',
    portraitRatio: 0.52,
    topOffsetRatio: 0.03,
    recommendedVoice: 'yunjian',
  },
  {
    id: 'zhongli',
    name: '钟离先生',
    badge: '沉稳国风搭档',
    desc: '儒雅博学安全感拉满 · 配沉稳磁性男声',
    icon: '🐉',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/zhongli/zhonglicat.model3.json',
    portraitRatio: 1.05,
    topOffsetRatio: -0.14,
    maxWidthFactor: 0.92,
    forcePortraitZoom: true,
    recommendedVoice: 'yunjian',
  },
  {
    id: 'gongzi',
    name: '公子·达达利亚',
    badge: '飒爽热血兄弟',
    desc: '4K原画爽朗少年武人 · 陪你征服川藏雪山',
    icon: '🌊',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/gongzi/gongzi.model3.json',
    portraitRatio: 1.12,
    topOffsetRatio: -0.2,
    maxWidthFactor: 0.9,
    forcePortraitZoom: true,
    recommendedVoice: 'yunxi',
  },
  {
    id: 'mark',
    name: '阿凯 (Mark)',
    badge: '阳光卡通男孩',
    desc: '憨萌元气大男孩 · 6套活泼挥手点头动作',
    icon: '🧢',
    category: 'male',
    kind: 'live2d',
    url: '/models/live2d/mark/Mark.model3.json',
    portraitRatio: 0.88,
    topOffsetRatio: 0.06,
    recommendedVoice: 'yunxi',
  },
  {
    id: 'hiyori',
    name: '小豆 (桃濑日和)',
    badge: '邻家元气少女',
    desc: '温暖双马尾开衫少女 · 10套日常动作',
    icon: '🎀',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/hiyori/Hiyori.model3.json',
    portraitRatio: 0.53,
    topOffsetRatio: 0.04,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'hoshino_ai',
    name: '星野爱',
    badge: '星眸元气偶像',
    desc: '璀璨六芒星高光眼 · 爱心眼活力拉满',
    icon: '⭐',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/hoshino_ai/Hoshino_Ai.model3.json',
    portraitRatio: 0.54,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'senko',
    name: '仙狐小姐',
    badge: '治愈狐耳旅伴',
    desc: '毛茸茸金发狐耳 · 温柔解乏最治长途困倦',
    icon: '🦊',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/senko/senko.model3.json',
    portraitRatio: 0.55,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'mao_pro',
    name: '星瞳 (Mao)',
    badge: '虹色魔法少女',
    desc: '4K原画 · 星星眼表情 + 五元音精细口型',
    icon: '🪄',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/mao_pro/mao_pro.model3.json',
    portraitRatio: 0.56,
    topOffsetRatio: 0.03,
    recommendedVoice: 'xiaoyi',
  },
  {
    id: 'haru',
    name: '小春 (Haru)',
    badge: '知性温柔学姐',
    desc: '黑长直体贴学姐 · 8套细腻表情与互动',
    icon: '🌸',
    category: 'female',
    kind: 'live2d',
    url: '/models/live2d/haru/Haru.model3.json',
    portraitRatio: 0.52,
    topOffsetRatio: 0.04,
    recommendedVoice: 'xiaoxiao',
  },
  {
    id: 'wanko',
    name: '汪仔 (柴犬)',
    badge: '呆萌护航柴犬',
    desc: '摇头晃脑会张嘴说话的吉祥物小柴犬',
    icon: '🐶',
    category: 'special',
    kind: 'live2d',
    url: '/models/live2d/wanko/Wanko.model3.json',
    portraitRatio: 0.96,
    topOffsetRatio: 0.08,
    recommendedVoice: 'xiaoni',
  },
  {
    id: 'moss_core',
    name: 'MOSS (550W)',
    badge: '量子领航核心',
    desc: '《流浪地球》红眼光学镜头 · 严寒险段护航',
    icon: '🔴',
    category: 'special',
    kind: 'moss',
    url: '',
    portraitRatio: 1,
    topOffsetRatio: 0,
    recommendedVoice: 'moss',
  },
]
</script>

<script setup lang="ts">
/**
 * PixiJS v7 + pixi-live2d-display (Cubism 4) 多角色原画级 2D 数字人渲染引擎：
 * - 100% 本地静态打包 6 款高颜值 Live2D 角色 (日和 / 星野爱 / 仙狐 / Mao / 小春 / 柴犬汪仔)；
 * - 智能长宽比自适应半身构图 (同时适配全身立绘与半身/萌宠立绘，绝不裁脸或压扁)；
 * - 兼容标准口型 (ParamMouthOpenY)、大写参数 (PARAM_MOUTH_OPEN_Y) 与 Cubism Pro 五元音口型 (ParamA/I/U/E/O) 0ms 频谱同步。
 */
import { onMounted, onUnmounted, ref, watch } from 'vue'
import * as PIXI from 'pixi.js'
import { Live2DModel } from 'pixi-live2d-display-lipsyncpatch/cubism4'
import type { MouthVowels } from '../composables/useTrailMateWs'

;(window as any).PIXI = PIXI
Live2DModel.registerTicker(PIXI.Ticker)

const props = defineProps<{
  parkingPose?: string
  avatarId: Exclude<AvatarModelId, 'moss_core'>
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  mouthOpen: number
  mouthVowels: MouthVowels
  micVolume?: number
  nod?: boolean
  expressionId?: string
}>()

const emit = defineEmits<{
  (e: 'stageTap'): void
}>()

const hostRef = ref<HTMLDivElement | null>(null)
const isLoading = ref(true)
const renderError = ref(false)

let app: PIXI.Application | null = null
watch(() => [props.parkingPose, props.status], () => {
  if (app) app.ticker.maxFPS = props.parkingPose === 'rest' && props.status !== 'speaking' ? 10 : 0
})
let currentModel: any = null
let resizeObserver: ResizeObserver | null = null
let loadToken = 0

function fitModelHalfBody() {
  if (!app || !currentModel || !hostRef.value) return
  const preset = AVATAR_PRESETS.find((p) => p.id === props.avatarId) || AVATAR_PRESETS[0]
  const stageW = Math.max(240, hostRef.value.clientWidth)
  const stageH = Math.max(260, hostRef.value.clientHeight)

  currentModel.scale.set(1)
  const bounds = currentModel.getLocalBounds()
  const rawH = Math.max(100, bounds.height)
  const rawW = Math.max(100, bounds.width)
  const tallness = rawH / rawW

  const effectivePortraitRatio =
    !preset.forcePortraitZoom && tallness < 1.45 ? Math.max(0.88, preset.portraitRatio) : preset.portraitRatio
  const scaleByH = (stageH * 0.88) / (rawH * effectivePortraitRatio)
  const scaleByW = (stageW * (preset.maxWidthFactor || 1.16)) / rawW
  const finalScale = Math.min(scaleByH, scaleByW)

  // 用局部包围盒中心精准水平对齐，彻底消除不同画师画布原点偏移
  currentModel.scale.set(finalScale)
  const cx = bounds.x + bounds.width * 0.5
  const topY = bounds.y
  currentModel.x = stageW * 0.5 - cx * finalScale
  currentModel.y = stageH * preset.topOffsetRatio - topY * finalScale
}

function applyEmotionExpression(emotion: string) {
  if (!currentModel) return
  try {
    if (props.avatarId === 'mao_pro') {
      const expMap: Record<string, string> = {
        happy: 'exp_01',
        calm: 'exp_01',
        excited: 'exp_04',
        care: 'exp_05',
        thinking: 'exp_01',
        warn: 'exp_08',
      }
      currentModel.expression(expMap[emotion] || 'exp_01')
    } else if (props.avatarId === 'hoshino_ai') {
      if (emotion === 'excited') {
        currentModel.expression('xinxin.exp3.json')
      } else if (emotion === 'warn') {
        currentModel.expression('sq.exp3.json')
      }
    } else if (props.avatarId === 'haru') {
      const haruMap: Record<string, string> = {
        happy: 'F01',
        excited: 'F05',
        care: 'F02',
        thinking: 'F06',
        warn: 'F03',
        calm: 'F01',
      }
      currentModel.expression(haruMap[emotion] || 'F01')
    } else if (props.avatarId === 'zhongli') {
      if (emotion === 'warn') currentModel.expression('yansu')
      else if (emotion === 'excited') currentModel.expression('longjiao')
      else currentModel.expression('weixiao')
    } else if (props.avatarId === 'gongzi') {
      if (emotion === 'excited') currentModel.expression('star_eyes')
      else if (emotion === 'warn') currentModel.expression('hu')
      else currentModel.expression('xiao')
    } else if (props.avatarId === 'natori') {
      const natMap: Record<string, string> = {
        happy: 'Smile',
        excited: 'Surprised',
        care: 'Normal',
        warn: 'Angry',
        thinking: 'Normal',
        calm: 'Normal',
      }
      currentModel.expression(natMap[emotion] || 'Normal')
    } else if (emotion === 'excited') {
      playGesture('special')
    }
  } catch {}
}

async function playGesture(kind: GestureName) {
  if (!currentModel) return
  try {
    switch (props.avatarId) {
      case 'mao_pro': {
        if (kind === 'special') {
          currentModel.expression('exp_04')
          await currentModel.motion('', 3 + Math.floor(Math.random() * 3))
        } else {
          currentModel.expression('exp_02')
          await currentModel.motion('', Math.floor(Math.random() * 3))
          setTimeout(() => applyEmotionExpression(props.emotion), 1600)
        }
        break
      }
      case 'hoshino_ai': {
        currentModel.expression(kind === 'special' ? 'xinxin.exp3.json' : 'zs1.exp3.json')
        await currentModel.motion('', 0)
        break
      }
      case 'senko': {
        if (kind === 'special') {
          await currentModel.motion('Taphead', 0)
        } else {
          await currentModel.motion('Tap', 0)
        }
        break
      }
      case 'haru': {
        currentModel.expression(kind === 'special' ? 'F05' : 'F01')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 4))
        break
      }
      case 'wanko': {
        await currentModel.motion('TapBody', kind === 'special' ? 1 : 0)
        break
      }
      case 'zhongli': {
        currentModel.expression(kind === 'special' ? 'longjiao' : 'weixiao')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 3))
        break
      }
      case 'gongzi': {
        currentModel.expression(kind === 'special' ? 'star_eyes' : 'xingfen')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 3))
        break
      }
      case 'natori': {
        currentModel.expression(kind === 'special' ? 'Smile' : 'Normal')
        await currentModel.motion('TapBody', Math.floor(Math.random() * 5))
        break
      }
      case 'mark': {
        await currentModel.motion('Idle', Math.floor(Math.random() * 6))
        break
      }
      case 'hiyori':
      default: {
        if (kind === 'special') {
          await currentModel.motion('TapBody', 0)
        } else {
          await currentModel.motion('Idle', Math.floor(Math.random() * 5) + 1)
        }
        break
      }
    }
  } catch {}
}

function bindLive2dRealtimeHooks(model: any) {
  const internal = model.internalModel
  if (!internal || !internal.coreModel) return
  const core = internal.coreModel

  const paramIds: string[] = Array.isArray(core._parameterIds) ? core._parameterIds : []
  const pickParam = (a: string, b: string) => (paramIds.includes(a) ? a : paramIds.includes(b) ? b : '')

  const hasProVowels = paramIds.includes('ParamA') && paramIds.includes('ParamO')
  const mouthOpenParam = pickParam('ParamMouthOpenY', 'PARAM_MOUTH_OPEN_Y')
  const mouthFormParam = pickParam('ParamMouthForm', 'PARAM_MOUTH_FORM')
  const mouthUpParam = pickParam('ParamMouthUp', 'PARAM_MOUTH_UP')
  const cheekParam = pickParam('ParamCheek', 'PARAM_CHEEK')
  const angleZParam = pickParam('ParamAngleZ', 'PARAM_ANGLE_Z')
  const angleYParam = pickParam('ParamAngleY', 'PARAM_ANGLE_Y')
  const hasEyeSmile = paramIds.includes('ParamEyeLSmile')

  const eyeParams = [pickParam('ParamEyeLOpen', 'PARAM_EYE_L_OPEN'), pickParam('ParamEyeROpen', 'PARAM_EYE_R_OPEN')].filter(Boolean)
  let welcomeStart = 0
  let smoothTiltZ = 0
  let smoothNodY = 0

  internal.on('beforeModelUpdate', () => {
    const speaking = props.status === 'speaking' || props.mouthOpen > 0.03
    const openVal = Math.min(1, props.mouthOpen * 1.32)
    const mood = props.expressionId
    const smile = mood === 'sad' ? -0.45 : mood === 'serious' || mood === 'cool' ? 0 :
      mood === 'shy' ? 0.32 : mood === 'joy' || mood === 'playful' ? 0.95 : 0.72

    if (hasProVowels) {
      if (speaking) {
        core.setParameterValueById('ParamA', Math.min(1, props.mouthVowels.aa * 1.35))
        core.setParameterValueById('ParamI', Math.min(1, props.mouthVowels.ih * 1.25))
        core.setParameterValueById('ParamU', Math.min(1, props.mouthVowels.ou * 1.25))
        core.setParameterValueById('ParamE', Math.min(1, props.mouthVowels.ee * 1.3))
        core.setParameterValueById('ParamO', Math.min(1, props.mouthVowels.oh * 1.3))
      } else {
        core.setParameterValueById('ParamA', 0)
        core.setParameterValueById('ParamI', 0)
        core.setParameterValueById('ParamU', 0)
        core.setParameterValueById('ParamE', 0)
        core.setParameterValueById('ParamO', 0)
      }
      if (mouthUpParam && props.emotion !== 'warn') {
        core.setParameterValueById(mouthUpParam, Math.max(0, smile * .9))
      }
    }

    if (mouthOpenParam) {
      core.setParameterValueById(mouthOpenParam, speaking ? openVal : 0)
      if (mouthFormParam) {
        const spreadVsRound =
          props.mouthVowels.ee + props.mouthVowels.ih - (props.mouthVowels.ou + props.mouthVowels.oh) * 0.9
        const baseSmile = props.emotion === 'warn' ? -0.1 : smile
        const form = speaking ? Math.max(-0.45, Math.min(1, baseSmile * 0.65 + spreadVsRound * 0.6)) : baseSmile
        core.setParameterValueById(mouthFormParam, form)
      }
    }

    if (cheekParam) {
      const cheekTarget = mood === 'shy' ? 1 : props.emotion === 'excited' || props.emotion === 'happy' ? 0.65 : 0.35
      core.setParameterValueById(cheekParam, cheekTarget)
    }
    if (hasEyeSmile && props.avatarId === 'hiyori') {
      const eyeSmile = props.emotion === 'excited' ? 0.48 : props.emotion === 'happy' ? 0.25 : 0.08
      core.setParameterValueById('ParamEyeLSmile', eyeSmile)
      core.setParameterValueById('ParamEyeRSmile', eyeSmile)
    }

    let targetZ = 0
    let targetY = 0
    if (props.status === 'listening') {
      targetZ = 8 + (props.micVolume || 0) * 5
      targetY = props.nod ? -5 : 4
    } else if (props.status === 'thinking' || props.emotion === 'thinking') {
      targetZ = -11
      targetY = 6
    } else if (speaking) {
      const t = performance.now() * 0.008
      targetY = Math.sin(t * 1.2) * openVal * 7
      targetZ = Math.cos(t * 0.75) * openVal * 5
    }

    if (props.status === 'idle' || speaking) {
      if (mood === 'shy') { targetZ += 9; targetY -= 7 }
      if (mood === 'sad') targetY -= 9
      if (mood === 'cool') targetY += 6
      if (mood === 'playful' || mood === 'sweet') targetZ -= 7
    }

    if (props.parkingPose !== 'welcome') welcomeStart = 0
    if (props.parkingPose === 'welcome' && !welcomeStart) welcomeStart = performance.now()
    if (!speaking && props.status !== 'thinking' && props.status !== 'listening') {
      const seconds = performance.now() / 1000
      if (props.parkingPose === 'rest') {
        for (const eye of eyeParams) core.setParameterValueById(eye, 0.06)
        targetY = -12 + 1.4 * Math.sin(seconds * 1.45)
        targetZ = -7
      } else if (props.parkingPose === 'wait') {
        targetZ = 5 * Math.sin(seconds * 0.7)
        targetY = 2 + 3 * Math.cos(seconds * 0.48)
      } else if (welcomeStart) {
        const t = (performance.now() - welcomeStart) / 1000
        targetY = 12 * Math.sin(t * 6) * Math.exp(-t * 0.9)
        targetZ = 7 * Math.exp(-t * 0.75)
      }
    }

    smoothTiltZ += (targetZ - smoothTiltZ) * 0.14
    smoothNodY += (targetY - smoothNodY) * 0.16

    if (angleZParam && Math.abs(smoothTiltZ) > 0.15) {
      const curZ = core.getParameterValueById(angleZParam) || 0
      core.setParameterValueById(angleZParam, Math.max(-30, Math.min(30, curZ + smoothTiltZ)))
    }
    if (angleYParam && Math.abs(smoothNodY) > 0.15) {
      const curY = core.getParameterValueById(angleYParam) || 0
      core.setParameterValueById(angleYParam, Math.max(-30, Math.min(30, curY + smoothNodY)))
    }
  })
}

async function loadLive2dPreset(presetId: Exclude<AvatarModelId, 'moss_core'>) {
  if (!app) return
  const token = ++loadToken
  const preset = AVATAR_PRESETS.find((p) => p.id === presetId) || AVATAR_PRESETS[0]

  isLoading.value = true
  renderError.value = false

  try {
    const model = await Live2DModel.from(preset.url, {
      autoInteract: false,
    })

    if (token !== loadToken || !app) {
      model.destroy()
      return
    }

    if (currentModel) {
      app.stage.removeChild(currentModel)
      currentModel.destroy()
      currentModel = null
    }

    currentModel = model
    app.stage.addChild(model as any)
    fitModelHalfBody()
    bindLive2dRealtimeHooks(model)
    applyEmotionExpression(props.emotion)

    isLoading.value = false
    playGesture('greeting')
  } catch {
    if (token === loadToken) {
      isLoading.value = false
      renderError.value = true
    }
  }
}

function handlePointerMove(ev: PointerEvent) {
  if (!currentModel || !hostRef.value) return
  const rect = hostRef.value.getBoundingClientRect()
  const x = ev.clientX - rect.left
  const y = ev.clientY - rect.top
  try {
    currentModel.focus(x, y)
  } catch {}
}

function initPixiStage() {
  const el = hostRef.value
  if (!el) return

  const w = Math.max(240, el.clientWidth)
  const h = Math.max(260, el.clientHeight)

  try {
    app = new PIXI.Application({
      width: w,
      height: h,
      backgroundAlpha: 0,
      antialias: true,
      autoDensity: true,
      resolution: Math.min(window.devicePixelRatio || 1, 2),
    })
    app.ticker.maxFPS = props.parkingPose === 'rest' ? 10 : 0
    el.appendChild(app.view as HTMLCanvasElement)
  } catch {
    isLoading.value = false
    renderError.value = true
    return
  }

  resizeObserver = new ResizeObserver(() => {
    requestAnimationFrame(() => {
      if (!hostRef.value || !app) return
      const nw = Math.max(200, hostRef.value.clientWidth)
      const nh = Math.max(200, hostRef.value.clientHeight)
      app.renderer.resize(nw, nh)
      fitModelHalfBody()
    })
  })
  resizeObserver.observe(el)
}

watch(
  () => props.avatarId,
  (id) => {
    loadLive2dPreset(id)
  },
)

watch(
  () => props.emotion,
  (emo) => {
    applyEmotionExpression(emo)
  },
)

defineExpose({
  playGesture,
})

onMounted(() => {
  initPixiStage()
  if (!renderError.value) {
    loadLive2dPreset(props.avatarId)
  }
})

onUnmounted(() => {
  loadToken++
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (currentModel) {
    try {
      if (app) app.stage.removeChild(currentModel)
      currentModel.destroy()
    } catch {}
    currentModel = null
  }
  if (app) {
    try {
      app.destroy(true)
    } catch {}
    app = null
  }
})
</script>

<template>
  <div
    ref="hostRef"
    class="live2d-canvas-host"
    @pointermove="handlePointerMove"
    @click="emit('stageTap')"
  >
    <div v-if="isLoading" class="loading-pill">
      <span class="spinner-dot"></span>
      <span>加载离线原画 Live2D 旅伴...</span>
    </div>
    <div v-else-if="renderError" class="fallback-pill">
      Live2D 渲染待机 · 语音护航在线
    </div>
  </div>
</template>

<style scoped>
.live2d-canvas-host {
  position: relative;
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  z-index: 1;
}

.live2d-canvas-host :deep(canvas) {
  width: 100% !important;
  height: 100% !important;
  display: block;
  filter: drop-shadow(0 10px 26px rgba(0, 0, 0, 0.55));
}

.loading-pill,
.fallback-pill {
  position: absolute;
  top: 42%;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 14px;
  border-radius: 99px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid rgba(45, 212, 191, 0.38);
  color: #99f6e4;
  font-size: 12px;
  font-weight: 600;
  pointer-events: none;
}

.spinner-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #2dd4bf;
  animation: pulseGlow 0.9s infinite alternate;
}

@keyframes pulseGlow {
  from {
    opacity: 0.35;
    transform: scale(0.85);
  }
  to {
    opacity: 1;
    transform: scale(1.2);
  }
}
</style>
