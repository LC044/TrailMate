<script setup lang="ts">
import { usePhoneImu } from './composables/usePhoneImu'
import { computed, reactive, ref, watch } from 'vue'
import AvatarStage from './components/AvatarStage.vue'
import HudIcon from './components/HudIcon.vue'
import JourneyDashboard from './components/JourneyDashboard.vue'
import PreflightDrawer from './components/PreflightDrawer.vue'
import TelemetryHud from './components/TelemetryHud.vue'
import RoadbookCard from './components/RoadbookCard.vue'
import WindowSnap from './components/WindowSnap.vue'
import { useTrailMateWs } from './composables/useTrailMateWs'
import { useAccessGuard } from './composables/useAccessGuard'
import { useTabletGps } from './composables/useTabletGps'
import { useWakeLock } from './composables/useWakeLock'

const {
  connected,
  capabilities,
  trailMateStatus,
  aiSpeakingOrTail,
  avatarEmotion,
  networkTier,
  quietRemainingMin,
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
  mouthVowels,
  telemetry,
  preflight,
  voiceprint,
  wakeword,
  blackboard,
  parking,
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
  rangeStatus,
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
} = useTrailMateWs()

const imu = reactive(usePhoneImu(telemetry, sendImu))
useWakeLock()
const {
  gateVisible: authGateVisible,
  password: authPassword,
  error: authError,
  submitting: authSubmitting,
  submitPassword: submitAuthPassword,
} = useAccessGuard()
const { tabletGpsActive, tabletGpsNote, lastAccuracyM, toggleTabletGps } = useTabletGps(() => telemetry.gps_mode !== 'simulation')
const showPreflightDrawer = ref(false)
const drawerInitialTab = ref<'trip' | 'vocab' | 'models' | 'preflight'>('trip')
const showFullDashboard = ref(false)
const portraitTabs = [
  { id: 'companion', label: '旅伴', icon: 'sparkles' },
  { id: 'chat', label: '对话', icon: 'mic' },
  { id: 'trip', label: '行程', icon: 'compass' },
] as const
const portraitTab = ref<(typeof portraitTabs)[number]['id']>('companion')
watch(expressionPicker, request => {
  if (request && portraitTab.value === 'trip' && blackboard.cognitive_load !== 'high') portraitTab.value = 'companion'
})

watch(
  () => [tripProfile.trip_title, companionIdentity.assistant_name] as const,
  ([t, name]) => {
    if (typeof document !== 'undefined' && t) {
      document.title = `${name || '小豆'} · ${t}`
    }
  },
  { immediate: true },
)

function openSettingsDrawer(tab: 'trip' | 'vocab' | 'models' | 'preflight') {
  if (showPreflightDrawer.value && drawerInitialTab.value === tab) {
    showPreflightDrawer.value = false
    return
  }
  drawerInitialTab.value = tab
  showPreflightDrawer.value = true
}

const isCruiseMode = computed(() => tripProfile.route_mode === 'cruise' || !!routeContext.temporary_stop)
const dayTag = computed(() => tripProfile.route_mode === 'cruise'
  ? (tripProfile.driving_date?.slice(5) || '今日') : `D${blackboard.trip_day}`)
const routeLabel = computed(() => routeContext.temporary_stop ? `临时 → ${routeContext.temporary_stop.name}` : isCruiseMode.value ? '自由巡航' :
  tripProfile.overnight_stop ? `今日 → ${tripProfile.overnight_stop}` :
  `${tripProfile.origin_name} → ${tripProfile.destination_name}`)

const parkingLabel = computed(() => {
  if (parking.degraded) return '驻车同步暂缓'
  const label = parking.reason || parking.label || '驻车'
  if (parking.alarm_left) return `${label} · 还剩 ${Math.ceil(parking.alarm_left / 60)} 分钟`
  return parking.duration >= 60 ? `${label} · ${Math.floor(parking.duration / 60)} 分钟` : label
})

const signalIcon = computed(() => networkTier.value === 'L1' ? 'signal' :
  networkTier.value === 'L2' ? 'signal-weak' : 'offline')

