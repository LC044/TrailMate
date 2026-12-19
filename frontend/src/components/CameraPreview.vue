<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{ camera: string }>()
const image = ref<HTMLImageElement>()
const ready = ref(false)
const retrying = ref(false)
let timer = 0

function stop() {
  clearTimeout(timer)
  image.value?.removeAttribute('src')
  ready.value = false
}

function start() {
  stop()
  if (document.hidden || !image.value) return
  image.value.src = `/api/camera/preview?stream=true&width=640&slot=${encodeURIComponent(props.camera)}`
}

function retry() {
  if (!image.value?.hasAttribute('src')) return
  stop()
  retrying.value = true
  timer = window.setTimeout(start, 1500)
}

onMounted(() => {
  document.addEventListener('visibilitychange', start)
  start()
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', start)
  stop()
})
</script>

<template>
  <div class="camera-feed">
    <img ref="image" v-show="ready" alt="摄像头实时预览" @load="ready = true" @error="retry" />
    <span v-if="!ready">{{ retrying ? '画面暂不可用，正在重试' : '正在连接摄像头…' }}</span>
  </div>
</template>

<style scoped>
.camera-feed {
  position: relative;
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  color: #94a3b8;
  font-size: 13px;
}
.camera-feed img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
</style>
