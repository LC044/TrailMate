import { onBeforeUnmount, ref, watch } from 'vue'

type Transcript = { text: string; emotion: string }
type Mode = 'host' | 'browser'

export function useBrowserAsr() {
  const mode = ref<Mode>('host')
  const state = ref<'host' | 'loading' | 'ready' | 'failed'>('host')
  try {
    if (localStorage.getItem('voice-asr') === 'browser') mode.value = 'browser'
  } catch {}

  let worker: Worker | undefined
  let nextId = 0
  let previewId = 0
  let loadingTimer = 0
  const pending = new Map<number, (value?: Transcript) => void>()

  function stop() {
    clearTimeout(loadingTimer)
    worker?.terminate()
    worker = undefined
    previewId = 0
    for (const finish of pending.values()) finish()
    state.value = 'host'
  }

  function fail() {
    stop()
    state.value = 'failed'
  }

  function start() {
    stop()
    if (mode.value !== 'browser') return
    state.value = 'loading'
    try {
      const active = worker = new Worker('/lib/sense-worker.js')
      loadingTimer = window.setTimeout(fail, 180000)
      active.onerror = () => { if (active === worker) fail() }
      active.onmessage = ({ data }) => {
        if (active !== worker) return
        if (data.error) return fail()
        if (data.id === previewId) previewId = 0
        if (data.ready) {
          clearTimeout(loadingTimer)
          state.value = 'ready'
        } else pending.get(data.id)?.(data)
      }
      active.postMessage({})
    } catch { fail() }
  }

  function infer(samples: Float32Array, signal: AbortSignal, preview = false) {
    if (!worker || state.value !== 'ready' || signal.aborted || samples.length > 16000 * 30) return
    // At most one speculative decode in front of a final utterance.
    if (preview && (previewId || pending.size)) return
    const id = ++nextId
    if (preview) previewId = id
    return new Promise<Transcript | undefined>(resolve => {
      const finish = (result?: Transcript) => {
        clearTimeout(timer)
        signal.removeEventListener('abort', cancel)
        pending.delete(id)
        resolve(result)
      }
      const cancel = () => finish()
      const timer = window.setTimeout(preview ? cancel : fail, preview ? 1200 : 4500)
      pending.set(id, finish)
      signal.addEventListener('abort', cancel, { once: true })
      try { worker!.postMessage({ id, samples }) } catch { fail() }
    })
  }

  watch(mode, value => {
    try { localStorage.setItem('voice-asr', value) } catch {}
    start()
  }, { immediate: true })
  onBeforeUnmount(stop)
  return { mode, state, start, infer }
}