const gpsReading = computed(() => {
  if (!connected.value) return null
  const { gps_source, gps_snr_db: snr, gps_accuracy_m: accuracy } = telemetry
  if (gps_source === 'phone_push' && accuracy && telemetry.gps_fix_fresh) {
    // 水平定位精度只保留在悬停提示里，状态栏不再常驻显示 ± 误差。
    return { detail: `水平定位精度 ±${Math.ceil(accuracy)}m`, level: 0 }
  }
  if (gps_source === 'usb_serial' && !tabletGpsActive.value && snr != null) {
    // 仅用于 HUD 的相对强弱分档，独立于网络和定位有效性。
    const level = snr >= 40 ? 3 : snr >= 30 ? 2 : 1
    return { label: '', detail: `最强至多四颗卫星平均信噪比 ${snr} dB`, level }
  }
  return null
})

const unifiedLinkBadge = computed(() => {
  if (!connected.value) {
    return { text: '重连中…', detail: '正在重连车载主机', cls: 'warn', icon: 'alert' as const }
  }
  const netStr =
    networkTier.value === 'L1' ? 'L1' : networkTier.value === 'L2' ? 'L2弱网' : 'L3离线'

  if (telemetry.gps_mode === 'simulation') {
    return { text: netStr + ' · 仿真', detail: '发车自检中可切换定位模式', cls: 'sim', icon: 'compass' as const }
  }
  if (telemetry.gps_source === 'waiting' && !tabletGpsActive.value) {
    return { text: netStr + ' · 等待定位', detail: tabletGpsNote.value || '点击开启本机定位', cls: 'warn', icon: 'satellite' as const }
  }
  if (tabletGpsActive.value) {
    const raw = tabletGpsNote.value || ''
    const isLocked = lastAccuracyM.value !== null && telemetry.gps_source === 'phone_push' && telemetry.gps_fix_fresh
    return {
      text: isLocked ? `${netStr} · GPS` : `${netStr} · 搜星中`,
      detail: raw || (isLocked ? '手机定位在线' : '等待定位更新'),
      cls: isLocked ? 'live' : 'warn',
      icon: 'satellite' as const,
    }
  }
  if (telemetry.gps_source === 'phone_push') {
    const stale = telemetry.phone_push_age_sec > 60 || telemetry.gps_fix_fresh === false
    return {
      text: stale ? `${netStr} · GPS断流` : `${netStr} · GPS`,
      detail: stale ? '外部GPS未及时更新' : '手机/平板真GPS在线',
      cls: stale ? 'warn' : 'live',
      icon: stale ? ('alert' as const) : ('satellite' as const),
    }
  }
  if (telemetry.gps_source === 'usb_serial') {
    return {
      text: `${netStr} · 北斗`,
      detail: telemetry.gps_fix_fresh ? 'USB 北斗/GPS 已定位' : 'USB 北斗/GPS 等待定位',
      cls: telemetry.gps_fix_fresh ? 'live' : 'warn',
      icon: 'satellite' as const,
    }
  }
  const errHint = tabletGpsNote.value && !tabletGpsNote.value.startsWith('已关闭')
  return {
    text: errHint ? `${netStr} · 提示` : `${netStr} · 仿真`,
    detail: tabletGpsNote.value || '当前为仿真定位，点击开启本机GPS',
    cls: errHint ? 'warn' : 'sim',
    icon: 'compass' as const,
  }
})

const linkTitle = computed(() =>
  [unifiedLinkBadge.value.text, unifiedLinkBadge.value.detail, gpsReading.value?.detail, imu.preview ? '体感预演' : imu.note].filter(Boolean).join(' · ')
)

const preflightBadge = computed(() => {
  const pf = preflight.value
  if (!pf) return { hasGap: false, title: '旅程规划、模型路由与发车自检', cls: 'pending' }
  if (pf.all_ready) {
    return {
      hasGap: false,
      title: `系统自检全绿 (${pf.ready_count}/${pf.total_count})`,
      cls: 'ready',
    }
  }
  return {
    hasGap: true,
    title: `自检有待配项 (${pf.ready_count}/${pf.total_count})，点击查看`,
    cls: 'gaps',
  }
})

async function toggleQuiet() {
  ensureAudioContext()
  const target = quietRemainingMin.value > 0 ? 0 : 30
  await fetch('/api/quiet', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ minutes: target }),
  }).catch(() => {})
}
</script>

