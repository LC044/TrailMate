<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { GestureName } from './Live2dAvatarCanvas.vue'
import type { AvatarMotion, createStage } from './companion3d'
import type { Action } from './bodyMotion'
import { isMaoRequest, type Gesture } from '../composables/dialogueGestures'

const props = defineProps<AvatarMotion & { avatarId: string; modelId?: string; modelName?: string }>()
const emit = defineEmits<{ stageTap: [], unavailable: [] }>()
const canvas = ref<HTMLCanvasElement>()
const ready = ref(false)
const active = ref<Action | null>(null)
let queued: { kind: Gesture; at: number } | undefined

function respond(kind: Gesture) {
  if (kind === 'cancel') {
    queued = undefined
    active.value = null
    stage?.cancelGesture()
    return
  }
  if (props.quietMotion || isMaoRequest(kind)) return
  if (!stage) {
    queued = { kind, at: performance.now() }
    return
  }
  if (kind === 'special') return playGesture(kind)
  active.value = kind === 'greeting' ? 'wave' : kind
  stage.playAction(active.value, () => { active.value = null })
}
let stage: ReturnType<typeof createStage> | undefined
let disposed = false
const request = new AbortController()

function playGesture(kind: GestureName) {
  stage?.playGesture(kind)
}
defineExpose({ playGesture, respond })

function unavailable() {
  if (!disposed) emit('unavailable')
}

onMounted(async () => {
  try {
    const { createStage } = await import('./companion3d')
    if (disposed || !canvas.value) return
    const model = props.modelId
    const vrm = model && model !== 'traveller'
      ? await (await import('./vrmAvatar')).loadAvatar(model, request.signal)
      : undefined
    if (disposed) return vrm?.dispose()
    try {
      stage = createStage(canvas.value, props, unavailable, vrm)
    } catch (error) {
      vrm?.dispose()
      throw error
    }
    ready.value = true
    if (queued && performance.now() - queued.at < 3500) respond(queued.kind)
    queued = undefined
  } catch {
    unavailable()
  }
})

onBeforeUnmount(() => {
  disposed = true
  request.abort()
  stage?.dispose()
})
</script>

<template>
  <div class="three-avatar" :class="{ wide: active }" :data-action="active" @click="emit('stageTap')">
    <canvas ref="canvas" :aria-label="'3D ' + (modelName || '旅行搭档')" @webglcontextlost="unavailable"
      @pointermove="stage?.lookAt($event)" @pointerleave="stage?.lookAt()" />
    <span v-if="!ready" role="status">正在加载本地 3D 形象…</span>
  </div>
</template>

<style scoped>
.three-avatar {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: radial-gradient(ellipse at 50% 42%, #16434b80, transparent 68%);
  z-index: 1;
}
canvas {
  position: absolute;
  bottom: 0;
  width: 100%;
  height: 100%;
  mask-image: linear-gradient(black 88%, transparent);
}
.wide canvas { mask-image: none; }
span { color: #99f6e4; font-size: 14px; }
</style>
