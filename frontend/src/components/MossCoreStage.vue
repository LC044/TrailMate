<script setup lang="ts">
/**
 * 《流浪地球》MOSS / 550W 车载量子领航核心全息红眼镜头舞台 (100% 本地矢量与硬件加速渲染)：
 * - 还原 550W 标志性深邃机械光圈叶片、360° 方位遥测刻度环、红宝石多层光学镀膜与水平变形宽银幕红光眩光；
 * - WebAudio 0ms 频谱直驱红眼核心脉动、光圈收缩与环形声波雷达；
 * - 严格契合 OLED #090A0F 暗黑防眩光座舱美学。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { MouthVowels } from '../composables/useTrailMateWs'

const props = defineProps<{
  parkingPose?: string
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  mouthOpen: number
  mouthVowels: MouthVowels
  micVolume?: number
}>()

const emit = defineEmits<{
  (e: 'stageTap'): void
}>()

const phase = ref(0)
let raf = 0

onMounted(() => {
  const t0 = performance.now()
  const loop = (now: number) => {
    if (props.parkingPose !== "rest" || props.status === "speaking" || now - t0 - phase.value * 1000 >= 100) phase.value = (now - t0) / 1000
    raf = requestAnimationFrame(loop)
  }
  raf = requestAnimationFrame(loop)
})

onUnmounted(() => {
  if (raf) cancelAnimationFrame(raf)
})

const energy = computed(() => {
  if (props.status === 'speaking') {
    return Math.min(1, props.mouthOpen * 1.15)
  }
  if (props.status === 'listening') {
    return Math.min(1, 0.18 + (props.micVolume || 0) * 0.9)
  }
  if (props.status === 'thinking') {
    return 0.25 + Math.sin(phase.value * 5.2) * 0.15
  }
  if (props.parkingPose === 'rest') return 0.025
  if (props.parkingPose === 'welcome') return 0.45 + Math.sin(phase.value * 5) * 0.22
  if (props.parkingPose === 'wait') return 0.16 + Math.sin(phase.value) * 0.1
  return 0.08 + Math.sin(phase.value * 1.8) * 0.05
})

const pupilScale = computed(() => 0.88 + energy.value * 0.42)
const irisRotation = computed(() => {
  if (props.status === 'thinking') return phase.value * 48
  return Math.sin(phase.value * 0.65) * 14 + energy.value * 18
})
const outerRingRotation = computed(() => -phase.value * 9)

const coreStateText = computed(() => {
  if (props.status === 'speaking') return '550W INTERCOM // TRANSMITTING'
  if (props.status === 'listening') return '550W ACOUSTIC ARRAY // LISTENING'
  if (props.status === 'thinking') return 'QUANTUM NAVIGATION // COMPUTING'
  if (props.emotion === 'warn') return 'G318 HAZARD PROTOCOL // ACTIVE'
  return 'MOSS 550W // STANDBY GUARD'
})
</script>

<template>
  <div class="moss-stage" @click="emit('stageTap')">
    <svg viewBox="0 0 380 380" class="moss-svg">
      <defs>
        <radialGradient id="housingMetal" cx="45%" cy="38%" r="60%">
          <stop offset="0%" stop-color="#273244" />
          <stop offset="55%" stop-color="#111827" />
          <stop offset="100%" stop-color="#06080d" />
        </radialGradient>
        <radialGradient id="lensWell" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="#1a0507" />
          <stop offset="72%" stop-color="#090305" />
          <stop offset="100%" stop-color="#020305" />
        </radialGradient>
        <radialGradient id="mossRedCore" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="#fff1f2" />
          <stop offset="18%" stop-color="#fda4af" />
          <stop offset="45%" stop-color="#ef4444" />
          <stop offset="78%" stop-color="#991b1b" />
          <stop offset="100%" stop-color="#450a0a" stop-opacity="0" />
        </radialGradient>
        <linearGradient id="anamorphicFlare" x1="0" y1="0.5" x2="1" y2="0.5">
          <stop offset="0%" stop-color="#ef4444" stop-opacity="0" />
          <stop offset="35%" stop-color="#f87171" stop-opacity="0.45" />
          <stop offset="50%" stop-color="#ffe4e6" stop-opacity="0.92" />
          <stop offset="65%" stop-color="#f87171" stop-opacity="0.45" />
          <stop offset="100%" stop-color="#ef4444" stop-opacity="0" />
        </linearGradient>
      </defs>

      <!-- 外层 360° 战术遥测刻度环 -->
      <g :transform="`rotate(${outerRingRotation}, 190, 178)`" opacity="0.72">
        <circle
          cx="190"
          cy="178"
          r="142"
          fill="none"
          stroke="#ef4444"
          stroke-opacity="0.26"
          stroke-width="1.2"
          stroke-dasharray="5 9 18 9"
        />
        <circle
          cx="190"
          cy="178"
          r="132"
          fill="none"
          stroke="#94a3b8"
          stroke-opacity="0.2"
          stroke-width="1"
          stroke-dasharray="2 12"
        />
      </g>

      <!-- 550W 钛合金装甲镜筒底座 -->
      <circle cx="190" cy="178" r="118" fill="url(#housingMetal)" stroke="#334155" stroke-width="2.2" />
      <circle cx="190" cy="178" r="103" fill="#090d16" stroke="#1e293b" stroke-width="2" />

      <!-- 四角精密铆钉装饰 -->
      <circle cx="106" cy="94" r="3.2" fill="#475569" />
      <circle cx="274" cy="94" r="3.2" fill="#475569" />
      <circle cx="106" cy="262" r="3.2" fill="#475569" />
      <circle cx="274" cy="262" r="3.2" fill="#475569" />

      <!-- 深邃光学镜腔 -->
      <circle cx="190" cy="178" r="90" fill="url(#lensWell)" stroke="#7f1d1d" stroke-opacity="0.65" stroke-width="1.6" />

      <!-- 旋转机械光圈叶片环 -->
      <g :transform="`rotate(${irisRotation}, 190, 178)`" opacity="0.68">
        <circle
          cx="190"
          cy="178"
          r="72"
          fill="none"
          stroke="#dc2626"
          stroke-opacity="0.35"
          stroke-width="8"
          stroke-dasharray="18 13"
        />
        <circle
          cx="190"
          cy="178"
          r="56"
          fill="none"
          stroke="#f87171"
          stroke-opacity="0.28"
          stroke-width="1.5"
          stroke-dasharray="26 10"
        />
      </g>

      <!-- 声波能量脉冲扩散环 -->
      <circle
        cx="190"
        cy="178"
        :r="46 + energy * 34"
        fill="none"
        stroke="#ef4444"
        :stroke-opacity="0.22 + energy * 0.55"
        :stroke-width="1.4 + energy * 2.4"
      />

      <!-- MOSS 标志性猩红光学核心眼 -->
      <g :transform="`translate(190, 178) scale(${pupilScale})`">
        <circle cx="0" cy="0" r="46" fill="url(#mossRedCore)" />
        <circle cx="0" cy="0" r="16" fill="#fecdd3" :opacity="0.82 + energy * 0.18" />
        <circle cx="0" cy="0" r="7" fill="#ffffff" />
      </g>

      <!-- 光学镜片反光弧与电影级水平红光眩光 (说话时随声压拉宽闪烁) -->
      <ellipse
        cx="190"
        cy="178"
        :rx="68 + energy * 68"
        :ry="2.2 + energy * 3.8"
        fill="url(#anamorphicFlare)"
        :opacity="0.48 + energy * 0.52"
      />
      <path
        d="M 134 136 A 70 70 0 0 1 232 122"
        fill="none"
        stroke="#e2e8f0"
        stroke-opacity="0.18"
        stroke-width="3.5"
        stroke-linecap="round"
      />

      <!-- 工业铭牌蚀刻字样 -->
      <text
        x="190"
        y="320"
        text-anchor="middle"
        fill="#f87171"
        font-size="11.5"
        font-family="monospace"
        font-weight="700"
        letter-spacing="2.2"
      >
        {{ coreStateText }}
      </text>
      <text
        x="190"
        y="337"
        text-anchor="middle"
        fill="#64748b"
        font-size="9.5"
        font-family="monospace"
        letter-spacing="1.6"
      >
        550W QUANTUM CO-DRIVER · TrailMate
      </text>
    </svg>
  </div>
</template>

<style scoped>
.moss-stage {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1;
  user-select: none;
}

.moss-svg {
  width: 86%;
  max-width: 345px;
  max-height: 82%;
  filter: drop-shadow(0 0 28px rgba(220, 38, 38, 0.28));
}
</style>
