/**
 * 浏览器 IndexedDB 离线 GPS 点位持久化队列：
 * - 手机/平板在无信号峡谷或弱网失联期间，每个定位点先落 IndexedDB 持久化队列，刷新/杀进程不丢；
 * - 网络恢复后按原始时间戳 (ts) 顺序补传 /api/gps/push，后端按 recorded_at 回填黑匣子轨迹；
 * - 队列上限 50000 点（约 1Hz 连续采集 13 小时），超出自动淘汰最旧点，防止无限增长；
 * - 极端隐私模式 IndexedDB 不可用时自动降级为内存队列（仅本次页面生命周期有效）。
 */

export interface QueuedGpsFix {
  id?: number
  lat: number
  lng: number
  alt?: number
  spd?: number
  hdg?: number
  ts: number
  device: string
}

export const GPS_QUEUE_MAX_POINTS = 50000
const MEM_FALLBACK_MAX = 5000

// 保留原 IndexedDB 库名，避免升级后遗漏尚未补传的轨迹。
const DB_NAME = 'tibetcopilot_gps_queue'
const STORE = 'fixes'
const DB_VERSION = 1

let dbPromise: Promise<IDBDatabase> | null = null
let memFallbackActive = false
let memId = 1
const memQueue: QueuedGpsFix[] = []

function openDb(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('indexedDB unavailable'))
      return
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: 'id', autoIncrement: true })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error || new Error('indexedDB open failed'))
  }).catch((err) => {
    memFallbackActive = true
    dbPromise = null
    throw err
  })
  return dbPromise
}

function txRequest<T>(mode: IDBTransactionMode, fn: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(STORE, mode)
        const req = fn(tx.objectStore(STORE))
        let result: T
        req.onsuccess = () => {
          result = req.result as T
        }
        tx.oncomplete = () => resolve(result)
        tx.onerror = () => reject(tx.error || req.error)
        tx.onabort = () => reject(tx.error || new Error('idb tx aborted'))
      }),
  )
}

async function trimOldest(n: number): Promise<void> {
  if (n <= 0) return
  const db = await openDb()
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(STORE, 'readwrite')
    const store = tx.objectStore(STORE)
    let removed = 0
    const cursorReq = store.openCursor()
    cursorReq.onsuccess = () => {
      const cur = cursorReq.result
      if (cur && removed < n) {
        cur.delete()
        removed++
        cur.continue()
      }
    }
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error)
    tx.onabort = () => reject(tx.error)
  })
}

export async function countGpsFixes(): Promise<number> {
  if (memFallbackActive) return memQueue.length
  try {
    return await txRequest<number>('readonly', (store) => store.count())
  } catch {
    return memQueue.length
  }
}

export async function enqueueGpsFix(fix: Omit<QueuedGpsFix, 'id'>): Promise<void> {
  if (memFallbackActive) {
    memQueue.push({ ...fix, id: memId++ })
    if (memQueue.length > MEM_FALLBACK_MAX) memQueue.splice(0, memQueue.length - MEM_FALLBACK_MAX)
    return
  }
  try {
    await txRequest('readwrite', (store) => store.add(fix))
    const n = await txRequest<number>('readonly', (store) => store.count())
    if (n > GPS_QUEUE_MAX_POINTS) {
      await trimOldest(n - GPS_QUEUE_MAX_POINTS)
    }
  } catch {
    memFallbackActive = true
    memQueue.push({ ...fix, id: memId++ })
    if (memQueue.length > MEM_FALLBACK_MAX) memQueue.splice(0, memQueue.length - MEM_FALLBACK_MAX)
  }
}

export async function peekGpsFixes(limit = 50): Promise<QueuedGpsFix[]> {
  if (memFallbackActive) return memQueue.slice(0, limit)
  try {
    return await txRequest<QueuedGpsFix[]>('readonly', (store) =>
      store.getAll(IDBKeyRange.lowerBound(0), limit),
    )
  } catch {
    return memQueue.slice(0, limit)
  }
}

export async function deleteGpsFixes(ids: number[]): Promise<void> {
  if (!ids.length) return
  if (memFallbackActive) {
    const dead = new Set(ids)
    for (let i = memQueue.length - 1; i >= 0; i--) {
      if (memQueue[i].id !== undefined && dead.has(memQueue[i].id as number)) memQueue.splice(i, 1)
    }
    return
  }
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readwrite')
      const store = tx.objectStore(STORE)
      for (const id of ids) store.delete(id)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error)
    })
  } catch {
    /* 忽略：下次 flush 重复补传时由后端按时间戳+坐标去重 */
  }
}

export async function requestGpsQueuePersistence(): Promise<void> {
  try {
    if (typeof navigator !== 'undefined' && navigator.storage && navigator.storage.persist) {
      await navigator.storage.persist()
    }
  } catch {
    /* 忽略 */
  }
}