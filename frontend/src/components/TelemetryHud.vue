<script setup lang="ts">
import { computed } from 'vue'
import HudIcon from './HudIcon.vue'
import type { RangeStatusSummary } from '../composables/useTrailMateWs'

const props = defineProps<{
  fixFresh: boolean
  simulated: boolean
  lastMeasuredAltitudeM: number | null
  altitudeM: number
  altitudeSource?: string
  climb30m: number
  speedKmh: number
  drivingMin: number
  distToLhasaKm: number | null
  destinationName?: string
  cruiseMode?: boolean
  temporary?: boolean
  headingDeg?: number
  rangeStatus?: RangeStatusSummary | null
  history: Array<{ time: string; altitude_m: number; speed_kmh: number }>
}>()

const altitude = computed(() => {
  if (props.simulated && Number.isFinite(props.altitudeM)) {
    return { label: '仿真海拔', value: props.altitudeM, current: true }
  }
  if (props.fixFresh && props.altitudeSource !== 'unknown' && Number.isFinite(props.altitudeM)) {
    return { label: props.altitudeSource === 'terrain' ? '地形估算' : props.altitudeSource === 'roadbook' ? '路书估算' : '当前海拔', value: props.altitudeM, current: true }
  }
  if (props.lastMeasuredAltitudeM != null && Number.isFinite(props.lastMeasuredAltitudeM)) {
    return { label: '上次实测', value: props.lastMeasuredAltitudeM, current: false }
  }
  return { label: props.fixFresh ? '未提供海拔' : '等待定位', value: null, current: false }
})

const compassInfo = computed(() => {
  const raw = Number(props.headingDeg ?? 0)
  const deg = ((Number.isFinite(raw) ? raw : 0) % 360 + 360) % 360
  const dirs = ['北', '东北', '东', '东南', '南', '西南', '西', '西北']
  const dir = dirs[Math.round(deg / 45) % 8]
  return { dir, deg: Math.round(deg) }
})

const hypoxiaAlert = computed(() => {
  if (props.altitudeM >= 4500) return { text: '极高海拔', cls: 'danger', hasAlert: true }
  if (props.altitudeM >= 3600) return { text: '高海拔区', cls: 'warn', hasAlert: true }
  if (props.altitudeM >= 3000) return { text: '高原段', cls: 'mild', hasAlert: false }
  return null
})

const showRangePill = computed(() => {
  const rs = props.rangeStatus
  if (!rs || !rs.configured) return null
  const km = Math.round(rs.live_remaining_range_km)
  if (km <= 0) return null
  return {
    km,
    isAlert: rs.is_alert,
    tip: rs.low_range_warning || '动态剩余续航里程',
  }
})

const chartPath = computed(() => {
  const pts = props.history
  if (!pts || pts.length < 2) return { line: '', area: '' }
  const w = 400
  const h = 48
  const alts = pts.map((p) => p.altitude_m)
  const minA = Math.min(...alts) - 100
  const maxA = Math.max(...alts) + 100
  const span = Math.max(180, maxA - minA)

  const coords = pts.map((p, idx) => {
    const x = (idx / (pts.length - 1)) * w
    const y = h - ((p.altitude_m - minA) / span) * (h - 10) - 4
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })
  const line = `M ${coords.join(' L ')}`
  const area = `${line} L ${w},${h} L 0,${h} Z`
  return { line, area }
})

const formattedDriving = computed(() => {
  const m = Math.round(props.drivingMin)
  if (m <= 0) return ''
  const h = Math.floor(m / 60)
  const rem = m % 60
  return h > 0 ? `${h}h${rem}m` : `${rem}m`
})
</script>

<template>
  <div class="telemetry-card tabular-nums">
    <div class="hud-gauges">
      <!-- 1. 车速：第一视觉巨字 -->
      <div class="gauge-col speed-col">
        <span class="g-label">实时车速</span>
        <div class="g-big">
          {{ fixFresh ? Math.round(speedKmh) : '--' }}<span class="g-unit">km/h</span>
        </div>
      </div>

      <div class="g-divider"></div>

      <!-- 2. 海拔：高原核心巨字 -->
      <div class="gauge-col">
        <div class="g-label-row">
          <span class="g-label">{{ altitude.label }}</span>
          <span v-if="altitude.current && hypoxiaAlert" class="hypoxia-tag" :class="hypoxiaAlert.cls">
            <HudIcon v-if="hypoxiaAlert.hasAlert" name="alert" :size="12" />
            <span>{{ hypoxiaAlert.text }}</span>
          </span>
          <span v-if="altitude.current && climb30m > 40" class="climb-tag">↑{{ Math.round(climb30m) }}m</span>
        </div>
        <div class="g-big cyan">
          {{ altitude.value == null ? '--' : Math.round(altitude.value).toLocaleString() }}<span class="g-unit">m</span>
        </div>
      </div>

      <div class="g-divider"></div>

      <!-- 3. 距终点 / 自由巡航航向 + 续航/疲劳提示 -->
      <div class="gauge-col dest-col">
        <div class="g-label-row">
          <span class="g-label">{{ temporary ? '临时前往 · 航向' : cruiseMode ? '自由巡航 · 航向' : `距${destinationName || '终点'}` }}</span>
          <span
            v-if="formattedDriving"
            class="drive-tag"
            :class="{ fatigue: drivingMin >= 90 }"
          >
            <HudIcon v-if="drivingMin >= 90" name="alert" :size="11" />
            <span>已驾 {{ formattedDriving }}</span>
          </span>
        </div>
        <div v-if="!fixFresh" class="g-mid">--</div>
        <div v-else-if="cruiseMode" class="g-mid cruise-heading">
          {{ compassInfo.dir }}<span class="g-unit-sm">{{ compassInfo.deg }}°</span>
        </div>
        <div v-else-if="distToLhasaKm == null" class="g-mid">--</div>
        <div v-else class="g-mid">
          {{ Math.round(distToLhasaKm) }}<span class="g-unit-sm">km</span>
        </div>
        <span
          v-if="showRangePill"
          class="range-tag"
          :class="{ alert: showRangePill.isAlert }"
          :title="showRangePill.tip"
        >
          <HudIcon :name="showRangePill.isAlert ? 'alert' : 'fuel'" :size="12" />
          <span>续航 {{ showRangePill.km }}km</span>
        </span>
      </div>
    </div>

    <!-- 底层微光海拔趋势线 -->
    <svg v-if="chartPath.line" viewBox="0 0 400 48" class="alt-chart-bg" preserveAspectRatio="none">
      <defs>
        <linearGradient id="altAreaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#2dd4bf" stop-opacity="0.24" />
          <stop offset="100%" stop-color="#2dd4bf" stop-opacity="0.0" />
        </linearGradient>
      </defs>
      <path :d="chartPath.area" fill="url(#altAreaGrad)" />
      <path :d="chartPath.line" fill="none" stroke="#2dd4bf" stroke-opacity="0.5" stroke-width="2" />
    </svg>
  </div>
