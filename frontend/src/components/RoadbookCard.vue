<script setup lang="ts">
import { computed, ref } from 'vue'
import HudIcon, { stripEmoji } from './HudIcon.vue'
import type { DaylightWindowSummary, MilestoneItem } from '../composables/useTrailMateWs'

const props = defineProps<{
  sectionName: string
  ahead: MilestoneItem[]
  nearestGas: any
  nearestCharger?: any
  nearestHospital: any
  weatherBrief?: string
  offRoute?: boolean
  offRouteHint?: string
  noPhotoZone?: boolean
  daylightWindow?: DaylightWindowSummary | null
  cruiseMode?: boolean
  temporary?: { name: string; direct_dist_km?: number } | null
  daily?: { today: { drives: number; km: number; seconds: number }; visits: number; simulated: boolean } | null
  address?: string
  nearby?: { name: string; direct_dist_km: number }[]
}>()

const showDetail = ref(false)

const primaryTarget = computed(() => props.ahead[0] || null)
const upcomingChain = computed(() => props.ahead.slice(0, 3))

function formatKm(val?: number | null): string {
  if (val === undefined || val === null || Number.isNaN(Number(val))) return '--'
  const n = Number(val)
  return n < 10 ? n.toFixed(1) : String(Math.round(n))
}

function shortPlaceName(name?: string): string {
  if (!name) return ''
  const clean = name.split('(')[0].split('（')[0].trim()
  if (clean.includes('/')) {
    const parts = clean.split('/').filter(Boolean)
    return parts[0].length >= 3 ? parts[0] : clean
  }
  return clean.length > 8 ? `${clean.slice(0, 7)}…` : clean
}

const activeRiskBadge = computed(() => {
  const risk = primaryTarget.value?.winter_ice_risk
  switch (risk) {
    case 'extreme':
      return { label: '极高危暗冰/长下坡', cls: 'extreme', icon: 'snowflake' as const }
    case 'high':
      return { label: '暗冰高风险', cls: 'high', icon: 'snowflake' as const }
    case 'medium':
      return { label: '留意结冰/横风', cls: 'medium', icon: 'alert' as const }
    default:
      return null
  }
})

const compactWeather = computed(() => {
  const raw = props.weatherBrief || ''
  if (!raw) return ''
  const condMatch = raw.match(/暴雪|大雪|中雪|小雪|雨夹雪|冻雨|暴雨|大雨|中雨|小雨|阵雨|浓雾|大雾|雾|霾|沙尘|大风|冰雹|多云|晴|阴/)
  const tempMatch = raw.match(/-?\d+(?:\.\d+)?\s*(?:°C|℃)/i)
  if (condMatch || tempMatch) {
    return [condMatch?.[0], tempMatch?.[0]?.replace(/\s+/g, '')].filter(Boolean).join(' ')
  }
  return stripEmoji(raw).slice(0, 10)
})

const isSnowWeather = computed(() => /雪|冻|冰/.test(compactWeather.value))

const compactDaylight = computed(() => {
  const dw = props.daylightWindow
  if (!dw) return null
  const sunset = dw.solar?.sunset_hhmm || ''
  if (dw.status === 'danger_night_pass') {
    return { text: `禁夜翻预警 · ${sunset}日落`, cls: 'danger', urgent: true, isWarn: true }
  }
  if (dw.status === 'caution_tight_lodging') {
    return { text: `${sunset}日落 · 赶夜路`, cls: 'warn', urgent: false, isWarn: true }
  }
  if (dw.status === 'golden_hour') {
    return { text: `${sunset}日落 · 黄金窗`, cls: 'golden', urgent: false, isWarn: false }
  }
  return sunset ? { text: `${sunset}日落`, cls: 'ok', urgent: false, isWarn: false } : null
})
</script>