<template>
  <!-- 独立全屏《全景旅途数据与足迹看板》界面 -->
  <JourneyDashboard
    v-if="showFullDashboard"
    @close="showFullDashboard = false"
    @trip-switched="refreshMemoryOverview"
  />

  <main v-else class="cockpit-grid" :class="{ resting: parking.pose === 'rest' }"
    :data-tab="portraitTab" @pointerdown="ensureAudioContext">
    <!-- 左屏 44%: 纯净数字人舞台 + 底部语音对讲坞 (支持独立滚动，绝不裁切) -->
    <AvatarStage
      :task-trip-id="tripProfile.trip_id" :task-connected="connected"
      :class="{ immersive: portraitTab === 'companion' }"
      :camera-status="connected ? capabilities.camera_status : null"
      :available-slots="blackboard.available_cameras"
      :parking-pose="parking.pose"
      :drive-motion="connected && telemetry.gps_fix_fresh ? telemetry.drive_motion : null"
      :avatar-model-id="avatarModelId"
      :allow-attention="blackboard.cognitive_load === 'low' && quietRemainingMin <= 0 && !showFullDashboard && !showPreflightDrawer"
      :cruising="connected && telemetry.speed_kmh >= 15 && telemetry.speed_kmh < 95"
      :high-cognitive-load="blackboard.cognitive_load === 'high'"
      :personality-preset="personalityPreset"
      :mao-expression="companionIdentity.mao_expression"
      :expression-picker="expressionPicker"
      :expression-id="companionIdentity.expression"
      :expression-label="companionIdentity.expression_label"
      :expression-active="avatarEmotion !== 'warn' && blackboard.cognitive_load !== 'high' && !mossTakeoverActive"
      :emotion="avatarEmotion === 'warn' || avatarEmotion === 'care' || blackboard.cognitive_load === 'high' || mossTakeoverActive
        ? avatarEmotion : companionIdentity.expression_emotion || avatarEmotion"
      :status="trailMateStatus"
      :ai-speaking-or-tail="aiSpeakingOrTail"
      :persona-stance="blackboard.persona_stance"
      :trip-day="blackboard.trip_day"
      :mouth-open="mouthOpen"
      :mouth-vowels="mouthVowels"
      :voice-preset="voicePreset"
      :auto-moss-hazard="autoMossHazard"
      :moss-takeover-active="mossTakeoverActive"
      :pending-gesture="pendingGesture"
      :tool-action-badge="toolActionBadge"
      :subtitle="subtitle"
      :user-transcript="userTranscript"
      :recall-badge="recallBadge"
      :voiceprint="voiceprint"
      :wakeword="wakeword"
      :assistant-name="companionIdentity.assistant_name"
      @speech-onset="notifySpeechOnset"
      @speech-active="setSpeechActive"
      @soft-duck="setAudioDucked"
      @hold-speech="holdSpeech"
      @quiet-listener="setQuietListener"
      @send="(txt, photo, slots) => sendUserText(txt, photo, slots)"
      @interrupt="sendInterrupt"
      @open-vocab="openSettingsDrawer('vocab')"
    />

    <!-- 右屏 56%: 极简三卡片领航仪表 (海拔车速 / 前方路书 / 旅途手账) -->
    <section class="hud-pane">
      <header class="top-bar">
        <div class="status-left">
          <button
            class="day-pill"
            :aria-label="`旅程 ${dayTag} · ${routeLabel}`"
            :title="`${dayTag} · ${routeLabel}，点击管理旅程`"
            @click="openSettingsDrawer('trip')"
          >
            <HudIcon name="waypoint" :size="18" />
            <strong>{{ dayTag }}</strong>
            <span>{{ routeLabel }}</span>
          </button>
          <span v-if="blackboard.cognitive_load === 'high'" class="hazard-pill">
            <HudIcon name="alert" :size="16" />弯道静默
          </span>
          <span v-if="parking.degraded || parking.phase !== 'driving'" class="parking-pill"
            :class="{ warn: parking.degraded }" role="img" :title="parkingLabel" :aria-label="parkingLabel">
            <HudIcon :name="parking.degraded ? 'alert' : parking.alarm_left ? 'bell' : 'parking'" :size="18" />
            <template v-if="parking.degraded">驻车同步暂缓</template>
            <template v-else-if="parking.alarm_left">{{ Math.ceil(parking.alarm_left / 60) }}分</template>
            <template v-else-if="parking.duration >= 60">{{ Math.floor(parking.duration / 60) }}分</template>
          </span>
          <button
            class="hud-action link-pill"
            :class="unifiedLinkBadge.cls"
            :title="linkTitle"
            :aria-label="`${linkTitle}，切换本机定位`"
            @click="telemetry.gps_mode === 'simulation' ? openSettingsDrawer('preflight') : toggleTabletGps()"
          >
            <HudIcon v-if="connected" :name="signalIcon" :size="18" :class="{ weak: networkTier !== 'L1' }" />
            <HudIcon :name="unifiedLinkBadge.icon" :size="18" />
            <svg v-if="gpsReading?.level" class="gps-waves" viewBox="0 0 16 20" aria-hidden="true"
              fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
              :class="{ weak: gpsReading.level === 1 }">
              <path d="M2 7q3 3 0 6" />
              <path d="M6 5q5 5 0 10" :opacity="gpsReading.level >= 2 ? 1 : 0.25" />
              <path d="M10 3q7 7 0 14" :opacity="gpsReading.level >= 3 ? 1 : 0.25" />
            </svg>
            <i v-if="imu.active || imu.preview" class="imu-state" :class="{ ready: imu.ready }">{{ imu.preview ? '预演' : 'IMU' }}</i>
            <span v-if="!connected">重连中</span>
            <span v-else-if="telemetry.simulated">仿真</span>
            <span v-else-if="!telemetry.gps_fix_fresh">等待定位</span>
            <span v-else-if="telemetry.gps_mode === 'auto'">自动</span>
          </button>
        </div>

        <div class="status-right">
          <button v-if="trailMateStatus === 'speaking'" class="hud-action danger" title="打断" aria-label="打断" @click="sendInterrupt">
            <HudIcon name="stop" :size="21" />
          </button>
          <WindowSnap
            :imu="imu"
            :key="tripProfile.trip_id"
            :trip-id="tripProfile.trip_id"
            :snapshot="latestSnapshot"
            :trip-day="blackboard.trip_day"
            :daily="tripProfile.route_mode === 'cruise'"
            :capsules="capsules"
            :chronicles="chronicles"
            :companion-memories="companionMemories"
            :timeline-events="timelineEvents"
            :custom-triggers="customTriggers"
            :scenarios="scenarios"
            :can-simulate="telemetry.gps_mode !== 'real'"
            :current-scenario="telemetry.scenario_name"
            :forced-tier="telemetry.forced_network_tier"
            @snap-ask="(slots) => { notifySpeechOnset(); sendUserText('帮我拍张照看看现在窗外是什么风景和路况！', true, slots) }"
            @refresh-memory="refreshMemoryOverview"
          />
          <button
            class="hud-action" aria-label="看板"
            title="打开全屏旅途足迹、海拔剖面、事件检索与延时摄影看板"
            @click="showFullDashboard = true"
          >
            <HudIcon name="dashboard" :size="20" />
          </button>
          <button
            class="hud-action"
            :aria-pressed="quietRemainingMin > 0"
            :aria-label="quietRemainingMin > 0 ? `静音剩余 ${quietRemainingMin} 分钟` : '静音'"
            :class="{ active: quietRemainingMin > 0 }"
            title="开启或关闭30分钟免打扰静音"
            @click="toggleQuiet"
          >
            <HudIcon :name="quietRemainingMin > 0 ? 'volume-x' : 'volume'" :size="20" />
            <span v-if="quietRemainingMin > 0" class="hud-counter">{{ quietRemainingMin }}m</span>
          </button>
          <button
            class="hud-action"
            :aria-label="`设置，${preflightBadge.title}`"
            :aria-expanded="showPreflightDrawer"
            :class="preflightBadge.cls"
            :title="`设置 · ${preflightBadge.title}`"
            @click="showPreflightDrawer = !showPreflightDrawer"
          >
            <HudIcon name="settings" :size="20" />
            <i v-if="preflightBadge.hasGap" class="gap-dot"></i>
          </button>
        </div>
      </header>

      <PreflightDrawer
        v-if="showPreflightDrawer"
        :key="drawerInitialTab"
        :report="preflight"
        :gps-mode="telemetry.gps_mode"
        :initial-tab="drawerInitialTab"
        @close="showPreflightDrawer = false"
        :temporary-name="routeContext.temporary_stop?.name"
        @trip-updated="refreshMemoryOverview"
      />

      <!-- 极简双卡片领航仪表（海拔车速 / 前方路书；手账与抓拍收进顶栏小按钮） -->
      <div class="cards-stack">
        <TelemetryHud
          :fix-fresh="telemetry.gps_fix_fresh === true"
          :simulated="telemetry.simulated"
          :last-measured-altitude-m="telemetry.last_measured_altitude_m"
          :altitude-m="telemetry.altitude_m"
          :altitude-source="telemetry.altitude_source"
          :climb30m="climb30m"
          :speed-kmh="telemetry.speed_kmh"
          :driving-min="telemetry.continuous_driving_min"
          :dist-to-lhasa-km="routeContext.dist_to_lhasa_km"
          :destination-name="tripProfile.destination_name"
          :cruise-mode="isCruiseMode"
          :temporary="!!routeContext.temporary_stop"
          :heading-deg="telemetry.heading_deg"
          :range-status="rangeStatus"
          :history="altitudeHistory"
        />

        <RoadbookCard
          :cruise-mode="isCruiseMode"
          :section-name="routeContext.current_section"
          :ahead="routeContext.ahead"
          :nearest-gas="routeContext.nearest_gas"
          :nearest-charger="routeContext.nearest_charger"
          :nearest-hospital="routeContext.nearest_hospital"
          :weather-brief="[routeContext.local_weather, blackboard.prefetched_brief].filter(Boolean).join(' · ')"
          :temporary="routeContext.temporary_stop"
          :daily="parking.daily"
          :address="routeContext.current_address"
          :nearby="[routeContext.nearest_parking, routeContext.nearest_meal, routeContext.nearest_service, routeContext.nearest_scenic, routeContext.nearest_viewpoint].filter(Boolean)"
          :off-route="routeContext.off_route"
          :off-route-hint="routeContext.off_route_hint"
          :no-photo-zone="routeContext.no_photo_zone"
          :daylight-window="routeContext.daylight_window"
        />
      </div>
    </section>
    <nav class="portrait-nav" aria-label="座舱导航">
      <button v-for="tab in portraitTabs" :key="tab.id" type="button"
        :aria-current="portraitTab === tab.id ? 'page' : undefined"
        @click="portraitTab = tab.id">
        <HudIcon :name="tab.icon" :size="20" />
        {{ tab.label }}
      </button>
    </nav>
  </main>

  <!-- 公网访问密码闸门：仅当服务端配置 ACCESS_PASSWORD 时出现，输入密码即可进入 -->
  <div v-if="authGateVisible" class="access-gate">
    <form class="access-card" autocomplete="on" @submit.prevent="submitAuthPassword">
      <img class="access-brand" src="/brand/trailmate-horizontal.svg" alt="TrailMate" width="160" height="25" />
      <h1>小周 · 副驾登录</h1>
      <p class="access-sub">请输入访问密码进入车载旅伴控制台</p>
      <input
        v-model="authPassword"
        class="access-input"
        type="password"
        name="password"
        placeholder="访问密码"
        autocomplete="current-password"
        autofocus
        :disabled="authSubmitting"
      />
      <p v-if="authError" class="access-err">{{ authError }}</p>
      <button class="access-btn" type="submit" :disabled="authSubmitting">
        {{ authSubmitting ? '验证中…' : '进入' }}
      </button>
      <div class="access-foot">会话默认 7 天有效 · 仅限本人设备使用</div>
    </form>
  </div>
