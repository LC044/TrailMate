import { onUnmounted, ref, watch } from 'vue'
import { Calibration, motionFeed, type Forces, type Vec } from '../components/phoneMotion'

type Frame = Forces & { time: number; gps: number[] | null }
type Fix = { lat: number; lng: number; speed_kmh: number; gps_fix_fresh?: boolean; simulated: boolean }
const vector = (x: unknown, y: unknown, z: unknown) =>
  [x, y, z].every(Number.isFinite) ? ([x, y, z] as Vec) : null

// One bounded, opt-in recording in this browser. Never persist preview frames.
function recordingStore() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const req = indexedDB.open('trailmate-motion', 1)
    req.onupgradeneeded = () => req.result.createObjectStore('recording')
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

export function usePhoneImu(tel: Fix, send: (data: Forces | null) => boolean) {
  const active = ref(false),
    ready = ref(false),
    preview = ref(false)
  const note = ref('未启用 · 使用 GPS'),
    hz = ref(0),
    meters = ref('')
  const record = ref(false),
    count = ref(0),
    storage = ref('')
  const link = ref('')
  let cleared = false
  let frames: Frame[] = [],
    database: IDBDatabase | undefined
  let calibration = new Calibration(),
    filter: ReturnType<Calibration['finish']> | undefined
  let start = 0,
    last = 0,
    sent = 0,
    sampleCount = 0,
    windowStart = 0,
    lastSave = 0
  let watchdog = 0,
    animation = 0,
    attempt = 0,
    disposed = false
  const moving = () => !tel.simulated && tel.gps_fix_fresh && tel.speed_kmh > 3
  function save(clear = false) {
    if (!database) return
    try {
      const store = database.transaction('recording', 'readwrite').objectStore('recording')
      const req = clear ? store.clear() : store.put(frames, 'last')
      req.onerror = () => {
        storage.value = '保存失败，仅在内存中保留'
      }
    } catch {
      storage.value = '存储不可用，仅在内存中保留'
    }
  }
  recordingStore()
    .then((db) => {
      if (disposed) {
        db.close()
        return
      }
      database = db
      const req = db.transaction('recording').objectStore('recording').get('last')
      req.onsuccess = () => {
        if (!cleared && !record.value && !frames.length && Array.isArray(req.result)) {
          frames = req.result.slice(-600)
          count.value = frames.length
        }
      }
    })
    .catch(() => {
      storage.value = '仅内存回放'
    })

  function stop(reason = '已关闭 · 使用 GPS') {
    attempt++
    window.removeEventListener('devicemotion', handle)
    window.clearInterval(watchdog)
    if (ready.value) send(null)
    if (disposed && record.value && frames.length) save()
    record.value = false
    active.value = ready.value = false
    filter = undefined
    motionFeed.local = undefined
    note.value = reason
    hz.value = 0
    link.value = meters.value = ''
  }
  function pause(reason: string) {
    if (ready.value) send(null)
    ready.value = false
    motionFeed.local = undefined
    link.value = meters.value = ''
    note.value = reason
  }
  function handle(e: DeviceMotionEvent) {
    const now = performance.now()
    const raw = e.accelerationIncludingGravity,
      rate = e.rotationRate,
      acc = e.acceleration
    const g = vector(raw?.x, raw?.y, raw?.z),
      w = vector(rate?.beta, rate?.gamma, rate?.alpha)
    if (!g || !w || document.hidden) return
    if (last && now - last > 600) {
      sampleCount = hz.value = 0
      if (!filter) calibration = new Calibration()
      else pause('采样恢复 · 正在确认支架角度')
    }
    const dt = (now - last) / 1000
    last = now
    if (!sampleCount) windowStart = now
    sampleCount++
    if (now - windowStart >= 1000) {
      hz.value = Math.round(((sampleCount - 1) * 1000) / (now - windowStart))
      sampleCount = 0
      if (hz.value < 15 && !filter) return stop('采样低于 15 Hz · 使用 GPS')
    }
    try {
      if (!filter) {
        if (moving()) return stop('请停车后校准')
        if (!calibration.count) start = now
        calibration.add(g, w)
        note.value = '静止校准 · ' + Math.max(0, Math.ceil(5 - (now - start) / 1000)) + ' 秒'
        if (now - start < 5000) return
        try {
          filter = calibration.finish()
        } catch (err) {
          if (
            calibration.variance / calibration.count > 0.12 ||
            calibration.gyroVariance / calibration.count > 2
          ) {
            calibration = new Calibration()
            note.value = '等待稳定 · 自动重试'
            return
          }
          throw err
        }
        ready.value = true
        note.value = '已校准'
        return
      }
      const f = filter(g, w, vector(acc?.x, acc?.y, acc?.z), dt)
      if (hz.value < 15) return pause('等待采样稳定 · 使用 GPS')
      if (typeof f === 'string') return pause(f)
      if (!f) return
      ready.value = true
      note.value = '已校准'
      motionFeed.local = { ...f, at: now }
      if (now - sent < 98) return
      sent = now
      const data = {
        forward: +f.forward.toFixed(2),
        lateral: +f.lateral.toFixed(2),
        bump: +f.bump.toFixed(2),
        yaw: +f.yaw.toFixed(2),
      }
      meters.value =
        '纵向 ' +
        data.forward +
        ' · 横向 ' +
        data.lateral +
        ' · 颠簸 ' +
        data.bump +
        ' m/s² · 转向 ' +
        data.yaw +
        '°/s'
      if (tel.simulated || !send(data)) link.value = '仅本机'
      else if (!link.value) link.value = '等待同步'
      if (record.value) {
        frames.push({
          ...data,
          time: Date.now(),
          gps: !tel.simulated && tel.gps_fix_fresh ? [tel.lat, tel.lng, tel.speed_kmh] : null,
        })
        while (frames.length > 600 || frames[0].time < Date.now() - 60000) frames.shift()
        count.value = frames.length
        if (now - lastSave > 3000) {
          save()
          lastSave = now
        }
      }
    } catch (err) {
      stop((err as Error).message)
    }
  }
  async function begin() {
    stop()
    if (moving()) return stop('请停车后校准')
    if (!isSecureContext) return stop('请用 HTTPS 打开')
    if (!window.DeviceMotionEvent) return stop('浏览器不支持运动传感器')
    const id = attempt
    active.value = true
    note.value = '等待运动权限'
    const api = DeviceMotionEvent as typeof DeviceMotionEvent & { requestPermission?: () => Promise<string> }
    try {
      const allowed = !api.requestPermission || (await api.requestPermission()) === 'granted'
      if (id !== attempt) return
      if (!allowed) return stop('运动权限未允许 · 使用 GPS')
    } catch {
      if (id === attempt) stop('运动权限不可用 · 使用 GPS')
      return
    }
    calibration = new Calibration()
    start = performance.now()
    sampleCount = last = sent = 0
    note.value = '等待加速度计与陀螺仪'
    window.addEventListener('devicemotion', handle)
    watchdog = window.setInterval(() => {
      if (performance.now() - (last || start) > (last ? 600 : 3000)) {
        if (!filter) return stop('缺少连续传感器数据 · 使用 GPS')
        hz.value = 0
        pause('采样中断 · 等待自动恢复')
      }
    }, 200)
  }

  function endPreview() {
    cancelAnimationFrame(animation)
    motionFeed.preview = undefined
    preview.value = false
  }
  function play(demo: boolean) {
    if (moving() || active.value) return
    endPreview()
    const base = performance.now()
    let i = 0
    preview.value = true
    function tick(now: number) {
      const t = (now - base) / 1000
      if (
        moving() ||
        (demo ? t >= 9 : !frames.length || t * 1000 > frames[frames.length - 1].time - frames[0].time + 100)
      )
        return endPreview()
      if (demo) {
        const turn = t > 2 && t < 4 ? -1 : t >= 4 && t < 6 ? 1 : 0
        motionFeed.preview = {
          at: now,
          forward: t < 1.5 ? 3 : t > 7 && t < 8 ? -4 : 0,
          lateral: turn * 2.5,
          yaw: turn * 18,
          bump: t > 6 && t < 6.5 ? 5 * Math.sin(t * 25) : 0,
        }
      } else {
        while (i + 1 < frames.length && frames[i + 1].time - frames[0].time <= t * 1000) i++
        motionFeed.preview = { ...frames[i], at: base + frames[i].time - frames[0].time }
      }
      animation = requestAnimationFrame(tick)
    }
    tick(base)
  }
  function clear() {
    endPreview()
    cleared = true
    frames = []
    count.value = 0
    save(true)
  }
  function download() {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([JSON.stringify(frames)], { type: 'application/json' }))
    a.download = 'phone-motion.json'
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }
  function hide() {
    if (document.hidden) {
      endPreview()
      if (filter) {
        pause('页面已转入后台 · 等待恢复')
        last = performance.now() - 1000
      } else if (active.value) stop('页面已转入后台 · 请停车校准')
    }
  }
  function status(e: Event) {
    if (ready.value) link.value = (e as CustomEvent).detail ? '已同步' : '其他手机占用 · 仅本机'
  }
  watch(record, (enabled) => {
    if (!enabled && frames.length) save()
  })
  watch(
    () => tel.simulated,
    () => {
      if (active.value) stop('定位模式变化 · 请重校')
    },
  )
  document.addEventListener('visibilitychange', hide)
  window.addEventListener('imu-ack', status)
  onUnmounted(() => {
    disposed = true
    stop()
    endPreview()
    database?.close()
    document.removeEventListener('visibilitychange', hide)
    window.removeEventListener('imu-ack', status)
  })
  return {
    active,
    ready,
    note,
    hz,
    meters,
    link,
    begin,
    stop,
    preview,
    play,
    endPreview,
    record,
    count,
    storage,
    clear,
    download,
    moving,
  }
}
