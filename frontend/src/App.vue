<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AvatarStage from './components/AvatarStage.vue'
import HudIcon from './components/HudIcon.vue'
import JourneyDashboard from './components/JourneyDashboard.vue'
import PreflightDrawer from './components/PreflightDrawer.vue'
import TelemetryHud from './components/TelemetryHud.vue'
import RoadbookCard from './components/RoadbookCard.vue'
import WindowSnap from './components/WindowSnap.vue'
import { useCopilotWs } from './composables/useCopilotWs'
import { useAccessGuard } from './composables/useAccessGuard'
import { useTabletGps } from './composables/useTabletGps'
import { useWakeLock } from './composables/useWakeLock'

const {
  connected,
  copilotStatus,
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
  notifySpeechOnset,
  sendUserText,
  sendInterrupt,
  refreshMemoryOverview,
} = useCopilotWs()

useWakeLock()
const {
  gateVisible: authGateVisible,
  password: authPassword,
  error: authError,
  submitting: authSubmitting,
  submitPassword: submitAuthPassword,
} = useAccessGuard()
const { tabletGpsActive, tabletGpsNote, toggleTabletGps } = useTabletGps()
const showPreflightDrawer = ref(false)
const drawerInitialTab = ref<'trip' | 'vocab' | 'models' | 'preflight'>('trip')
const showFullDashboard = ref(false)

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

// 将网络档位与GPS状态合并为单个极简胶囊（详细精度放在悬停提示，拒绝顶栏换行）
const unifiedLinkBadge = computed(() => {
  if (!connected.value) {
    return { text: '重连中…', detail: '正在重连车载主机', cls: 'warn', icon: 'alert' as const }
  }
  const netStr =
    networkTier.value === 'L1' ? 'L1' : networkTier.value === 'L2' ? 'L2弱网' : 'L3离线'

  if (tabletGpsActive.value) {
    const raw = tabletGpsNote.value || ''
    const isLocked = raw.startsWith('真GPS')
    return {
      text: isLocked ? `${netStr} · GPS` : `${netStr} · 搜星中`,
      detail: raw || '本机北斗/GPS采集中',
      cls: 'live',
      icon: 'satellite' as const,
    }
  }
  if (telemetry.gps_source === 'phone_push') {
    const stale = telemetry.phone_push_age_sec > 60
    return {
      text: stale ? `${netStr} · GPS断流` : `${netStr} · GPS`,
      detail: stale ? '外部GPS超过60秒未更新' : '手机/平板真GPS在线',
      cls: stale ? 'warn' : 'live',
      icon: stale ? ('alert' as const) : ('satellite' as const),
    }
  }
  if (telemetry.gps_source === 'usb_serial') {
    return {
      text: `${netStr} · 北斗`,
      detail: 'USB串口北斗在线',
      cls: 'live',
      icon: 'satellite' as const,
    }
  }
  const errHint = tabletGpsNote.value && !tabletGpsNote.value.startsWith('已关闭')
  return {
    text: errHint ? `${netStr} · 提示` : `${netStr} · 仿真`,
    detail: tabletGpsNote.value || '当前为仿真定位，点击开启本机GPS',
    cls: 'sim',
    icon: 'compass' as const,
  }
})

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