<template>
  <div class="roadbook-card" @click="showDetail = !showDetail">
    <!-- 1. 顶栏：当前走廊路段 + 矢量气象与日落短签 -->
    <div class="rb-header">
      <div class="rb-title-group">
        <HudIcon name="navigation" :size="14" class="sec-icon" />
        <span class="section-title">{{ cruiseMode ? (temporary ? '临时目的地' : '自由巡航') : sectionName || '当前路段' }}</span>
        <span v-if="offRoute" class="offroute-badge" :title="offRouteHint || '偏离规划路线走廊'">
          <HudIcon name="compass" :size="12" />
          <span>偏航</span>
        </span>
        <span v-if="noPhotoZone" class="nophoto-badge" title="禁拍/检查站围栏内已静默停拍">
          <HudIcon name="shield" :size="12" />
          <span>禁拍区</span>
        </span>
        <span v-if="activeRiskBadge" class="risk-badge" :class="activeRiskBadge.cls">
          <HudIcon :name="activeRiskBadge.icon" :size="12" />
          <span>{{ activeRiskBadge.label }}</span>
        </span>
      </div>

      <div class="rb-env-pills tabular-nums">
        <span v-if="compactWeather" class="env-pill wx">
          <HudIcon :name="isSnowWeather ? 'snowflake' : 'cloud'" :size="13" />
          <span>{{ compactWeather }}</span>
        </span>
        <span
          v-if="compactDaylight && !compactDaylight.urgent"
          class="env-pill"
          :class="compactDaylight.cls"
        >
          <HudIcon :name="compactDaylight.isWarn ? 'alert' : 'sun-horizon'" :size="13" />
          <span>{{ compactDaylight.text }}</span>
        </span>
      </div>
    </div>

    <!-- 禁夜翻高危红条 -->
    <div v-if="compactDaylight?.urgent" class="urgent-banner tabular-nums">
      <HudIcon name="alert" :size="16" />
      <span>{{ stripEmoji(daylightWindow?.hud_badge) || compactDaylight.text }}</span>
    </div>

    <!-- 2. 主视觉：自由巡航态 / 高速路牌式超大字前方地标与距离（纵向居中舒展） -->
    <div v-if="cruiseMode" class="cruise-banner">
      <div class="cb-icon">
        <HudIcon name="compass" :size="26" />
      </div>
      <div class="cb-text">
        <strong>{{ temporary?.name || sectionName || '等待定位' }}</strong>
        <span v-if="temporary">{{ temporary.direct_dist_km == null ? '等待定位' : '直线约 ' + formatKm(temporary.direct_dist_km) + ' km' }} · 到达后恢复原行程</span>
        <span v-else-if="daily" class="daily-summary tabular-nums">
          {{ daily.simulated ? '仿真 · ' : '' }}今日 {{ daily.today.drives }} 段 · {{ daily.today.km.toFixed(1) }} km · {{ Math.floor(daily.today.seconds / 60) }} 分钟
        </span>
        <span v-else>{{ address && address !== sectionName ? address : '无固定目的地 · 自动记录沿途足迹' }}</span>
      </div>
    </div>
    <div v-else-if="primaryTarget" class="highway-sign">
      <div class="hs-left">
        <div class="hs-name">{{ primaryTarget.name }}</div>
        <div class="hs-meta tabular-nums">
          <span class="hs-alt">
            <HudIcon name="mountain" :size="13" />
            <span>海拔 {{ primaryTarget.altitude_m }}m</span>
          </span>
          <span v-if="!activeRiskBadge" class="hs-calm">路况平稳</span>
        </div>
      </div>

      <div class="hs-dist tabular-nums">
        {{ formatKm(primaryTarget.direct_dist_km) }}<small>km</small>
      </div>
    </div>

    <!-- 3. 图形化前方三站进度轴（利用中部空间直观呈现连续节点阶梯，零长句负担） -->
    <div v-if="!cruiseMode && upcomingChain.length > 1" class="waypoint-rail tabular-nums">
      <div
        v-for="(node, idx) in upcomingChain"
        :key="node.id"
        class="wp-step"
        :class="{ current: idx === 0 }"
      >
        <div class="wp-track">
          <span class="wp-dot"></span>
          <span v-if="idx < upcomingChain.length - 1" class="wp-line"></span>
        </div>
        <div class="wp-info">
          <span class="wp-title">{{ shortPlaceName(node.name) }}</span>
          <span class="wp-sub">{{ formatKm(node.direct_dist_km) }}km · {{ node.altitude_m }}m</span>
        </div>
      </div>
    </div>

    <!-- 4. 底栏：矢量图标补能距离 + 轻触详情开关 -->
    <div class="quick-strip tabular-nums">
      <div class="qs-pills">
        <span v-if="nearestGas" class="qs-chip gas">
          <HudIcon name="fuel" :size="14" />
          <span>加油 <b>{{ formatKm(nearestGas.direct_dist_km) }}km</b></span>
        </span>
        <span v-if="nearestCharger" class="qs-chip charger">
          <HudIcon name="zap" :size="14" />
          <span>充电 <b>{{ formatKm(nearestCharger.direct_dist_km) }}km</b></span>
        </span>
        <span
          v-if="nearestHospital && Number(nearestHospital.direct_dist_km) <= 60"
          class="qs-chip med"
        >
          <HudIcon name="hospital" :size="14" />
          <span>医疗 <b>{{ formatKm(nearestHospital.direct_dist_km) }}km</b></span>
        </span>
      </div>

      <button class="detail-toggle" type="button" @click.stop="showDetail = !showDetail">
        <span>{{ showDetail ? '收起' : '详情' }}</span>
        <HudIcon :name="showDetail ? 'chevron-up' : 'chevron-down'" :size="13" />
      </button>
    </div>

    <!-- 驻车/副驾轻触才展开的完整路书攻略、补能店名与天气详情 -->
    <div v-if="showDetail" class="expanded-details" @click.stop>
      <p v-if="primaryTarget?.driving_tips" class="ed-tips">
        <strong>行车提示：</strong>{{ primaryTarget.driving_tips }}
      </p>
      <div v-if="daylightWindow?.hud_badge" class="ed-line amber">
        {{ stripEmoji(daylightWindow.hud_badge) }}
      </div>
      <div v-if="daily && daily.visits > 1" class="ed-line">近 90 天在这附近停车 {{ daily.visits }} 次</div>
      <div v-if="daily && address && address !== sectionName" class="ed-line">{{ address }}</div>
      <div v-if="temporary" class="ed-line">当前位置 · {{ sectionName }}</div>
      <div v-if="nearby?.length || nearestGas || nearestCharger || nearestHospital" class="ed-line">周边地点 · 直线距离</div>
      <div v-for="place in nearby" :key="place.name" class="ed-line">{{ place.name }} · {{ formatKm(place.direct_dist_km) }} km</div>
      <div v-if="nearestGas || nearestCharger || nearestHospital" class="ed-supplies">
        <span v-if="nearestGas" class="sup-row">
          <HudIcon name="fuel" :size="13" />
          <span>{{ nearestGas.name }} ({{ nearestGas.direct_dist_km }}km)</span>
        </span>
        <span v-if="nearestCharger" class="sup-row">
          <HudIcon name="zap" :size="13" />
          <span>{{ nearestCharger.name }} ({{ nearestCharger.direct_dist_km }}km)</span>
        </span>
        <span v-if="nearestHospital" class="sup-row">
          <HudIcon name="hospital" :size="13" />
          <span>{{ nearestHospital.name }} ({{ nearestHospital.direct_dist_km }}km)</span>
        </span>
      </div>
      <div v-if="weatherBrief" class="ed-line wx">
        {{ stripEmoji(weatherBrief) }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.roadbook-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 18px;
  padding: 16px 22px;
  flex: 1.65;
  min-height: 230px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.roadbook-card:hover {
  border-color: rgba(45, 212, 191, 0.32);
}

.rb-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: nowrap;
}