</template>

<style scoped>
.telemetry-card {
  position: relative;
  overflow: hidden;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 18px;
  padding: 18px 24px 20px;
  flex: 0.92;
  min-height: 136px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.hud-gauges {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: 1fr auto 1.25fr auto 1.05fr;
  align-items: center;
  gap: 20px;
}

.gauge-col {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.dest-col {
  align-items: flex-end;
  text-align: right;
}

.g-divider {
  width: 1px;
  height: 58px;
  background: var(--border-subtle);
}

.g-label-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.dest-col .g-label-row {
  justify-content: flex-end;
}

.g-label {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-secondary);
  letter-spacing: 0.5px;
}

.g-big {
  font-size: 58px;
  font-weight: 900;
  line-height: 1.02;
  color: #f8fafc;
  letter-spacing: -1.8px;
  white-space: nowrap;
}

.g-big.cyan {
  color: #e2f8f5;
}

.g-unit {
  font-size: 17px;
  font-weight: 700;
  color: var(--text-secondary);
  margin-left: 5px;
  letter-spacing: 0;
}

.g-big.cyan .g-unit {
  color: var(--accent-cyan);
}

.g-mid {
  font-size: 42px;
  font-weight: 800;
  line-height: 1.08;
  color: #f1f5f9;
  letter-spacing: -1px;
  white-space: nowrap;
}

.cruise-heading {
  color: #99f6e4;
}

.g-unit-sm {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-secondary);
  margin-left: 4px;
}

.climb-tag {
  font-size: 12px;
  font-weight: 800;
  color: var(--accent-blue);
}

.hypoxia-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 800;
  padding: 2px 9px;
  border-radius: 99px;
}

.hypoxia-tag.mild {
  background: rgba(56, 189, 248, 0.14);
  color: #7dd3fc;
}

.hypoxia-tag.warn {
  background: rgba(251, 191, 36, 0.18);
  color: var(--accent-amber);
}

.hypoxia-tag.danger {
  background: rgba(248, 113, 113, 0.24);
  color: #fecaca;
}

.drive-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 700;
  color: #94a3b8;
}

.drive-tag.fatigue {
  color: #fde68a;
  background: rgba(245, 158, 11, 0.18);
  padding: 2px 8px;
  border-radius: 99px;
}

.range-tag {
  margin-top: 3px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 99px;
  background: rgba(34, 211, 238, 0.14);
  color: #67e8f9;
  font-weight: 700;
}

.range-tag.alert {
  background: rgba(248, 113, 113, 0.24);
  color: #fecaca;
  border: 1px solid rgba(248, 113, 113, 0.55);
}

.alt-chart-bg {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  width: 100%;
  height: 44px;
  pointer-events: none;
  z-index: 0;
}

/* ==================== 手机竖屏适配 ==================== */
@media (max-width: 620px) {
  .telemetry-card {
    padding: 13px 15px 15px;
    flex: none;
    min-height: 0;
    border-radius: 16px;
  }
  .hud-gauges {
    grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
    align-items: start;
    gap: 8px 12px;
  }
  .g-divider {
    display: none;
  }
  .g-label {
    font-size: 12px;
    letter-spacing: 0.2px;
  }
  .g-label-row {
    gap: 5px;
  }
  .g-big {
    font-size: clamp(30px, 9.6vw, 42px);
    letter-spacing: -1px;
  }
  .g-unit {
    font-size: 13px;
    margin-left: 3px;
  }
  .g-mid {
    font-size: clamp(24px, 7.4vw, 32px);
    letter-spacing: -0.5px;
  }
  .g-unit-sm {
    font-size: 13px;
    margin-left: 3px;
  }
  .dest-col {
    grid-column: 1 / -1;
    flex-direction: row;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 3px 10px;
    text-align: left;
    padding-top: 8px;
    border-top: 1px solid var(--border-subtle);
  }
  .dest-col .g-label-row {
    width: 100%;
    justify-content: flex-start;
  }
  .range-tag {
    margin-top: 0;
  }
  .hypoxia-tag,
  .drive-tag,
  .range-tag {
    font-size: 11px;
  }
  .alt-chart-bg {
    height: 34px;
  }
}
</style>
