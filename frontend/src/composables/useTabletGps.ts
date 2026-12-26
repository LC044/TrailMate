/**
 * 平板本机硬件北斗/GPS 直采直推模块 (专为内置五模卫星芯片的华为 MatePad Pro 10.8" MRR-W29 定制)：
 * - 双通道极速锁星：启动瞬间先并发一次低延迟融合定位 (室内1秒秒出真实坐标)，同时挂载 enableHighAccuracy 硬件北斗/GPS 持续追踪；
 * - 驻车保活心跳：当车辆在红绿灯、垭口观景台或桌面静止不动时，每 15 秒保活上报一次最新有效坐标，防止 watchPosition 静止不回调导致回退仿真；
 * - 支持 URL `?autogps=1` 免触屏自动激活，以及 USB `adb reverse` (http://localhost:8018) / 局域网 HTTPS (:8443)；
 * - 弱网/断连断点续传：上传失败的点位自动落 IndexedDB 持久化队列（带原始时间戳），网络恢复后按序补传；
 * - 严格遵守 AGENTS.md 零弹窗红线：权限提示或室内弱星仅在顶栏胶囊内温和指示。
 */
import { onMounted, onUnmounted, ref } from 'vue'
import {
  countGpsFixes,
  deleteGpsFixes,
  enqueueGpsFix,
  peekGpsFixes,
  requestGpsQueuePersistence,
} from './gpsOfflineQueue'

interface LastFixPayload {
  lat: number
  lng: number
  alt?: number
  spd?: number
  hdg?: number
  accuracy: number
}

/** 按当前浏览器/设备 UA 生成可读设备标识（后端字段上限 24 字符），不再硬编码 MatePad */
export function resolveGpsDeviceName(): string {
  if (typeof navigator === 'undefined') return 'browser_gps'
  const ua = navigator.userAgent || ''
  const matePad = ua.match(/MatePad[^;)]*/i)
  if (matePad) return matePad[0].trim().replace(/\s+/g, '_').slice(0, 24)
  if (/iPhone|iPad|iPod/i.test(ua)) return 'iOS_browser'
  if (/HarmonyOS/i.test(ua)) return 'HarmonyOS_browser'
  if (/Android/i.test(ua)) return 'Android_browser'
  if (/Windows/i.test(ua)) return 'Windows_browser'
  if (/Macintosh|Mac OS X/i.test(ua)) return 'macOS_browser'
  if (/Linux/i.test(ua)) return 'Linux_browser'
  return 'browser_gps'
}