.rb-title-group {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  overflow: hidden;
}

.sec-icon {
  color: var(--accent-cyan);
}

.section-title {
  font-size: 14.5px;
  font-weight: 800;
  color: var(--accent-cyan);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rb-env-pills {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-shrink: 0;
}

.env-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 700;
  padding: 3px 10px;
  border-radius: 99px;
  background: rgba(20, 28, 43, 0.9);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  white-space: nowrap;
}

.env-pill.wx {
  color: #bae6fd;
  border-color: rgba(56, 189, 248, 0.28);
}

.env-pill.golden,
.env-pill.warn {
  background: rgba(245, 158, 11, 0.16);
  color: #fde68a;
  border-color: rgba(251, 191, 36, 0.45);
}

.offroute-badge,
.nophoto-badge,
.risk-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 800;
  padding: 2px 9px;
  border-radius: 99px;
  white-space: nowrap;
}

.offroute-badge {
  background: rgba(251, 191, 36, 0.2);
  color: #fde68a;
  border: 1px solid rgba(251, 191, 36, 0.45);
}

.nophoto-badge {
  background: rgba(56, 189, 248, 0.16);
  color: #bae6fd;
  border: 1px solid rgba(56, 189, 248, 0.42);
}

.risk-badge.extreme {
  background: rgba(248, 113, 113, 0.24);
  color: #fecaca;
  border: 1px solid rgba(248, 113, 113, 0.52);
}