</template>

<style scoped>
.cockpit-grid.resting { filter: brightness(.32); }
.cockpit-grid.resting:focus-within, .cockpit-grid.resting:hover { filter: brightness(.68); }
.cockpit-grid {
  display: grid;
  grid-template-columns: 44fr 56fr;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  background: var(--bg-obsidian);
  overflow: hidden;
}

.hud-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 14px 18px;
  gap: 12px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

.cards-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
  min-height: 0;
}

.top-bar, .status-left, .status-right, .day-pill, .parking-pill, .hazard-pill {
  display: flex;
  align-items: center;
  white-space: nowrap;
}

.top-bar {
  flex: none;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.status-left {
  flex: 1 1 190px;
  min-width: 0;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.status-right {
  margin-left: auto;
  border-left: 1px solid var(--border-subtle);
  padding-left: 6px;
}

.day-pill {
  flex: 1 0 60px;
  min-width: 0;
  gap: 7px;
  height: 44px;
  color: #fde68a;
  background: transparent;
  border: none;
  font-size: 14px;
  cursor: pointer;
}

.day-pill span {
  overflow: hidden;
  text-overflow: ellipsis;
  color: #e2e8f0;
  font-weight: 600;
}

.day-pill:hover span { color: #fde68a; }

.link-pill, .parking-pill, .hazard-pill {
  width: auto;
  gap: 4px;
  font-size: 13px;
  font-weight: 700;
}

.imu-state { color: #fbbf24; font: 600 10px/1 system-ui; }
.imu-state.ready { color: #5eead4; }
.link-pill { padding: 0 5px; }
.gps-waves { width: 16px; height: 20px; margin-left: -6px; }
.link-pill.live, .parking-pill { color: #5eead4; }
.weak, .warn { color: #fcd34d; }
.hazard-pill, .danger {
  background: rgba(248, 113, 113, 0.18);
  color: #fecaca;
}
.hazard-pill { padding: 5px 8px; border-radius: 12px; }

.gap-dot {
  position: absolute;
  top: 6px;
  right: 6px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #fbbf24;
}

@media (max-width: 460px) {
  .top-bar, .status-left { gap: 4px; }
  .status-left { flex-basis: 98px; }
  .status-left:has(.parking-pill, .hazard-pill, .link-pill span) { flex-basis: 155px; }
  .day-pill { flex-basis: 40px; }
  .day-pill span { display: none; }
  .status-right { padding-left: 0; }
}

.portrait-nav { display: none; }

@media (max-width: 860px) and (orientation: landscape) {
  .cockpit-grid {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    overflow-y: auto;
    overflow-x: hidden;
    overscroll-behavior-y: contain;
    -webkit-overflow-scrolling: touch;
  }
  .cockpit-grid > :first-child {
    flex: 0 0 auto;
    height: auto;
    min-height: 0;
    width: 100%;
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }
  .hud-pane {
    flex: 0 0 auto;
    height: auto;
    min-height: 0;
    overflow-y: visible;
    padding: 12px 14px calc(18px + env(safe-area-inset-bottom));
    gap: 10px;
  }
  .cards-stack {
    flex: 0 0 auto;
    min-height: 0;
    gap: 10px;
  }
}

@media (orientation: portrait) {
  .cockpit-grid {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr) auto;
    padding-top: env(safe-area-inset-top);
  }
  .cockpit-grid[data-tab="trip"] > .avatar-pane,
  .cockpit-grid:not([data-tab="trip"]) > .hud-pane { display: none; }
  .hud-pane { padding: 10px 12px 18px; gap: 10px; }
  .cards-stack { flex: none; gap: 10px; }
  .portrait-nav {
    display: flex;
    gap: 6px;
    padding: 6px 12px calc(6px + env(safe-area-inset-bottom));
    border-top: 1px solid var(--border-subtle);
    background: var(--bg-obsidian);
  }
  .portrait-nav button {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 7px;
    min-height: 46px;
    border: 0;
    border-radius: 14px;
    background: transparent;
    color: var(--text-secondary);
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
  }
  .portrait-nav button[aria-current] {
    color: #5eead4;
    background: rgba(45, 212, 191, .12);
  }
}

/* 公网访问密码闸门 (OLED 暗黑防眩光) */
.access-gate {
  position: fixed;
  inset: 0;
  z-index: 9999;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: #090a0f;
}
.access-card {
  width: min(92vw, 380px);
  padding: 30px 26px 24px;
  border-radius: 22px;
  background: #11131b;
  border: 1px solid #232838;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
  color: #f2f5fa;
}
.access-brand {
  display: block;
  margin-bottom: 18px;
}
.access-card h1 {
  margin: 0 0 4px;
  font-size: 22px;
  font-weight: 650;
  color: #f2f5fa;
}
.access-sub {
  margin: 0 0 20px;
  font-size: 13px;
  color: #8a94ab;
}
.access-input {
  width: 100%;
  box-sizing: border-box;
  padding: 13px 14px;
  border-radius: 12px;
  border: 1px solid #2a3044;
  background: #0b0d14;
  color: #f2f5fa;
  font-size: 16px;
  outline: none;
}
.access-input:focus {
  border-color: #3d7bff;
  box-shadow: 0 0 0 3px rgba(61, 123, 255, 0.22);
}
.access-err {
  margin: 12px 0 0;
  padding: 9px 12px;
  border-radius: 10px;
  background: rgba(248, 113, 113, 0.14);
  border: 1px solid rgba(248, 113, 113, 0.4);
  color: #fca5a5;
  font-size: 13px;
}
.access-btn {
  width: 100%;
  margin-top: 18px;
  padding: 13px 14px;
  border: 0;
  border-radius: 12px;
  background: #3d7bff;
  color: #ffffff;
  font-size: 15px;
  font-weight: 650;
  cursor: pointer;
}
.access-btn:disabled {
  opacity: 0.65;
  cursor: default;
}
.access-foot {
  margin-top: 16px;
  text-align: center;
  font-size: 12px;
  color: #5b647a;
}
</style>