export function useTabletGps(acceptFix = () => true) {
  const tabletGpsActive = ref(false)
  const tabletGpsNote = ref('')
  const lastAccuracyM = ref<number | null>(null)

  const gpsQueuedCount = ref(0)

  let watchId: number | null = null
  let noteTimer = 0
  let keepaliveTimer = 0
  let lastPositionAt = 0
  let lastFix: LastFixPayload | null = null
  let flushTimer = 0
  let flushing = false
  let onlineBound = false

  function setNote(msg: string, autoClearMs = 0) {
    tabletGpsNote.value = msg
    if (noteTimer) clearTimeout(noteTimer)
    if (autoClearMs > 0) {
      noteTimer = window.setTimeout(() => {
        if (tabletGpsNote.value === msg) tabletGpsNote.value = ''
      }, autoClearMs)
    }
  }

  async function postFixBody(body: Record<string, unknown>, timeoutMs = 4000): Promise<boolean> {
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), timeoutMs)
    try {
      const res = await fetch('/api/gps/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, altitude_valid: Number.isFinite(body.alt) }),
        signal: ctrl.signal,
      })
      return res.ok
    } catch {
      return false
    } finally {
      window.clearTimeout(timer)
    }
  }

  function scheduleFlush(delayMs: number) {
    if (flushTimer) return
    flushTimer = window.setTimeout(() => {
      flushTimer = 0
      void flushQueue()
    }, delayMs)
  }

  /** 按原始时间戳顺序补传 IndexedDB 离线队列；遇网络错误立即停止，保留剩余点等待下次重试 */
  async function flushQueue() {
    if (flushing || !acceptFix()) return
    flushing = true
    let sent = 0
    try {
      for (;;) {
        const batch = await peekGpsFixes(50)
        if (!batch.length) break
        const okIds: number[] = []
        let failed = false
        for (const item of batch) {
          if (!acceptFix()) return
          const ok = await postFixBody({
            lat: item.lat,
            lng: item.lng,
            alt: item.alt,
            spd: item.spd,
            hdg: item.hdg,
            ts: item.ts,
            device: item.device,
          })
          if (!ok) {
            failed = true
            break
          }
          if (typeof item.id === 'number') okIds.push(item.id)
          sent++
        }
        if (okIds.length) await deleteGpsFixes(okIds)
        gpsQueuedCount.value = await countGpsFixes()
        if (failed) break
      }
      if (sent > 0) {
        if (gpsQueuedCount.value === 0) {
          setNote(`离线GPS已补传 ${sent} 点`, 3500)
        } else {
          setNote(`离线GPS已补传 ${sent} 点，剩 ${gpsQueuedCount.value} 点`, 3500)
        }
      }
    } catch {
      /* 静默降级 */
    } finally {
      flushing = false
    }
    const online = typeof navigator === 'undefined' || navigator.onLine !== false
    if (gpsQueuedCount.value > 0 && online) {
      scheduleFlush(8000)
    }
  }

  /** 优先实时直传；失败（弱网/断连）则落 IndexedDB 持久化队列等待网络恢复后按原始时间戳补传 */
  async function pushFix(payload: LastFixPayload) {
    if (!acceptFix()) return
    const ts = Date.now()
    const body = {
      lat: payload.lat,
      lng: payload.lng,
      alt: payload.alt,
      accuracy: ts - lastPositionAt < 30000 ? payload.accuracy : undefined,
      spd: payload.spd,
      hdg: payload.hdg,
      ts,
      device: resolveGpsDeviceName(),
    }
    const ok = await postFixBody(body)
    if (ok) {
      if (gpsQueuedCount.value > 0) scheduleFlush(200)
      return
    }
    try {
      await enqueueGpsFix({
        lat: payload.lat,
        lng: payload.lng,
        alt: payload.alt,
        spd: payload.spd,
        hdg: payload.hdg,
        ts,
        device: resolveGpsDeviceName(),
      })
      gpsQueuedCount.value = await countGpsFixes()
      setNote(`网络不佳：已离线缓存 ${gpsQueuedCount.value} 个GPS点，恢复后自动补传`, 3000)
      // 即使浏览器 online 事件未触发（如仍连着无网热点），也定时重试探路
      scheduleFlush(8000)
    } catch {
      /* 极端隐私模式且内存兜底失败：静默忽略 */
    }
  }

  function onBrowserOnline() {
    if (gpsQueuedCount.value > 0 || flushing) scheduleFlush(150)
  }

  function initQueueSync() {
    void requestGpsQueuePersistence()
    void countGpsFixes()
      .then((n) => {
        gpsQueuedCount.value = n
        if (n > 0) scheduleFlush(300)
      })
      .catch(() => {})
    if (typeof window !== 'undefined' && !onlineBound) {
      onlineBound = true
      window.addEventListener('online', onBrowserOnline)
    }
  }

  function handlePosition(pos: GeolocationPosition, sourceTag: 'gnss' | 'fast') {
    if (!tabletGpsActive.value || !acceptFix() || pos.timestamp < lastPositionAt) return
    const c = pos.coords
    const acc = Math.round(c.accuracy || 0)
    // 如果已经有更高精度的硬件卫星锁星，不被低精度网络初定位覆盖
    if (sourceTag === 'fast' && lastFix && lastFix.accuracy <= acc) {
      return
    }
    lastAccuracyM.value = acc
    const hasAlt = Number.isFinite(c.altitude)
    setNote(hasAlt ? `手机定位 (±${acc}m · ${Math.round(c.altitude!)}m)` : `手机定位 (±${acc}m · 未提供高度)`)

    lastPositionAt = pos.timestamp
    lastFix = {
      lat: c.latitude,
      lng: c.longitude,
      alt: hasAlt ? c.altitude! : undefined,
      // HTML5 Geolocation 的 c.speed 单位为 m/s，后端 /api/gps/push 默认按 m/s 转 km/h
      spd: c.speed !== null && !Number.isNaN(c.speed) && c.speed >= 0 ? c.speed : undefined,
      hdg: c.heading !== null && !Number.isNaN(c.heading) && c.heading >= 0 ? c.heading : undefined,
      accuracy: acc,
    }
    void pushFix(lastFix)
  }

  function stopTabletGps() {
    if (watchId !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      try {
        navigator.geolocation.clearWatch(watchId)
      } catch {}
      watchId = null
    }
    if (keepaliveTimer) {
      clearInterval(keepaliveTimer)
      keepaliveTimer = 0
    }
    tabletGpsActive.value = false
    lastPositionAt = 0
    lastFix = null
    lastAccuracyM.value = null
  }

  function startTabletGps() {
    if (tabletGpsActive.value) return

    if (typeof window !== 'undefined' && !window.isSecureContext) {
      setNote('需通过 https://:8443 或 USB localhost 打开以启用平板GPS', 4500)
      return
    }

    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setNote('当前浏览器不支持 Geolocation 接口', 3200)
      return
    }

    tabletGpsActive.value = true
    setNote('平板搜星定位中...')
    initQueueSync()

    // 1) 室内/冷启动秒级初定位 (融合定位缓存)
    navigator.geolocation.getCurrentPosition(
      (pos) => handlePosition(pos, 'fast'),
      () => {},
      {
        enableHighAccuracy: false,
        maximumAge: 4000,
        timeout: 6000,
      },
    )

    // 2) 硬件五模北斗/GPS 持续高精度追踪
    watchId = navigator.geolocation.watchPosition(
      (pos) => handlePosition(pos, 'gnss'),
      (err) => {
        if (err.code === 1) {
          stopTabletGps()
          setNote('请在平板浏览器弹窗点“允许”定位权限', 5000)
        } else if (!lastFix) {
          if (err.code === 3) {
            setNote('室内卫星遮挡，继续搜星中(靠窗更快)...')
          } else {
            setNote('正在唤醒平板定位服务...')
          }
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 4000,
        timeout: 20000,
      },
    )

    // Stationary devices may stop emitting watchPosition events. Request a new
    // reading instead of replaying a cached fix with a new timestamp.
    keepaliveTimer = window.setInterval(() => {
      if (!tabletGpsActive.value || !acceptFix()) return
      if (Date.now() - lastPositionAt < 12000 && lastFix?.alt !== undefined) return
      navigator.geolocation.getCurrentPosition(
        pos => handlePosition(pos, 'gnss'),
        () => {},
        { enableHighAccuracy: true, maximumAge: 0, timeout: 10000 },
      )
    }, 15000)
  }

  function toggleTabletGps() {
    if (tabletGpsActive.value) {
      stopTabletGps()
      setNote('已关闭本机GPS采集', 2200)
      return
    }
    startTabletGps()
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      const params = new URLSearchParams(window.location.search)
      if (params.get('autogps') === '1') {
        startTabletGps()
      }
    }
  })

  onUnmounted(() => {
    if (noteTimer) clearTimeout(noteTimer)
    if (flushTimer) {
      clearTimeout(flushTimer)
      flushTimer = 0
    }
    if (onlineBound && typeof window !== 'undefined') {
      window.removeEventListener('online', onBrowserOnline)
      onlineBound = false
    }
    stopTabletGps()
  })

  return {
    tabletGpsActive,
    tabletGpsNote,
    lastAccuracyM,
    gpsQueuedCount,
    startTabletGps,
    toggleTabletGps,
  }
}
