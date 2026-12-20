<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import type { CameraStatus } from '../composables/useTrailMateWs'
import CameraPreview from './CameraPreview.vue'
import HudIcon from './HudIcon.vue'

const props = defineProps<{ slots: string[]; status: CameraStatus | null; blocked: boolean }>()
const emit = defineEmits<{ activate: [] }>()
const names: Record<string, string> = { front: '前方', left: '左侧', right: '右侧', rear: '后方', back: '后方', cabin: '舱内' }
const labels = { live: '在线', offline: '未连接', replay: '回放中', mock: '仿真', unknown: '状态未知' }
const cameras = computed(() => {
  const status = props.status
  const sources = status ? [...status.live, ...status.offline, ...status.replay] : []
  // 有实际输入时省略占位的仿真机位。纯仿真时仍可逐个查看。
  const slots = [...new Set([...props.slots, ...sources])].filter(slot => !sources.length || sources.includes(slot))
  return slots.map((slot, index) => {
    const mode = !status ? 'unknown' : status.live.includes(slot) ? 'live'
      : status.offline.includes(slot) ? 'offline' : status.replay.includes(slot) ? 'replay' : 'mock'
    return { slot, mode, name: names[slot] || slot, tag: names[slot]?.[0] || index + 1, label: labels[mode] }
  })
})

const root = ref<HTMLElement>()
const pinned = ref('')
const hover = ref('')
const active = computed(() => cameras.value.find(c => c.slot === (hover.value || pinned.value)))

function close() {
  pinned.value = ''
  hover.value = ''
}

function toggle(slot: string) {
  emit('activate')
  hover.value = ''
  pinned.value = pinned.value === slot ? '' : slot
}

function enter(event: PointerEvent, slot: string) {
  if (event.pointerType === 'mouse' && !props.blocked) hover.value = slot
}

function outside(event: PointerEvent) {
  if (!root.value?.contains(event.target as Node)) close()
}

function escape(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}

onMounted(() => {
  document.addEventListener('pointerdown', outside, true)
  document.addEventListener('keydown', escape)
  document.addEventListener('visibilitychange', close)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', outside, true)
  document.removeEventListener('keydown', escape)
  document.removeEventListener('visibilitychange', close)
})
watch(() => props.blocked, blocked => { if (blocked) close() })
watch(cameras, list => {
  if (!list.some(cam => cam.slot === pinned.value)) pinned.value = ''
  if (!list.some(cam => cam.slot === hover.value)) hover.value = ''
})
</script>

<template>
  <div ref="root" class="camera-group">
    <div class="camera-strip">
      <button v-for="cam in cameras" :key="cam.slot" class="hud-action camera-button"
        :class="[cam.mode, { active: active?.slot === cam.slot }]"
        :aria-label="`${cam.name}摄像头，${cam.label}，预览`" :aria-pressed="pinned === cam.slot"
        @pointerenter="enter($event, cam.slot)" @pointerleave="hover = ''" @click.stop="toggle(cam.slot)">
        <HudIcon :name="cam.mode === 'replay' ? 'film' : 'camera'" :size="19" />
        <small>{{ cam.tag }}</small>
      </button>
    </div>
    <section v-if="active" class="preview" aria-label="摄像头预览">
      <header>
        <strong>{{ active.name }}摄像头</strong>
        <span :class="active.mode">{{ active.label }}</span>
        <button class="hud-action" aria-label="关闭预览" @click="close"><HudIcon name="close" :size="18" /></button>
      </header>
      <div class="picture">
        <span v-if="active.mode === 'offline'">机位未连接，等待恢复</span>
        <span v-else-if="active.mode === 'unknown'">等待主机连接</span>
        <CameraPreview v-else :key="active.slot + active.mode" :camera="active.slot" />
      </div>
    </section>
  </div>
</template>

<style scoped>
.camera-group { min-width: 0; flex: 0 1 auto; }
.camera-strip { display: flex; overflow-x: auto; scrollbar-width: none; }
.camera-strip::-webkit-scrollbar { display: none; }
.camera-button { width: 42px; padding-right: 5px; }
@media (max-width: 360px) {
  .camera-button { width: 38px; }
}
.camera-button small {
  position: absolute;
  right: 2px;
  bottom: 4px;
  font: 700 11px/15px system-ui, sans-serif;
  background: var(--bg-panel);
  min-width: 15px;
  border-radius: 5px;
}
.live { color: #5eead4; }
.offline { color: #fbbf24; }
.replay { color: #7dd3fc; }
.unknown, .mock { color: #94a3b8; }
.preview {
  position: absolute;
  top: 100%;
  right: 0;
  z-index: 32;
  width: min(100%, 420px);
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 15px;
  box-shadow: 0 12px 36px #0008;
  overflow: hidden;
}
.preview header { display: flex; align-items: center; gap: 10px; padding-left: 14px; font-size: 14px; }
.preview strong { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.preview header span { flex: none; font-size: 13px; }
.preview header button { margin-left: auto; }
.picture {
  display: grid;
  place-items: center;
  aspect-ratio: 16 / 9;
  max-height: 45dvh;
  width: 100%;
  background: #050609;
  color: #94a3b8;
  font-size: 14px;
}
</style>