.risk-badge.high {
  background: rgba(251, 191, 36, 0.2);
  color: #fde68a;
}

.risk-badge.medium {
  background: rgba(56, 189, 248, 0.16);
  color: #7dd3fc;
}

.urgent-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 800;
  padding: 8px 13px;
  border-radius: 11px;
  background: rgba(239, 68, 68, 0.22);
  border: 1px solid rgba(248, 113, 113, 0.62);
  color: #fecaca;
}

/* 自由巡航无目的地态 */
.cruise-banner {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 16px;
  background: var(--bg-panel-elevated);
  border-radius: 15px;
  padding: 18px 22px;
  border-left: 4px solid #2dd4bf;
}

.cb-icon {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: rgba(45, 212, 191, 0.14);
  border: 1px solid rgba(45, 212, 191, 0.36);
  color: #5eead4;
}

.cb-text {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.cb-text strong, .cb-text span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cb-text strong {
  font-size: 22px;
  font-weight: 900;
  color: #f8fafc;
  letter-spacing: 0.2px;
}

.cb-text span {
  font-size: 13px;
  line-height: 1.5;
  color: #94a3b8;
}

.cb-text .daily-summary { color: #99e7d9; font-weight: 650; }

/* 高速绿牌/暗黑 HUD 核心区 */
.highway-sign {
  background: var(--bg-panel-elevated);
  border-radius: 15px;
  padding: 18px 22px;
  border-left: 4px solid var(--accent-cyan);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex: 1;
}

.hs-left {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}

.hs-name {
  font-size: 29px;
  font-weight: 900;
  line-height: 1.15;
  color: #f8fafc;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hs-meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

.hs-alt {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 15px;
  font-weight: 700;
  color: #94a3b8;
}

.hs-calm {
  font-size: 12px;
  font-weight: 700;
  color: #6ee7b7;
  background: rgba(52, 211, 153, 0.12);
  padding: 2px 9px;
  border-radius: 99px;
}

.hs-dist {
  font-size: 52px;
  font-weight: 900;
  line-height: 1;
  color: var(--accent-amber);
  white-space: nowrap;
  flex-shrink: 0;
  letter-spacing: -1.5px;
}

.hs-dist small {
  font-size: 17px;
  font-weight: 700;
  margin-left: 4px;
  color: #fcd34d;
  letter-spacing: 0;
}

/* 图形化前方三站连续进度轴 */
.waypoint-rail {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0;
  background: rgba(14, 20, 32, 0.68);
  border: 1px solid rgba(148, 163, 184, 0.12);
  border-radius: 12px;
  padding: 10px 14px;
}

.wp-step {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-right: 10px;
}

.wp-track {
  display: flex;
  align-items: center;
  width: 100%;
}

.wp-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #475569;
  border: 2px solid #0e131d;
  flex-shrink: 0;
}

.wp-step.current .wp-dot {
  width: 11px;
  height: 11px;
  background: var(--accent-cyan);
  box-shadow: 0 0 8px rgba(45, 212, 191, 0.65);
}

.wp-line {
  flex: 1;
  height: 2px;
  background: linear-gradient(90deg, rgba(45, 212, 191, 0.45), rgba(71, 85, 105, 0.35));
  margin-left: 6px;
}

.wp-info {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.wp-title {
  font-size: 13.5px;
  font-weight: 800;
  color: #cbd5e1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wp-step.current .wp-title {
  color: #f8fafc;
}

.wp-sub {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
}

.wp-step.current .wp-sub {
  color: #99f6e4;
}

.quick-strip {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.qs-pills {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.qs-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #94a3b8;
  background: rgba(20, 28, 43, 0.72);
  border: 1px solid var(--border-subtle);
  padding: 4px 11px;
  border-radius: 99px;
  white-space: nowrap;
}

.qs-chip b {
  color: #f1f5f9;
  font-weight: 800;
}

.qs-chip.gas {
  color: #fcd34d;
}

.qs-chip.charger {
  color: #7dd3fc;
}

.qs-chip.med {
  color: #fca5a5;
}

.detail-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: rgba(20, 28, 43, 0.75);
  border: 1px solid rgba(148, 163, 184, 0.24);
  color: #94a3b8;
  border-radius: 99px;
  padding: 4px 12px;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
}

.detail-toggle:hover {
  color: #f1f5f9;
  border-color: var(--accent-cyan);
}

.expanded-details {
  border-top: 1px solid var(--border-subtle);
  padding-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  font-size: 12.5px;
  line-height: 1.48;
  color: #cbd5e1;
  cursor: default;
}

.ed-tips strong {
  color: #99f6e4;
}

.ed-line.amber {
  color: #fde68a;
}

.ed-line.wx {
  color: #7dd3fc;
}

.ed-supplies {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  color: #cbd5e1;
}

.sup-row {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

/* ==================== 手机竖屏适配 ==================== */
@media (max-width: 620px) {
  .roadbook-card {
    padding: 12px 14px;
    flex: none;
    min-height: 0;
    gap: 10px;
    border-radius: 16px;
  }
  .rb-header {
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .rb-title-group {
    flex: 1 1 100%;
  }
  .rb-env-pills {
    flex-wrap: wrap;
    gap: 5px;
  }
  .env-pill {
    font-size: 11.5px;
    padding: 2px 8px;
  }
  .urgent-banner {
    font-size: 12.5px;
    padding: 7px 10px;
  }
  .highway-sign {
    padding: 13px 14px;
    gap: 10px;
  }
  .hs-name {
    font-size: 22px;
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    line-height: 1.22;
  }
  .hs-meta {
    gap: 7px;
    flex-wrap: wrap;
  }
  .hs-alt {
    font-size: 13px;
  }
  .hs-dist {
    font-size: 38px;
    letter-spacing: -1px;
  }
  .hs-dist small {
    font-size: 14px;
    margin-left: 2px;
  }
  .waypoint-rail {
    padding: 8px 10px;
    border-radius: 10px;
  }
  .wp-step {
    padding-right: 6px;
    gap: 4px;
  }
  .wp-title {
    font-size: 12.5px;
  }
  .wp-sub {
    font-size: 10.5px;
  }
  .quick-strip {
    flex-wrap: wrap;
    gap: 6px;
  }
  .qs-pills {
    gap: 6px;
  }
  .qs-chip {
    font-size: 12px;
    padding: 3px 9px;
  }
  .detail-toggle {
    padding: 5px 11px;
  }
  .cruise-banner {
    padding: 13px 14px;
    gap: 12px;
  }
  .cb-icon {
    width: 42px;
    height: 42px;
  }
  .cb-text strong {
    font-size: 17px;
  }
  .cb-text span {
    font-size: 12px;
  }
}
</style>