const isCruiseMode = computed(() => tripProfile.route_mode === 'cruise')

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

  <main v-else class="cockpit-grid" :class="{ resting: parking.pose === 'rest' }" @pointerdown="ensureAudioContext">
    <!-- 左屏 44%: 纯净数字人舞台 + 底部语音对讲坞 (支持独立滚动，绝不裁切) -->
    <AvatarStage
      :parking-pose="parking.pose"
      :avatar-model-id="avatarModelId"
      :personality-preset="personalityPreset"
      :expression-id="companionIdentity.expression"
      :expression-label="companionIdentity.expression_label"
      :expression-active="avatarEmotion !== 'warn' && blackboard.cognitive_load !== 'high' && !mossTakeoverActive"
      :emotion="avatarEmotion === 'warn' || blackboard.cognitive_load === 'high' || mossTakeoverActive
        ? avatarEmotion : companionIdentity.expression_emotion || avatarEmotion"
      :status="copilotStatus"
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
            class="day-pill clickable"
            title="点击切换旅程档案、导入攻略或正式发车初始化"
            @click="openSettingsDrawer('trip')"
          >
            <HudIcon name="waypoint" :size="14" />
            <span>
              D{{ blackboard.trip_day }} ·
              {{ isCruiseMode ? '自由巡航 · 无目的地' : `${tripProfile.origin_name} → ${tripProfile.destination_name}` }}
            </span>
          </button>
          <button
            class="link-pill"
            :class="unifiedLinkBadge.cls"
            :title="unifiedLinkBadge.detail"
            @click="toggleTabletGps"
          >
            <HudIcon :name="unifiedLinkBadge.icon" :size="14" />
            <span>{{ unifiedLinkBadge.text }}</span>
          </button>
          <span v-if="parking.degraded || parking.phase !== 'driving'" class="parking-pill">
            {{ parking.degraded ? '驻车同步暂缓' : parking.reason || parking.label }}
            <template v-if="parking.alarm_left"> · 还剩 {{ Math.ceil(parking.alarm_left / 60) }} 分钟</template>
            <template v-else-if="parking.duration >= 60"> · {{ Math.floor(parking.duration / 60) }} 分钟</template>
          </span>
          <span v-if="blackboard.cognitive_load === 'high'" class="hazard-pill">
            <HudIcon name="alert" :size="13" />
            <span>弯道静默</span>
          </span>
        </div>

        <div class="status-right">
          <button v-if="copilotStatus === 'speaking'" class="ctrl-btn danger" @click="sendInterrupt">
            <HudIcon name="stop" :size="14" />
            <span>打断</span>
          </button>
          <WindowSnap
            :snapshot="latestSnapshot"
            :trip-day="blackboard.trip_day"
            :capsules="capsules"
            :chronicles="chronicles"
            :companion-memories="companionMemories"
            :timeline-events="timelineEvents"
            :custom-triggers="customTriggers"
            :scenarios="scenarios"
            :current-scenario="telemetry.scenario_name"
            :forced-tier="telemetry.forced_network_tier"
            @snap-ask="(slots) => { notifySpeechOnset(); sendUserText('帮我拍张照看看现在窗外是什么风景和路况！', true, slots) }"
            @refresh-memory="refreshMemoryOverview"
          />
          <button
            class="ctrl-btn dash-btn"
            title="打开全屏旅途足迹、海拔剖面、事件检索与延时摄影看板"
            @click="showFullDashboard = true"
          >
            <HudIcon name="dashboard" :size="14" />
            <span>看板</span>
          </button>
          <button
            class="ctrl-btn"
            :class="{ active: quietRemainingMin > 0 }"
            title="开启或关闭30分钟免打扰静音"
            @click="toggleQuiet"
          >
            <HudIcon :name="quietRemainingMin > 0 ? 'volume-x' : 'volume'" :size="14" />
            <span>{{ quietRemainingMin > 0 ? `${quietRemainingMin}m` : '静音' }}</span>
          </button>
          <button
            class="ctrl-btn"
            :class="preflightBadge.cls"
            :title="preflightBadge.title"
            @click="showPreflightDrawer = !showPreflightDrawer"
          >
            <HudIcon name="settings" :size="14" />
            <span>设置</span>
            <i v-if="preflightBadge.hasGap" class="gap-dot"></i>
          </button>
        </div>
      </header>

      <PreflightDrawer
        v-if="showPreflightDrawer"
        :key="drawerInitialTab"
        :report="preflight"
        :gps-source="telemetry.gps_source"
        :initial-tab="drawerInitialTab"
        @close="showPreflightDrawer = false"
        @trip-updated="refreshMemoryOverview"
      />

      <!-- 极简双卡片领航仪表（海拔车速 / 前方路书；手账与抓拍收进顶栏小按钮） -->
      <div class="cards-stack">
        <TelemetryHud
          :altitude-m="telemetry.altitude_m"
          :climb30m="climb30m"
          :speed-kmh="telemetry.speed_kmh"
          :driving-min="telemetry.continuous_driving_min"
          :dist-to-lhasa-km="routeContext.dist_to_lhasa_km"
          :destination-name="tripProfile.destination_name"
          :cruise-mode="isCruiseMode"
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
          :weather-brief="blackboard.prefetched_brief"
          :off-route="routeContext.off_route"
          :off-route-hint="routeContext.off_route_hint"
          :no-photo-zone="routeContext.no_photo_zone"
          :daylight-window="routeContext.daylight_window"
        />
      </div>
    </section>
  </main>

  <!-- 公网访问密码闸门：仅当服务端配置 ACCESS_PASSWORD 时出现，输入密码即可进入 -->
  <div v-if="authGateVisible" class="access-gate">
    <form class="access-card" autocomplete="on" @submit.prevent="submitAuthPassword">
      <div class="access-brand">TIBETCOPILOT</div>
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
.parking-pill {
  background: #10262a; color: #95e8da; padding: 6px 10px; font-size: 14px;
  font-weight: 600; border-radius: 999px; white-space: nowrap;
}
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

