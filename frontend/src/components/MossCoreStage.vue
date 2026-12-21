<script setup lang="ts">
/**
 * 《流浪地球》MOSS 车载量子领航核心全息红眼镜头舞台 (100% 本地矢量与硬件加速渲染)：
 * - 还原 MOSS 标志性深邃机械光圈叶片、360° 方位遥测刻度环、红宝石多层光学镀膜与水平变形宽银幕红光眩光；
 * - 两侧终端代码流滚动演示（纯 CSS transform 动画，无外部依赖），随思考/播报状态动态变速，强化科技感；
 * - WebAudio 0ms 频谱直驱红眼核心脉动、光圈收缩与环形声波雷达；
 * - 严格契合 OLED #090A0F 暗黑防眩光座舱美学。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { MouthVowels } from '../composables/useTrailMateWs'

interface CodeLine {
  t: string
  k?: 'kw' | 'fn' | 'num' | 'str' | 'cmt' | 'ok'
}

// 左侧：领航内核伪代码流
const LEFT_CODE: CodeLine[] = [
  { t: '>>> import moss.kernel as m', k: 'kw' },
  { t: 'from sensors import optical, lidar', k: 'kw' },
  { t: '# MOSS quantum runtime online', k: 'cmt' },
  { t: 'def scan_environment(frame):', k: 'fn' },
  { t: '    alt = telemetry.altitude_m', k: 'num' },
  { t: '    risk = hazard.evaluate(frame)', k: 'fn' },
  { t: '    if risk > 0.72:', k: 'kw' },
  { t: '        return m.override("MAIN")', k: 'str' },
  { t: '    return m.plan_route(alt)', k: 'fn' },
  { t: '' },
  { t: 'while co_pilot.alive:', k: 'kw' },
  { t: '    eye.track(driver.gaze)', k: 'fn' },
  { t: '    stream = optical.capture("front")', k: 'str' },
  { t: '    memory.archive(stream, gps.fix)', k: 'fn' },
  { t: '    if voice.wake("MOSS"):', k: 'kw' },
  { t: '        brain.wake()', k: 'fn' },
  { t: '' },
  { t: '[OK] lidar.calibrated = True', k: 'ok' },
  { t: '[OK] vision.scout/3x online', k: 'ok' },
  { t: '[OK] tts.stream.buffer = 0 ms', k: 'ok' },
  { t: 'kernel.boot("MOSS")', k: 'fn' },
  { t: 'moss.runtime.tick(60)', k: 'fn' },
  { t: 'assert driver.safe is True', k: 'kw' },
  { t: '# MOSS core // stream active', k: 'cmt' },
]

// 右侧：量子遥测与轨迹解算流
const RIGHT_CODE: CodeLine[] = [
  { t: '0x550W 0x7F3A 0xC0DE 0x9E37', k: 'num' },
  { t: 'MOSS.qubit::sync  98.7%', k: 'ok' },
  { t: 'route.optimize("G318")', k: 'fn' },
  { t: '  -> dist = 2148.6 km', k: 'num' },
  { t: '  -> eta  = 41h 26m', k: 'num' },
  { t: 'altitude_m = 4298.0', k: 'num' },
  { t: 'temp_c     = -6.5', k: 'num' },
  { t: 'grip.mu    = 0.31', k: 'num' },
  { t: '# black ice probability rising', k: 'cmt' },
  { t: 'if risk >= 0.72:', k: 'kw' },
  { t: '    MOSS.broadcast("SLOW DOWN")', k: 'str' },
  { t: 'with quantum.lock():', k: 'kw' },
  { t: '    solve(trajectory, dt=1/60)', k: 'fn' },
  { t: '    yield frame.pose', k: 'fn' },
  { t: '' },
  { t: 'memory.blackbox.append(frame)', k: 'fn' },
  { t: 'net.tier = L1 | L2 | L3', k: 'kw' },
  { t: 'tts.voice_preset = "moss"', k: 'str' },
  { t: '' },
  { t: '[SYNC] gps.fix  lat=30.05', k: 'ok' },
  { t: '[SYNC] lng=101.96 alt=4298', k: 'ok' },
  { t: '[SYNC] hdop=0.8 sat=14', k: 'ok' },
  { t: 'MOSS.eye.flare(x=1.91:1)', k: 'fn' },
  { t: '>>> await MOSS.run()', k: 'kw' },
]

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

// 代码滚动速度随交互状态变化：推演最快、播报次之、待机巡航最慢
const codeSpeed = computed(() => {
  if (props.status === 'thinking') return 0.45
  if (props.status === 'speaking') return 0.68
  if (props.status === 'listening') return 0.84
  return 1
})
const leftDuration = computed(() => Math.round(38 * codeSpeed.value))
const rightDuration = computed(() => Math.round(29 * codeSpeed.value))

const coreStateText = computed(() => {
  if (props.status === 'speaking') return 'MOSS // TRANSMITTING'
  if (props.status === 'listening') return 'MOSS // LISTENING'
  if (props.status === 'thinking') return 'MOSS // COMPUTING'
  if (props.emotion === 'warn') return 'MOSS // HAZARD PROTOCOL ACTIVE'
  return 'MOSS // STANDBY GUARD'
})
</script>

<template>
  <div
    class="moss-stage"
    :class="{ hot: status === 'thinking' || status === 'speaking' }"
    @click="emit('stageTap')"
  >
    <!-- 两侧终端代码滚动流（纯 CSS 无缝循环，不依赖任何外部字体/AI 服务） -->
    <div class="code-field" aria-hidden="true">
      <div class="code-col left">
        <div class="code-track" :style="{ animationDuration: leftDuration + 's' }">
          <template v-for="copy in 2" :key="copy">
            <div
              v-for="(line, i) in LEFT_CODE"
              :key="`l-${copy}-${i}`"
              class="code-line"
              :class="line.k"
            >{{ line.t || ' ' }}</div>
          </template>
        </div>
      </div>
      <div class="code-col right">
        <div class="code-track reverse" :style="{ animationDuration: rightDuration + 's' }">
          <template v-for="copy in 2" :key="copy">
            <div
              v-for="(line, i) in RIGHT_CODE"
              :key="`r-${copy}-${i}`"
              class="code-line"
              :class="line.k"
            >{{ line.t || ' ' }}</div>
          </template>
        </div>
      </div>
    </div>

    <!-- 运行时终端角标 -->
    <div class="runtime-tag" aria-hidden="true">
      <span class="rt-dot"></span>
      <span>MOSS://RUNTIME</span>
      <span class="rt-caret">▮</span>
    </div>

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

      <!-- MOSS 钛合金装甲镜筒底座 -->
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
        MOSS · QUANTUM NAVIGATION CORE
      </text>
    </svg>
  </div>
</template>

<style scoped>
.moss-stage {
  position: relative;
  container-type: inline-size;
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  z-index: 1;
  user-select: none;
  isolation: isolate;
}

/* ---------- 滚动代码流 ---------- */
.code-field {
  position: absolute;
  inset: 0;
  z-index: 0;
  pointer-events: none;
  -webkit-mask-image: linear-gradient(to bottom, transparent 0%, #000 14%, #000 86%, transparent 100%);
  mask-image: linear-gradient(to bottom, transparent 0%, #000 14%, #000 86%, transparent 100%);
}

.code-col {
  position: absolute;
  top: 0;
  bottom: 0;
  width: max-content;
  max-width: 40%;
  overflow: hidden;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace;
  font-size: 10px;
  line-height: 1.62;
  letter-spacing: 0.01em;
  opacity: 0.9;
}

.code-col.left {
  left: 8px;
  text-align: left;
  -webkit-mask-image: linear-gradient(to right, #000 60%, transparent 100%);
  mask-image: linear-gradient(to right, #000 60%, transparent 100%);
}

.code-col.right {
  right: 8px;
  text-align: right;
  -webkit-mask-image: linear-gradient(to left, #000 60%, transparent 100%);
  mask-image: linear-gradient(to left, #000 60%, transparent 100%);
}

.code-track {
  display: flex;
  flex-direction: column;
  will-change: transform;
  animation-name: codeScrollUp;
  animation-timing-function: linear;
  animation-iteration-count: infinite;
}

.code-track.reverse {
  animation-name: codeScrollDown;
}

.code-line {
  height: 16px;
  white-space: pre;
  color: rgba(248, 113, 113, 0.34);
  text-shadow: 0 0 6px rgba(239, 68, 68, 0.18);
}

.code-line.kw { color: rgba(253, 164, 175, 0.62); }
.code-line.fn { color: rgba(251, 191, 36, 0.5); }
.code-line.num { color: rgba(147, 197, 253, 0.46); }
.code-line.str { color: rgba(94, 234, 212, 0.44); }
.code-line.cmt { color: rgba(148, 163, 184, 0.36); font-style: italic; }
.code-line.ok { color: rgba(248, 113, 113, 0.68); font-weight: 700; }

.moss-stage.hot .code-line {
  color: rgba(248, 113, 113, 0.46);
  text-shadow: 0 0 8px rgba(239, 68, 68, 0.32);
}
.moss-stage.hot .code-line.kw { color: rgba(254, 205, 211, 0.78); }
.moss-stage.hot .code-line.fn { color: rgba(252, 211, 77, 0.68); }
.moss-stage.hot .code-line.ok { color: rgba(254, 202, 202, 0.9); }

@keyframes codeScrollUp {
  from { transform: translate3d(0, 0, 0); }
  to { transform: translate3d(0, -50%, 0); }
}

@keyframes codeScrollDown {
  from { transform: translate3d(0, -50%, 0); }
  to { transform: translate3d(0, 0, 0); }
}

/* ---------- 运行时角标 ---------- */
.runtime-tag {
  position: absolute;
  top: 6px;
  left: 10px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border: 1px solid rgba(239, 68, 68, 0.32);
  border-radius: 6px;
  background: rgba(9, 10, 15, 0.62);
  color: rgba(252, 165, 165, 0.86);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  pointer-events: none;
  backdrop-filter: blur(4px);
}

.rt-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #ef4444;
  box-shadow: 0 0 8px #ef4444;
  animation: rtBlink 1.6s ease-in-out infinite;
}

.rt-caret {
  color: #f87171;
  animation: rtCaret 1s steps(1, end) infinite;
}

@keyframes rtBlink {
  0%, 100% { opacity: 0.35; }
  50% { opacity: 1; }
}

@keyframes rtCaret {
  0%, 49% { opacity: 1; }
  50%, 100% { opacity: 0; }
}

/* ---------- MOSS 核心 SVG ---------- */
.moss-svg {
  position: relative;
  z-index: 1;
  width: 78%;
  max-width: 340px;
  max-height: 84%;
  filter: drop-shadow(0 0 28px rgba(220, 38, 38, 0.28));
}

/* 窄屏 / 竖屏：隐藏右侧代码流，保持核心清晰 */
@container (max-width: 480px) {
  .code-col.right { display: none; }
  .code-col { font-size: 9px; max-width: 34%; opacity: 0.5; }
  .code-line { height: 14px; }
}

@media (prefers-reduced-motion: reduce) {
  .code-track { animation: none; }
  .rt-caret { animation: none; }
}
</style>