.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: nowrap;
}

.status-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: nowrap;
  overflow: hidden;
}

.status-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  flex-wrap: nowrap;
}

.day-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 800;
  height: 36px;
  padding: 0 13px;
  border-radius: 99px;
  background: rgba(251, 191, 36, 0.14);
  color: #fde68a;
  border: 1px solid rgba(251, 191, 36, 0.34);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.day-pill.clickable {
  cursor: pointer;
}

.day-pill.clickable:hover {
  border-color: #fbbf24;
  background: rgba(251, 191, 36, 0.25);
}

.link-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  height: 36px;
  padding: 0 13px;
  border-radius: 99px;
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
  transition: all 0.15s ease;
  background: var(--bg-panel);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
}

.link-pill.live {
  background: rgba(16, 185, 129, 0.15);
  color: #6ee7b7;
  border-color: rgba(52, 211, 153, 0.4);
}

.link-pill.warn {
  background: rgba(248, 113, 113, 0.18);
  color: #fecaca;
  border-color: rgba(248, 113, 113, 0.45);
}

.hazard-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 700;
  height: 34px;
  padding: 0 11px;
  border-radius: 99px;
  background: rgba(248, 113, 113, 0.2);
  color: #fecaca;
  border: 1px solid rgba(248, 113, 113, 0.45);
}

.ctrl-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 13px;
  border-radius: 99px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  font-weight: 700;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.gap-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #fbbf24;
  box-shadow: 0 0 6px rgba(251, 191, 36, 0.8);
}

.ctrl-btn.active {
  background: rgba(56, 189, 248, 0.18);
  border-color: var(--accent-blue);
  color: #bae6fd;
}

.ctrl-btn.ready {
  border-color: rgba(52, 211, 153, 0.4);
  color: #6ee7b7;
}

.ctrl-btn.gaps {
  border-color: rgba(251, 191, 36, 0.38);
  color: #fde68a;
}

.ctrl-btn.dash-btn {
  background: rgba(45, 212, 191, 0.16);
  border-color: rgba(45, 212, 191, 0.48);
  color: #99f6e4;
}

.ctrl-btn.dash-btn:hover {
  background: rgba(45, 212, 191, 0.28);
  color: #ffffff;
}

.ctrl-btn.danger {
  background: rgba(248, 113, 113, 0.22);
  border-color: #f87171;
  color: #fecaca;
}

@media (max-width: 860px) {
  .cockpit-grid {
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    -webkit-overflow-scrolling: touch;
  }
  .cockpit-grid > :first-child {
    min-height: 62dvh;
    flex-shrink: 0;
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }
  .hud-pane {
    height: auto;
    overflow-y: visible;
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
  font-size: 12px;
  letter-spacing: 0.14em;
  color: #6f7a93;
  margin-bottom: 8px;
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
