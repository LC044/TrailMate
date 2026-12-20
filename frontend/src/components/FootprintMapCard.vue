<script setup lang="ts">
/**
 * 100% 离线零外部 CDN 交互式矢量足迹地图 + 海拔/车速双轴剖面联动组件 (FootprintMapCard)：
 * - 支持「📍 足迹特写」与「🗺️ 全线总览」双视野一键切换，支持光标锚点滚轮缩放、双击放大与拖拽漫游；
 * - 四级语义缩放分层 (Semantic Zoom LOD)：按当前视野比例尺自动切换「宏观主城 ➔ 区域垭口 ➔ 路段节点 ➔ 全量详图」；
 * - 二维矩形包围盒碰撞避让 (2D AABB Collision) + 四方向候选锚点 + 事件图钉空间聚合，彻底杜绝文字与图标堆叠。
 */
import { computed, ref, watch } from 'vue'
import HudIcon, { stripEmoji } from './HudIcon.vue'
import {
  OFFLINE_HIGHWAY_CORRIDORS,
  OFFLINE_LAKES,
  OFFLINE_PROVINCE_OUTLINES,
  OFFLINE_RIVERS,
} from '../data/offlineChinaGeo'

export interface RouteGeometryData {
  polyline: Array<[number, number]>
  total_road_km: number
  total_duration_min: number
  source: string
}

export interface TrackPointItem {
  id: number
  ts: string
  lat: number
  lng: number
  alt: number
  spd: number
  hdg: number
  cum_km: number
  sim?: number
}

export interface RouteNodeItem {
  id: number
  route_order: number
  name: string
  category: string
  section_name: string
  lat: number
  lng: number
  altitude_m: number
  dist_to_lhasa_km: number
  winter_ice_risk: string
  visited_at?: string | null
}

export interface MapEventPin {
  id: number
  trip_day: number
  event_time: string
  event_type: string
  title: string
  summary: string
  location_name: string
  lat: number
  lng: number
  altitude_m: number
  speed_kmh: number
  has_photo?: boolean
  photo_url?: string
  thumb_data_url?: string
}

interface ScreenRect {
  x1: number
  y1: number
  x2: number
  y2: number
}

interface EventClusterItem {
  key: string
  pt: { x: number; y: number }
  lead: MapEventPin & { icon: string }
  members: Array<MapEventPin & { icon: string }>
  count: number
  sameSpot: boolean
}

const props = defineProps<{
  trackPoints: TrackPointItem[]
  routeNodes: RouteNodeItem[]
  routeGeometry?: RouteGeometryData | null
  events: MapEventPin[]
  currentPos: {
    lat: number
    lng: number
    altitude_m: number
    speed_kmh: number
    heading_deg: number
    section_name?: string
  }
  tall?: boolean
  defaultScope?: 'track' | 'route'
}>()

const emit = defineEmits<{
  (e: 'selectEvent', ev: MapEventPin): void
}>()

const viewScope = ref<'track' | 'route'>(props.defaultScope || (props.tall ? 'route' : 'track'))
const showGeoBase = ref(true)
const colorMode = ref<'altitude' | 'speed'>('altitude')
const zoom = ref(1)
const panX = ref(0)
const panY = ref(0)
const hoveredTrackIdx = ref<number | null>(null)
const hoveredNode = ref<(RouteNodeItem & { pt: { x: number; y: number } }) | null>(null)
const selectedPin = ref<MapEventPin | null>(null)
const selectedClusterMembers = ref<MapEventPin[]>([])
const selectedClusterIdx = ref(0)

let dragging = false
let pointerMoved = false
let dragStartX = 0
let dragStartY = 0
let panOriginX = 0
let panOriginY = 0

watch(
  () => viewScope.value,
  () => {
    zoom.value = 1
    panX.value = 0
    panY.value = 0
    hoveredNode.value = null
  },
)

const SVG_W = 800
const SVG_H = computed(() => (props.tall ? 390 : 255))

const validEvents = computed(() =>
  (props.events || []).filter((e) => Math.abs(e.lat) > 0.1 && Math.abs(e.lng) > 0.1),
)

// 计算地理包围盒与等距方位余弦校正投影
const projection = computed(() => {
  const w = SVG_W
  const h = SVG_H.value
  const pad = 38

  const focusCoords: Array<{ lat: number; lng: number }> = []
  if (viewScope.value === 'track') {
    for (const p of props.trackPoints) {
      if (Math.abs(p.lat) > 0.1 && Math.abs(p.lng) > 0.1) focusCoords.push({ lat: p.lat, lng: p.lng })
    }
    for (const e of validEvents.value) {
      focusCoords.push({ lat: e.lat, lng: e.lng })
    }
    if (Math.abs(props.currentPos.lat) > 0.1) {
      focusCoords.push({ lat: props.currentPos.lat, lng: props.currentPos.lng })
    }
    if (focusCoords.length < 4 && props.routeNodes.length > 0) {
      const sorted = [...props.routeNodes].sort(
        (a, b) =>
          Math.hypot(a.lat - props.currentPos.lat, a.lng - props.currentPos.lng) -
          Math.hypot(b.lat - props.currentPos.lat, b.lng - props.currentPos.lng),
      )
      for (const n of sorted.slice(0, 4)) {
        focusCoords.push({ lat: n.lat, lng: n.lng })
      }
    }
  }

  if (focusCoords.length === 0) {
    if (props.routeGeometry?.polyline && props.routeGeometry.polyline.length >= 2) {
      for (const [lat, lng] of props.routeGeometry.polyline) {
        if (Math.abs(lat) > 0.1 && Math.abs(lng) > 0.1) focusCoords.push({ lat, lng })
      }
    }
    for (const n of props.routeNodes) {
      if (Math.abs(n.lat) > 0.1 && Math.abs(n.lng) > 0.1) focusCoords.push({ lat: n.lat, lng: n.lng })
    }
    if (Math.abs(props.currentPos.lat) > 0.1) {
      focusCoords.push({ lat: props.currentPos.lat, lng: props.currentPos.lng })
    }
  }

  if (focusCoords.length === 0) {
    focusCoords.push({ lat: 30.05, lng: 101.96 }, { lat: 30.08, lng: 101.8 })
  }

  let minLat = Math.min(...focusCoords.map((c) => c.lat))
  let maxLat = Math.max(...focusCoords.map((c) => c.lat))
  let minLng = Math.min(...focusCoords.map((c) => c.lng))
  let maxLng = Math.max(...focusCoords.map((c) => c.lng))

  const minSpan = viewScope.value === 'track' ? 0.045 : 0.25
  if (maxLat - minLat < minSpan) {
    const mid = (minLat + maxLat) / 2
    minLat = mid - minSpan / 2
    maxLat = mid + minSpan / 2
  }
  if (maxLng - minLng < minSpan) {
    const mid = (minLng + maxLng) / 2
    minLng = mid - minSpan / 2
    maxLng = mid + minSpan / 2
  }

  const meanLatRad = (((minLat + maxLat) / 2) * Math.PI) / 180
  const cosLat = Math.max(0.35, Math.cos(meanLatRad))
  const spanX = (maxLng - minLng) * cosLat
  const spanY = maxLat - minLat

  const usableW = w - pad * 2
  const usableH = h - pad * 2
  const baseScale = Math.min(usableW / spanX, usableH / spanY)
  const effScale = baseScale * zoom.value

  const centerLng = (minLng + maxLng) / 2
  const centerLat = (centerLatCalc(minLat, maxLat))

  function centerLatCalc(a: number, b: number) {
    return (a + b) / 2
  }

  function project(lat: number, lng: number): { x: number; y: number } {
    const dx = (lng - centerLng) * cosLat * effScale
    const dy = (centerLat - lat) * effScale
    return {
      x: Number((w / 2 + dx + panX.value).toFixed(1)),
      y: Number((h / 2 + dy + panY.value).toFixed(1)),
    }
  }

  // 右下角 90px 比例尺代表的实际物理公里数（决定当前语义 LOD 层级）
  const degPer90Px = 90 / Math.max(1e-6, effScale)
  const kmPer90Px = degPer90Px * 111.32

  return { project, kmPer90Px, minLat, maxLat, minLng, maxLng }
})

/**
 * 四级语义缩放分层 (Semantic Zoom LOD)：
 * - L0 (>=180km / 90px): 宏观全国/全线级 —— 仅标注起终点、省会/大城、全线最高峰与当前车旁地标
 * - L1 (60~180km / 90px): 区域省际级 —— 增加核心高山垭口与重要住宿城镇
 * - L2 (18~60km / 90px): 路段州市级 —— 增加沿途观景台与普通县镇
 * - L3 (<18km / 90px): 局部战术详图 —— 展示全部隧道、桥梁、补给站与完整海拔标注
 */
const lodTier = computed<'L0' | 'L1' | 'L2' | 'L3'>(() => {
  const km = projection.value.kmPer90Px
  if (km >= 180) return 'L0'
  if (km >= 60) return 'L1'
  if (km >= 18) return 'L2'
  return 'L3'
})

const lodTierLabel = computed(() => {
  switch (lodTier.value) {
    case 'L0':
      return '宏观主城'
    case 'L1':
      return '区域垭口'
    case 'L2':
      return '路段节点'
    default:
      return '全量详图'
  }
})

function colorForPoint(alt: number, spd: number): string {
  if (colorMode.value === 'speed') {
    if (spd < 25) return '#fbbf24'
    if (spd < 70) return '#2dd4bf'
    return '#38bdf8'
  }
  if (alt >= 4200) return '#f87171'
  if (alt >= 3200) return '#fbbf24'
  if (alt >= 1800) return '#2dd4bf'
  return '#34d399'
}

const routePolylinePoints = computed(() => {
  const p = projection.value.project
  const geomPoly = props.routeGeometry?.polyline
  if (geomPoly && geomPoly.length >= 2) {
    return geomPoly
      .map(([lat, lng]) => {
        const pt = p(lat, lng)
        return `${pt.x},${pt.y}`
      })
      .join(' ')
  }
  return props.routeNodes
    .map((n) => {
      const pt = p(n.lat, n.lng)
      return `${pt.x},${pt.y}`
    })
    .join(' ')
})

const hasRealHighwayCurve = computed(() => props.routeGeometry?.source === 'amap_driving')

const routeSummaryBadge = computed(() => {
  const g = props.routeGeometry
  if (!g || !g.total_road_km) return ''
  const mins = Math.max(1, Math.round(g.total_duration_min || 0))
  const h = Math.floor(mins / 60)
  const m = mins % 60
  const etaStr = h > 0 ? `${h}h${m}m` : `${m}m`
  const srcLabel = g.source === 'amap_driving' ? '高德真实公路线' : '离线走廊路网'
  return `${srcLabel} · ${Math.round(g.total_road_km)} km · 约 ${etaStr}`
})

// 100% 本地纯离线中国省区、高原湖泊、大江与八大自驾国道底图矢量投影
const projectedBasemap = computed(() => {
  if (!showGeoBase.value) {
    return { provinces: [], lakes: [], rivers: [], corridors: [] }
  }
  const p = projection.value.project
  const h = SVG_H.value
  const inViewport = (pt: { x: number; y: number }, margin = 220) =>
    pt.x >= -margin && pt.x <= SVG_W + margin && pt.y >= -margin && pt.y <= h + margin

  const provinces = OFFLINE_PROVINCE_OUTLINES.map((prov) => {
    const pts = prov.ring.map(([lat, lng]) => p(lat, lng))
    const labelPt = p(prov.labelLat, prov.labelLng)
    const anyVis = pts.some((pt) => inViewport(pt, 360))
    return {
      id: prov.id,
      name: prov.name,
      points: pts.map((pt) => `${pt.x},${pt.y}`).join(' '),
      labelPt,
      showLabel: inViewport(labelPt, 20),
      visible: anyVis,
    }
  }).filter((x) => x.visible)

  const lakes = OFFLINE_LAKES.map((lk) => {
    const pts = lk.ring.map(([lat, lng]) => p(lat, lng))
    const centerPt = p(lk.center[0], lk.center[1])
    return {
      name: lk.name,
      points: pts.map((pt) => `${pt.x},${pt.y}`).join(' '),
      centerPt,
      visible: inViewport(centerPt, 120),
    }
  }).filter((x) => x.visible)

  const rivers = OFFLINE_RIVERS.map((rv) => {
    const pts = rv.path.map(([lat, lng]) => p(lat, lng))
    const midPt = pts[Math.floor(pts.length / 2)] || { x: -999, y: -999 }
    return {
      name: rv.name,
      points: pts.map((pt) => `${pt.x},${pt.y}`).join(' '),
      midPt,
      visible: pts.some((pt) => inViewport(pt, 180)),
    }
  }).filter((x) => x.visible)

  const corridors = OFFLINE_HIGHWAY_CORRIDORS.map((hw) => {
    const pts = hw.path.map(([lat, lng]) => p(lat, lng))
    const midPt = pts[Math.floor(pts.length / 2)] || { x: -999, y: -999 }
    return {
      code: hw.code,
      name: hw.name,
      points: pts.map((pt) => `${pt.x},${pt.y}`).join(' '),
      midPt,
      showShield: inViewport(midPt, -15),
      visible: pts.some((pt) => inViewport(pt, 180)),
    }
  }).filter((x) => x.visible)

  return { provinces, lakes, rivers, corridors }
})

const carProjected = computed(() => projection.value.project(props.currentPos.lat, props.currentPos.lng))

function eventIconFor(eventType: string): 'zap' | 'camera' | 'route' | 'flag' | 'chat' {
  switch (eventType) {
    case 'maneuver_highlight':
      return 'zap'
    case 'journal_snap':
      return 'camera'
    case 'route_change':
      return 'route'
    case 'departure':
    case 'milestone_pass':
      return 'flag'
    default:
      return 'chat'
  }
}

function eventPriorityFor(e: MapEventPin): number {
  if (selectedPin.value?.id === e.id) return 100
  if (e.event_type === 'route_change') return 85
  if (e.event_type === 'journal_snap' || e.has_photo || e.thumb_data_url) return 80
  if (e.event_type === 'maneuver_highlight') return 75
  if (e.event_type === 'departure') return 65
  return 45
}

// 事件时间轴图钉按当前缩放比例尺做屏幕像素空间聚合，杜绝几十个圆点糊成一团
const clusteredEventPins = computed<EventClusterItem[]>(() => {
  const p = projection.value.project
  const h = SVG_H.value
  const tier = lodTier.value
  const clusterRadiusPx = tier === 'L0' ? 38 : tier === 'L1' ? 30 : tier === 'L2' ? 22 : 15

  const rawPins = validEvents.value
    .slice(0, 80)
    .map((e) => ({
      ...e,
      pt: p(e.lat, e.lng),
      icon: eventIconFor(e.event_type),
      prio: eventPriorityFor(e),
    }))
    .filter((item) => item.pt.x >= -24 && item.pt.x <= SVG_W + 24 && item.pt.y >= -24 && item.pt.y <= h + 24)
    .sort((a, b) => b.prio - a.prio)

  const clusters: EventClusterItem[] = []
  for (const item of rawPins) {
    let matched: EventClusterItem | null = null
    let bestDist = Infinity
    for (const c of clusters) {
      const d = Math.hypot(item.pt.x - c.pt.x, item.pt.y - c.pt.y)
      if (d <= clusterRadiusPx && d < bestDist) {
        matched = c
        bestDist = d
      }
    }
    if (matched) {
      matched.members.push(item)
      matched.count = matched.members.length
      if (Math.hypot(item.lat - matched.lead.lat, item.lng - matched.lead.lng) > 0.0015) {
        matched.sameSpot = false
      }
    } else {
      clusters.push({
        key: `cl_${item.id}`,
        pt: { x: item.pt.x, y: item.pt.y },
        lead: item,
        members: [item],
        count: 1,
        sameSpot: true,
      })
    }
  }
  return clusters
})

function conciseLandmarkName(rawName: string, tier: 'L0' | 'L1' | 'L2' | 'L3'): string {
  if (tier === 'L3') return rawName
  // 去掉括号补充说明（如 "(G318全线最高点)"、"(天空之城)"、"(雨城)"）
  let s = rawName.replace(/\s*[\(（][^\)）]*[\)）]/g, '').trim()
  if (s.includes('/')) {
    s = s.split('/')[0].trim()
  }
  if (s.includes('与')) {
    const parts = s.split('与').map((x) => x.trim()).filter(Boolean)
    const townPart = parts.find((p) => /[市县镇]$/.test(p) && p.length <= 5)
    s = townPart || parts[0]
  }
  if (tier === 'L0') {
    s = s
      .replace(/布达拉宫广场$/, '')
      .replace(/国际小镇$/, '小镇')
      .replace(/观景台$/, '')
      .replace(/垭口$/, '')
    if (s.length > 5) s = s.slice(0, 5)
  } else if (tier === 'L1') {
    s = s.replace(/国际小镇$/, '小镇').replace(/观景台$/, '')
    if (s.length > 7) s = s.slice(0, 7)
  }
  return s
}

function formatNodeLabel(node: RouteNodeItem, tier: 'L0' | 'L1' | 'L2' | 'L3'): string {
  const short = conciseLandmarkName(node.name, tier)
  if (tier === 'L0') {
    // 宏观视角仅对 >=3500m 高原关键垭口附带海拔数字，城市名极简清爽
    return node.altitude_m >= 3500 && node.category === 'pass'
      ? `${short} ${node.altitude_m}m`
      : short
  }
  if (tier === 'L1') {
    return node.altitude_m >= 2500 ? `${short} ${node.altitude_m}m` : short
  }
  return `${short} (${node.altitude_m}m)`
}

function estimateSvgTextWidth(text: string, fontPx = 11): number {
  let w = 0
  for (const ch of text) {
    w += ch.charCodeAt(0) > 255 ? fontPx * 1.04 : fontPx * 0.6
  }
  return Math.ceil(w)
}

function rectsOverlap(a: ScreenRect, b: ScreenRect): boolean {
  return !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2)
}

/**
 * 四级语义 LOD + 优先级排序 + 四方向候选锚点二维矩形碰撞避让引擎：
 * 确保任何缩放倍率下起终点、当前位置、关键城池与高海拔垭口层次分明、绝不重叠。
 */
const visibleRouteNodes = computed(() => {
  const nodes = props.routeNodes
  if (!nodes || nodes.length === 0) return []
  const p = projection.value.project
  const h = SVG_H.value
  const tier = lodTier.value

  const firstId = nodes[0].id
  const lastId = nodes[nodes.length - 1].id
  let highestPassId = -1
  let maxAlt = -1
  let nearestCarNodeId = -1
  let minCarDist = Infinity

  for (const n of nodes) {
    if (n.altitude_m > maxAlt) {
      maxAlt = n.altitude_m
      highestPassId = n.id
    }
    if (Math.abs(props.currentPos.lat) > 0.1) {
      const d = Math.hypot(n.lat - props.currentPos.lat, n.lng - props.currentPos.lng)
      if (d < minCarDist) {
        minCarDist = d
        nearestCarNodeId = n.id
      }
    }
  }

  function getNodePriority(n: RouteNodeItem): number {
    if (n.id === firstId || n.id === lastId) return 100
    if (n.id === nearestCarNodeId) return 96
    if (n.id === highestPassId) return 92
    if (n.category === 'city') return 84
    if (n.category === 'pass' && (n.altitude_m >= 4500 || n.winter_ice_risk === 'extreme')) return 75
    if (n.category === 'pass') return 68
    if (n.category === 'town') return 58
    if (n.category === 'viewpoint') return 48
    return 34
  }

  function isEligibleForLabel(n: RouteNodeItem, prio: number): boolean {
    if (tier === 'L3') return true
    if (tier === 'L2') return prio >= 48 // city, pass, town, viewpoint
    if (tier === 'L1') return prio >= 58 // 起终点、最高峰、车旁、city、pass、town
    // L0 宏观总览：起终点、车旁、最高峰、核心城市，以及重要垭口/重镇（由二维碰撞自动均匀抽稀）
    return prio >= 68 || (n.category === 'town' && n.altitude_m >= 2700)
  }

  function isDotVisible(n: RouteNodeItem, prio: number): boolean {
    if (tier === 'L0') {
      return prio >= 58 || Boolean(n.visited_at)
    }
    return true
  }

  const inView = nodes
    .map((n) => {
      const pt = p(n.lat, n.lng)
      const prio = getNodePriority(n)
      return {
        ...n,
        pt,
        prio,
        dotVisible: isDotVisible(n, prio),
        eligible: isEligibleForLabel(n, prio),
      }
    })
    .filter(
      (m) =>
        m.dotVisible &&
        m.pt.x >= -30 &&
        m.pt.x <= SVG_W + 30 &&
        m.pt.y >= -20 &&
        m.pt.y <= h + 20,
    )

  // 1) 固定 UI 浮层、车辆光标与聚合图钉的紧致核心禁区（不含地标自身圆点，杜绝自身圆点误拦自身文字！）
  const iconObstacles: ScreenRect[] = [
    { x1: 0, y1: 0, x2: 310, y2: 32 }, // 左上角图例
    { x1: SVG_W - 240, y1: h - 30, x2: SVG_W, y2: h }, // 右下角比例尺
  ]
  if (routeSummaryBadge.value) {
    iconObstacles.push({ x1: 0, y1: h - 30, x2: 305, y2: h }) // 左下角路线摘要
  }
  const car = carProjected.value
  if (car.x >= 0 && car.x <= SVG_W && car.y >= 0 && car.y <= h) {
    iconObstacles.push({ x1: car.x - 12, y1: car.y - 12, x2: car.x + 12, y2: car.y + 12 })
  }
  for (const cl of clusteredEventPins.value) {
    const r = cl.count > 1 ? 12 : 9
    iconObstacles.push({ x1: cl.pt.x - r, y1: cl.pt.y - r, x2: cl.pt.x + r, y2: cl.pt.y + r })
  }

  // 2) 已成功排布的文字框与已标字节点的圆点（排布下一个节点时跳过自身圆点）
  const placedTextRects: ScreenRect[] = []
  const placedDotCenters: Array<{ id: number; x: number; y: number }> = []

  const gapX = tier === 'L0' ? 18 : tier === 'L1' ? 9 : 4
  const gapY = tier === 'L0' ? 8 : tier === 'L1' ? 4 : 2
  const fontPx = tier === 'L0' ? 11.5 : 10.8

  function expandRect(r: ScreenRect, gx: number, gy: number): ScreenRect {
    return { x1: r.x1 - gx, y1: r.y1 - gy, x2: r.x2 + gx, y2: r.y2 + gy }
  }

  function makeCandidate(
    nx: number,
    ny: number,
    dx: number,
    dy: number,
    anchor: 'start' | 'middle' | 'end',
    textW: number,
    textH: number,
  ) {
    const lx = nx + dx
    const ly = ny + dy
    const x1 = anchor === 'start' ? lx : anchor === 'end' ? lx - textW : lx - textW / 2
    const x2 = x1 + textW
    const y1 = ly - textH + 3
    const y2 = ly + 3
    return { lx, ly, anchor, rect: { x1, y1, x2, y2 } }
  }

  const placementById = new Map<
    number,
    { showLabel: boolean; labelText: string; lx: number; ly: number; anchor: 'start' | 'middle' | 'end' }
  >()

  // 按地图学重要性从高到低依次排布文字
  const sortedForLabel = [...inView].filter((m) => m.eligible).sort((a, b) => b.prio - a.prio)

  for (const m of sortedForLabel) {
    const labelText = formatNodeLabel(m, tier)
    const textW = estimateSvgTextWidth(labelText, fontPx)
    const textH = 13
    const nx = m.pt.x
    const ny = m.pt.y

    // 8 个候选锚点：优先紧贴圆点四向；若该点正好压着车辆箭头或事件聚合泡（如起点西安/康定），自动退至外圈四向
    const candidates = [
      makeCandidate(nx, ny, 8, 4, 'start', textW, textH),
      makeCandidate(nx, ny, 0, -8, 'middle', textW, textH),
      makeCandidate(nx, ny, -8, 4, 'end', textW, textH),
      makeCandidate(nx, ny, 0, 15, 'middle', textW, textH),
      makeCandidate(nx, ny, 19, 4, 'start', textW, textH),
      makeCandidate(nx, ny, 0, -18, 'middle', textW, textH),
      makeCandidate(nx, ny, -19, 4, 'end', textW, textH),
      makeCandidate(nx, ny, 0, 24, 'middle', textW, textH),
    ]

    let chosen: (typeof candidates)[0] | null = null
    for (const cand of candidates) {
      const inBounds =
        cand.rect.x1 >= 5 &&
        cand.rect.x2 <= SVG_W - 5 &&
        cand.rect.y1 >= 5 &&
        cand.rect.y2 <= h - 5
      if (!inBounds) continue

      const hitIcon = iconObstacles.some((obs) => rectsOverlap(cand.rect, obs))
      if (hitIcon) continue

      const paddedCand = expandRect(cand.rect, gapX, gapY)
      const hitText = placedTextRects.some((prev) => rectsOverlap(paddedCand, prev))
      if (hitText) continue

      const hitOtherDot = placedDotCenters.some(
        (d) =>
          d.id !== m.id &&
          rectsOverlap(cand.rect, { x1: d.x - 4, y1: d.y - 4, x2: d.x + 4, y2: d.y + 4 }),
      )
      if (hitOtherDot) continue

      chosen = cand
      break
    }

    if (chosen) {
      placedTextRects.push(chosen.rect)
      placedDotCenters.push({ id: m.id, x: nx, y: ny })
      placementById.set(m.id, {
        showLabel: true,
        labelText,
        lx: Number(chosen.lx.toFixed(1)),
        ly: Number(chosen.ly.toFixed(1)),
        anchor: chosen.anchor,
      })
    }
  }

  return inView.map((m) => {
    const placed = placementById.get(m.id)
    return {
      ...m,
      isMajor: m.prio >= 84,
      showLabel: Boolean(placed?.showLabel),
      labelText: placed?.labelText || `${m.name} (${m.altitude_m}m)`,
      lx: placed?.lx ?? m.pt.x + 7,
      ly: placed?.ly ?? m.pt.y + 4,
      anchor: placed?.anchor ?? ('start' as const),
    }
  })
})

const coloredTrackSegments = computed(() => {
  const pts = props.trackPoints
  if (pts.length < 2) return []
  const p = projection.value.project
  const segs: Array<{ x1: number; y1: number; x2: number; y2: number; color: string }> = []
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1]
    const b = pts[i]
    if (Math.hypot(b.lat - a.lat, b.lng - a.lng) > 0.45) continue
    const p1 = p(a.lat, a.lng)
    const p2 = p(b.lat, b.lng)
    segs.push({
      x1: p1.x,
      y1: p1.y,
      x2: p2.x,
      y2: p2.y,
      color: colorForPoint((a.alt + b.alt) / 2, (a.spd + b.spd) / 2),
    })
  }
  return segs
})

const hoveredTrackPoint = computed(() => {
  if (hoveredTrackIdx.value === null) return null
  const pt = props.trackPoints[hoveredTrackIdx.value]
  if (!pt) return null
  return {
    ...pt,
    mapPt: projection.value.project(pt.lat, pt.lng),
  }
})

// 下方海拔 & 车速联动剖面图（若轨迹点不足 2 个，自动使用规划路书海拔剖面预热展示）
const profileSeries = computed(() => {
  if (props.trackPoints.length >= 2) {
    return {
      isRoutePreview: false,
      items: props.trackPoints.map((p, idx) => ({
        idx,
        alt: p.alt,
        spd: p.spd,
        label: `${p.cum_km}km · ${p.ts.slice(11, 19) || ''}`,
      })),
    }
  }
  return {
    isRoutePreview: true,
    items: props.routeNodes.map((n, idx) => ({
      idx,
      alt: n.altitude_m,
      spd: 0,
      label: n.name,
    })),
  }
})

const profileSvg = computed(() => {
  const list = profileSeries.value.items
  const w = 800
  const h = 84
  if (list.length < 2) return { altArea: '', altLine: '', spdLine: '', minA: 0, maxA: 0 }
  const alts = list.map((x) => x.alt)
  const minA = Math.min(...alts)
  const maxA = Math.max(...alts)
  const spanA = Math.max(120, maxA - minA)
  const maxSpd = Math.max(80, ...list.map((x) => x.spd))

  const altCoords = list.map((item, i) => {
    const x = (i / (list.length - 1)) * w
    const y = h - 10 - ((item.alt - minA) / spanA) * (h - 22)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })
  const spdCoords = list.map((item, i) => {
    const x = (i / (list.length - 1)) * w
    const y = h - 10 - (item.spd / maxSpd) * (h - 24)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })

  const altLine = `M ${altCoords.join(' L ')}`
  const altArea = `${altLine} L ${w},${h - 6} L 0,${h - 6} Z`
  const spdLine = profileSeries.value.isRoutePreview ? '' : `M ${spdCoords.join(' L ')}`
  return { altArea, altLine, spdLine, minA: Math.round(minA), maxA: Math.round(maxA) }
})

/**
 * 以指定 SVG 坐标 (anchorX, anchorY) 为锚点平滑缩放，保持目标位置不漂移
 */
function zoomAroundSvgPoint(nextZoomRaw: number, anchorX = SVG_W / 2, anchorY = SVG_H.value / 2) {
  const clamped = Math.min(24, Math.max(0.55, Number(nextZoomRaw.toFixed(2))))
  const k = clamped / zoom.value
  if (Math.abs(k - 1) < 1e-4) return
  const halfW = SVG_W / 2
  const halfH = SVG_H.value / 2
  panX.value = Number(((anchorX - halfW) * (1 - k) + panX.value * k).toFixed(1))
  panY.value = Number(((anchorY - halfH) * (1 - k) + panY.value * k).toFixed(1))
  zoom.value = clamped
}

function zoomByToolbar(factor: number) {
  const cx = SVG_W / 2
  const cy = SVG_H.value / 2
  if (factor > 1 && visibleRouteNodes.value.length > 0) {
    let nearest = visibleRouteNodes.value[0]
    let minD = Infinity
    for (const n of visibleRouteNodes.value) {
      const d = Math.hypot(n.pt.x - cx, n.pt.y - cy)
      if (d < minD) {
        minD = d
        nearest = n
      }
    }
    if (minD > 48) {
      centerAndZoomToSvgPoint(nearest.pt.x, nearest.pt.y, factor)
      return
    }
  }
  zoomAroundSvgPoint(zoom.value * factor, cx, cy)
}

/**
 * 将某个当前屏幕点 (targetX, targetY) 居中并放大 factor 倍
 */
function centerAndZoomToSvgPoint(targetX: number, targetY: number, factor = 2.3) {
  const clamped = Math.min(24, Math.max(0.55, Number((zoom.value * factor).toFixed(2))))
  const k = clamped / zoom.value
  const halfW = SVG_W / 2
  const halfH = SVG_H.value / 2
  panX.value = Number(((halfW + panX.value - targetX) * k).toFixed(1))
  panY.value = Number(((halfH + panY.value - targetY) * k).toFixed(1))
  zoom.value = clamped
}

function eventToSvgCoords(ev: MouseEvent): { x: number; y: number } {
  const el = ev.currentTarget as HTMLElement | null
  if (!el) return { x: SVG_W / 2, y: SVG_H.value / 2 }
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return { x: SVG_W / 2, y: SVG_H.value / 2 }
  return {
    x: ((ev.clientX - rect.left) / rect.width) * SVG_W,
    y: ((ev.clientY - rect.top) / rect.height) * SVG_H.value,
  }
}

function onMapWheel(ev: WheelEvent) {
  ev.preventDefault()
  const pt = eventToSvgCoords(ev)
  const factor = ev.deltaY < 0 ? 1.26 : 0.79
  zoomAroundSvgPoint(zoom.value * factor, pt.x, pt.y)
}

function onMapDblClick(ev: MouseEvent) {
  const pt = eventToSvgCoords(ev)
  zoomAroundSvgPoint(zoom.value * 1.85, pt.x, pt.y)
}

function onPointerDown(ev: PointerEvent) {
  dragging = true
  pointerMoved = false
  dragStartX = ev.clientX
  dragStartY = ev.clientY
  panOriginX = panX.value
  panOriginY = panY.value
}

function onPointerMove(ev: PointerEvent) {
  if (!dragging) return
  const dx = ev.clientX - dragStartX
  const dy = ev.clientY - dragStartY
  if (Math.hypot(dx, dy) > 3) pointerMoved = true
  panX.value = panOriginX + dx
  panY.value = panOriginY + dy
}

function onPointerUp() {
  dragging = false
}

function resetView() {
  zoom.value = 1
  panX.value = 0
  panY.value = 0
  selectedPin.value = null
  selectedClusterMembers.value = []
  hoveredNode.value = null
}

function onProfileHover(ev: MouseEvent) {
  if (props.trackPoints.length < 2) return
  const rect = (ev.currentTarget as HTMLElement).getBoundingClientRect()
  if (rect.width <= 0) return
  const ratio = Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width))
  hoveredTrackIdx.value = Math.round(ratio * (props.trackPoints.length - 1))
}

function handleClusterClick(cluster: EventClusterItem) {
  if (pointerMoved) return
  // 多事件聚合点且非同坐标叠加、尚未放到最大时：点击平滑放大展开该片区
  if (cluster.count > 1 && !cluster.sameSpot && zoom.value < 14) {
    centerAndZoomToSvgPoint(cluster.pt.x, cluster.pt.y, 2.35)
    return
  }
  selectedClusterMembers.value = cluster.members
  selectedClusterIdx.value = 0
  selectedPin.value = cluster.lead
  emit('selectEvent', cluster.lead)
}

function stepClusterEvent(delta: number) {
  const list = selectedClusterMembers.value
  if (list.length <= 1) return
  const next = (selectedClusterIdx.value + delta + list.length) % list.length
  selectedClusterIdx.value = next
  selectedPin.value = list[next]
  emit('selectEvent', list[next])
}

function handleNodeClick(node: RouteNodeItem & { pt: { x: number; y: number } }) {
  if (pointerMoved) return
  hoveredNode.value = node
  if (lodTier.value === 'L0' || lodTier.value === 'L1') {
    centerAndZoomToSvgPoint(node.pt.x, node.pt.y, 2.2)
  }
}

const formattedScale = computed(() => {
  const km = projection.value.kmPer90Px
  if (km >= 10) return `${Math.round(km)} km`
  if (km >= 1) return `${km.toFixed(1)} km`
  return `${Math.round(km * 1000)} m`
})
</script>

<template>
  <div class="footprint-card">
    <!-- 顶部视野与图层切换栏 -->
    <div class="fp-toolbar">
      <div class="fp-group">
        <button
          class="fp-pill"
          :class="{ active: viewScope === 'track' }"
          @click="viewScope = 'track'"
        >
          <HudIcon name="navigation" :size="13" />
          <span>实时足迹特写</span>
        </button>
        <button
          class="fp-pill"
          :class="{ active: viewScope === 'route' }"
          @click="viewScope = 'route'"
        >
          <HudIcon name="map" :size="13" />
          <span>全线规划总览</span>
        </button>
      </div>

      <div class="fp-group">
        <button
          class="fp-pill"
          :class="{ active: showGeoBase }"
          title="切换 100% 本地离线中国省界、高原湖泊江河与国道走廊地理底图"
          @click="showGeoBase = !showGeoBase"
        >
          <HudIcon name="globe" :size="13" />
          <span>底图</span>
        </button>
        <button
          class="fp-pill"
          :class="{ active: colorMode === 'altitude' }"
          @click="colorMode = 'altitude'"
        >
          <HudIcon name="mountain" :size="13" />
          <span>海拔</span>
        </button>
        <button
          class="fp-pill"
          :class="{ active: colorMode === 'speed' }"
          @click="colorMode = 'speed'"
        >
          <HudIcon name="zap" :size="13" />
          <span>车速</span>
        </button>
        <button class="fp-icon-btn" title="放大（逐级展开更多地标）" @click="zoomByToolbar(1.45)">＋</button>
        <button class="fp-icon-btn" title="缩小（自动抽稀次要地标）" @click="zoomByToolbar(1 / 1.45)">－</button>
        <button class="fp-icon-btn" title="居中复位" @click="resetView">复位</button>
      </div>
    </div>

    <!-- 核心离线矢量雷达足迹画布 -->
    <div
      class="fp-canvas-wrap"
      @wheel="onMapWheel"
      @dblclick="onMapDblClick"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointerleave="onPointerUp"
    >
      <svg :viewBox="`0 0 ${SVG_W} ${SVG_H}`" class="fp-svg">
        <defs>
          <pattern id="tacticalGrid" width="64" height="64" patternUnits="userSpaceOnUse">
            <path d="M 64 0 L 0 0 0 64" fill="none" stroke="rgba(148, 163, 184, 0.08)" stroke-width="1" />
          </pattern>
          <radialGradient id="carPulseGrad">
            <stop offset="0%" stop-color="#2dd4bf" stop-opacity="0.55" />
            <stop offset="100%" stop-color="#2dd4bf" stop-opacity="0" />
          </radialGradient>
        </defs>

        <rect width="100%" height="100%" fill="url(#tacticalGrid)" />

        <!-- 0. 100% 离线中国省界轮廓、高原湖泊水系与八大自驾国道底图 -->
        <g v-if="showGeoBase" class="offline-basemap-layer">
          <g v-for="prov in projectedBasemap.provinces" :key="`prov_${prov.id}`">
            <polygon
              :points="prov.points"
              fill="rgba(15, 23, 42, 0.24)"
              stroke="rgba(148, 163, 184, 0.2)"
              stroke-width="1.1"
              stroke-dasharray="4 3"
            />
            <text
              v-if="prov.showLabel"
              :x="prov.labelPt.x"
              :y="prov.labelPt.y"
              text-anchor="middle"
              class="prov-watermark"
            >
              {{ prov.name }}
            </text>
          </g>

          <polyline
            v-for="rv in projectedBasemap.rivers"
            :key="`rv_${rv.name}`"
            :points="rv.points"
            fill="none"
            stroke="rgba(56, 189, 248, 0.18)"
            stroke-width="1.5"
            stroke-dasharray="5 3"
          />

          <g v-for="lk in projectedBasemap.lakes" :key="`lk_${lk.name}`">
            <polygon
              :points="lk.points"
              fill="rgba(34, 211, 238, 0.16)"
              stroke="rgba(56, 189, 248, 0.36)"
              stroke-width="1"
            />
            <text
              v-if="lodTier !== 'L0' || lk.name === '青海湖' || lk.name === '纳木错'"
              :x="lk.centerPt.x"
              :y="lk.centerPt.y + 3"
              text-anchor="middle"
              class="lake-label"
            >
              {{ lk.name }}
            </text>
          </g>

          <g v-for="hw in projectedBasemap.corridors" :key="`hw_${hw.code}`">
            <polyline
              :points="hw.points"
              fill="none"
              stroke="rgba(148, 163, 184, 0.16)"
              stroke-width="1.4"
            />
            <text
              v-if="hw.showShield"
              :x="hw.midPt.x"
              :y="hw.midPt.y - 4"
              text-anchor="middle"
              class="hw-shield-label"
            >
              {{ hw.code }}
            </text>
          </g>
        </g>

        <!-- 1. 规划公路导航曲线 -->
        <polyline
          v-if="routePolylinePoints"
          :points="routePolylinePoints"
          fill="none"
          :stroke="hasRealHighwayCurve ? 'rgba(56, 189, 248, 0.56)' : 'rgba(56, 189, 248, 0.32)'"
          :stroke-width="hasRealHighwayCurve ? 2.5 : 2.1"
          :stroke-dasharray="hasRealHighwayCurve ? 'none' : '6 5'"
          stroke-linejoin="round"
          stroke-linecap="round"
        />

        <!-- 2. 实际已行驶高密 GPS 足迹（置于地标文字底层，保证文字永不被轨迹线遮挡） -->
        <g stroke-linecap="round">
          <line
            v-for="(seg, idx) in coloredTrackSegments"
            :key="`seg_${idx}`"
            :x1="seg.x1"
            :y1="seg.y1"
            :x2="seg.x2"
            :y2="seg.y2"
            :stroke="seg.color"
            stroke-width="3.8"
          />
        </g>

        <!-- 3. 四级缩放分层路书地标节点（带描边光晕与四向防重叠排布，悬停/点击可看任意圆点详情或放大） -->
        <g
          v-for="node in visibleRouteNodes"
          :key="`rn_${node.id}`"
          class="route-node-group"
          @mouseenter="hoveredNode = node"
          @mouseleave="hoveredNode = null"
          @click.stop="handleNodeClick(node)"
        >
          <circle
            :cx="node.pt.x"
            :cy="node.pt.y"
            :r="node.isMajor ? 5.2 : node.showLabel ? 4.2 : 2.8"
            :fill="
              node.visited_at
                ? '#34d399'
                : node.winter_ice_risk === 'extreme'
                  ? '#f87171'
                  : node.isMajor
                    ? '#38bdf8'
                    : '#64748b'
            "
            stroke="#060911"
            stroke-width="1.6"
          />
          <text
            v-if="node.showLabel"
            :x="node.lx"
            :y="node.ly"
            :text-anchor="node.anchor"
            class="node-label"
            :class="{ major: node.isMajor }"
          >
            {{ node.labelText }}
          </text>
        </g>

        <!-- 4. 按缩放聚合的事件时间轴图钉（聚合态点击自动放大展开，单点点击查看详情） -->
        <g
          v-for="cl in clusteredEventPins"
          :key="cl.key"
          class="event-pin"
          @click.stop="handleClusterClick(cl)"
        >
          <circle
            :cx="cl.pt.x"
            :cy="cl.pt.y"
            :r="cl.count > 1 ? 12 : 10"
            :fill="
              selectedPin && cl.members.some((m) => m.id === selectedPin?.id)
                ? 'rgba(251, 191, 36, 0.36)'
                : cl.count > 1
                  ? 'rgba(14, 116, 144, 0.92)'
                  : 'rgba(15, 23, 42, 0.92)'
            "
            :stroke="
              selectedPin && cl.members.some((m) => m.id === selectedPin?.id)
                ? '#fbbf24'
                : cl.count > 1
                  ? '#2dd4bf'
                  : '#38bdf8'
            "
            stroke-width="1.6"
          />
          <!-- 矢量几何事件图标（零 Emoji 贴纸） -->
          <g
            :transform="`translate(${cl.pt.x}, ${cl.pt.y})`"
            fill="none"
            stroke="#e2e8f0"
            stroke-width="1.5"
            stroke-linecap="round"
            stroke-linejoin="round"
            pointer-events="none"
          >
            <polygon v-if="cl.lead.icon === 'zap'" points="1,-5.5 -4,0.8 0.2,0.8 -1,5.5 4,-0.8 -0.2,-0.8" fill="#fde68a" stroke="#fde68a" stroke-width="0.6" />
            <g v-else-if="cl.lead.icon === 'camera'">
              <rect x="-5" y="-3.2" width="10" height="7" rx="1.4" />
              <circle cx="0" cy="0.3" r="1.8" />
            </g>
            <polygon v-else-if="cl.lead.icon === 'route'" points="-4.5,1 4.5,-4.2 0.8,4.5 -0.6,1.2" />
            <polygon v-else-if="cl.lead.icon === 'flag'" points="-3.5,5 -3.5,-4.5 4.2,-1.8 -3.5,1" />
            <path v-else d="M-4.2,-3.5h8.4a1,1 0 0 1 1,1v4.2a1,1 0 0 1 -1,1h-5.2l-2.6,2.1v-2.1h-0.6a1,1 0 0 1 -1,-1v-4.2a1,1 0 0 1 1,-1z" />
          </g>
          <!-- 聚合数量微标 -->
          <g v-if="cl.count > 1" :transform="`translate(${cl.pt.x + 9}, ${cl.pt.y - 9})`">
            <rect x="-8" y="-6.5" width="16" height="13" rx="6.5" fill="#f59e0b" stroke="#060911" stroke-width="1.2" />
            <text x="0" y="3" text-anchor="middle" class="cluster-count">{{ cl.count > 99 ? '99' : cl.count }}</text>
          </g>
        </g>

        <!-- 5. 剖面图悬停联动游标 -->
        <g v-if="hoveredTrackPoint">
          <circle
            :cx="hoveredTrackPoint.mapPt.x"
            :cy="hoveredTrackPoint.mapPt.y"
            r="12"
            fill="none"
            stroke="#fbbf24"
            stroke-width="2.2"
            stroke-dasharray="3 2"
          />
          <circle :cx="hoveredTrackPoint.mapPt.x" :cy="hoveredTrackPoint.mapPt.y" r="4.5" fill="#fbbf24" />
        </g>

        <!-- 6. 当前车辆实时位置与航向角脉冲光标 -->
        <g :transform="`translate(${carProjected.x}, ${carProjected.y})`">
          <circle r="20" fill="url(#carPulseGrad)" pointer-events="none" />
          <g :transform="`rotate(${currentPos.heading_deg || 0})`">
            <polygon points="0,-11 7,8 0,4 -7,8" fill="#2dd4bf" stroke="#090a0f" stroke-width="1.5" />
          </g>
        </g>
      </svg>

      <!-- 左上角颜色图例 -->
      <div class="fp-legend">
        <template v-if="colorMode === 'altitude'">
          <span class="lg-dot" style="background: #34d399"></span>&lt;1.8km
          <span class="lg-dot" style="background: #2dd4bf"></span>1.8-3.2km
          <span class="lg-dot" style="background: #fbbf24"></span>3.2-4.2km
          <span class="lg-dot" style="background: #f87171"></span>&ge;4.2km
        </template>
        <template v-else>
          <span class="lg-dot" style="background: #fbbf24"></span>&lt;25km/h
          <span class="lg-dot" style="background: #2dd4bf"></span>25-70km/h
          <span class="lg-dot" style="background: #38bdf8"></span>&gt;70km/h
        </template>
      </div>

      <!-- 悬停任意折叠地标圆点时的右上角轻量提示胶囊 -->
      <div v-if="hoveredNode && !selectedPin" class="node-hover-pill tabular-nums">
        <HudIcon name="satellite" :size="12" />
        <strong>{{ hoveredNode.name }}</strong> · 海拔 {{ hoveredNode.altitude_m }}m
        <small v-if="lodTier === 'L0' || lodTier === 'L1'">（点击放大）</small>
      </div>

      <!-- 左下角真实公路里程 & ETA 缓存徽标 -->
      <div v-if="routeSummaryBadge" class="fp-route-badge tabular-nums">
        <HudIcon name="waypoint" :size="12" />
        <span>{{ routeSummaryBadge }}</span>
      </div>

      <!-- 右下角当前 LOD 层级与比例尺徽标 -->
      <div class="fp-scale tabular-nums">
        <span class="lod-tag">{{ lodTierLabel }}</span>
        <span>轨迹 {{ trackPoints.length }} · 事件 {{ validEvents.length }}</span>
        <div class="scale-bar">
          <span>{{ formattedScale }}</span>
        </div>
      </div>

      <!-- 地图内嵌非阻塞事件浮窗（支持同位置多事件前后翻页） -->
      <div v-if="selectedPin" class="pin-popover" @pointerdown.stop>
        <div class="pop-head">
          <strong>{{ stripEmoji(selectedPin.title) }}</strong>
          <div class="pop-actions">
            <template v-if="selectedClusterMembers.length > 1">
              <button class="pop-step" @click="stepClusterEvent(-1)">◀</button>
              <span class="pop-idx tabular-nums">
                {{ selectedClusterIdx + 1 }}/{{ selectedClusterMembers.length }}
              </span>
              <button class="pop-step" @click="stepClusterEvent(1)">▶</button>
            </template>
            <button class="pop-close" @click="selectedPin = null">✕</button>
          </div>
        </div>
        <div class="pop-meta">
          Day{{ selectedPin.trip_day }} · {{ selectedPin.event_time.slice(11, 16) }} · @{{ selectedPin.location_name }} ({{ selectedPin.altitude_m }}m)
        </div>
        <img
          v-if="selectedPin.thumb_data_url || selectedPin.photo_url"
          :src="selectedPin.thumb_data_url || selectedPin.photo_url"
          alt="事件照片"
          class="pop-img"
        />
        <div class="pop-sum">{{ selectedPin.summary }}</div>
      </div>
    </div>

    <!-- 下方海拔 & 车速双轴联动剖面曲线 -->
    <div
      class="profile-strip"
      @mousemove="onProfileHover"
      @mouseleave="hoveredTrackIdx = null"
    >
      <div class="prof-header tabular-nums">
        <span class="prof-title">
          {{ profileSeries.isRoutePreview ? '规划路线海拔剖面预览' : '实测海拔 & 车速联动剖面（滑动对位轨迹）' }}
        </span>
        <span v-if="hoveredTrackPoint" class="prof-hover-readout">
          {{ hoveredTrackPoint.cum_km }}km ｜ {{ Math.round(hoveredTrackPoint.alt) }}m ｜ {{ Math.round(hoveredTrackPoint.spd) }}km/h ｜ {{ hoveredTrackPoint.ts.slice(11, 19) }}
        </span>
        <span v-else class="prof-range">
          海拔 {{ profileSvg.minA }}m ~ {{ profileSvg.maxA }}m
        </span>
      </div>

      <svg v-if="profileSvg.altLine" viewBox="0 0 800 84" class="prof-svg" preserveAspectRatio="none">
        <defs>
          <linearGradient id="fpAltFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#2dd4bf" stop-opacity="0.34" />
            <stop offset="100%" stop-color="#2dd4bf" stop-opacity="0.02" />
          </linearGradient>
        </defs>
        <path :d="profileSvg.altArea" fill="url(#fpAltFill)" />
        <path :d="profileSvg.altLine" fill="none" stroke="#2dd4bf" stroke-width="2.2" />
        <path
          v-if="profileSvg.spdLine"
          :d="profileSvg.spdLine"
          fill="none"
          stroke="#38bdf8"
          stroke-width="1.4"
          stroke-dasharray="4 3"
          opacity="0.82"
        />
        <line
          v-if="hoveredTrackIdx !== null && trackPoints.length > 1"
          :x1="(hoveredTrackIdx / (trackPoints.length - 1)) * 800"
          y1="0"
          :x2="(hoveredTrackIdx / (trackPoints.length - 1)) * 800"
          y2="84"
          stroke="#fbbf24"
          stroke-width="1.8"
        />
      </svg>
    </div>
  </div>
</template>

<style scoped>
.footprint-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 11px 13px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fp-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.fp-group {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.fp-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: rgba(15, 23, 42, 0.85);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 8px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.fp-pill.active {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.52);
}

.fp-icon-btn {
  background: rgba(20, 28, 43, 0.9);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 7px;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 800;
  cursor: pointer;
}

.fp-icon-btn:hover {
  border-color: #2dd4bf;
  color: #ffffff;
}

.fp-canvas-wrap {
  position: relative;
  width: 100%;
  background: #060911;
  border: 1px solid rgba(56, 189, 248, 0.18);
  border-radius: 12px;
  overflow: hidden;
  cursor: grab;
  touch-action: none;
}

.fp-canvas-wrap:active {
  cursor: grabbing;
}

.fp-svg {
  width: 100%;
  height: auto;
  display: block;
}

.route-node-group {
  cursor: pointer;
}

.node-label {
  fill: #dbeafe;
  font-size: 10.8px;
  font-weight: 700;
  paint-order: stroke;
  stroke: rgba(6, 9, 17, 0.95);
  stroke-width: 3.4px;
  stroke-linejoin: round;
  pointer-events: none;
}

.node-label.major {
  fill: #f8fafc;
  font-size: 11.6px;
  font-weight: 800;
}

.prov-watermark {
  fill: rgba(148, 163, 184, 0.22);
  font-size: 13px;
  font-weight: 800;
  letter-spacing: 3px;
  pointer-events: none;
}

.lake-label {
  fill: rgba(103, 232, 249, 0.62);
  font-size: 9.5px;
  font-weight: 600;
  pointer-events: none;
}

.hw-shield-label {
  fill: rgba(148, 163, 184, 0.4);
  font-size: 9px;
  font-weight: 700;
  pointer-events: none;
}

.fp-route-badge {
  position: absolute;
  left: 10px;
  bottom: 8px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: rgba(9, 13, 22, 0.86);
  border: 1px solid rgba(56, 189, 248, 0.32);
  border-radius: 8px;
  padding: 3px 9px;
  font-size: 10.5px;
  font-weight: 600;
  color: #bae6fd;
  pointer-events: none;
}

.node-hover-pill {
  position: absolute;
  top: 8px;
  right: 10px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: rgba(9, 13, 22, 0.92);
  border: 1px solid rgba(45, 212, 191, 0.45);
  border-radius: 99px;
  padding: 3px 11px;
  font-size: 11px;
  color: #e2e8f0;
  pointer-events: none;
}

.node-hover-pill strong {
  color: #99f6e4;
}

.node-hover-pill small {
  color: #94a3b8;
}

.event-pin {
  cursor: pointer;
}

.pin-emoji {
  font-size: 10.5px;
  pointer-events: none;
}

.cluster-count {
  fill: #090a0f;
  font-size: 8.5px;
  font-weight: 900;
  pointer-events: none;
}

.fp-legend {
  position: absolute;
  top: 8px;
  left: 10px;
  background: rgba(9, 13, 22, 0.84);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 99px;
  padding: 3px 10px;
  font-size: 10.5px;
  color: #cbd5e1;
  display: flex;
  align-items: center;
  gap: 5px;
  pointer-events: none;
}

.lg-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
  margin-left: 3px;
}

.fp-scale {
  position: absolute;
  right: 10px;
  bottom: 8px;
  background: rgba(9, 13, 22, 0.88);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 8px;
  padding: 3px 9px;
  font-size: 10.5px;
  color: #94a3b8;
  display: flex;
  align-items: center;
  gap: 7px;
  pointer-events: none;
}

.lod-tag {
  color: #99f6e4;
  background: rgba(45, 212, 191, 0.14);
  padding: 1px 6px;
  border-radius: 5px;
  font-weight: 700;
}

.scale-bar {
  border-bottom: 2px solid #2dd4bf;
  border-left: 1.5px solid #2dd4bf;
  border-right: 1.5px solid #2dd4bf;
  padding: 0 8px 1px;
  color: #5eead4;
  font-weight: 700;
}

.pin-popover {
  position: absolute;
  top: 38px;
  right: 10px;
  width: 252px;
  background: rgba(11, 16, 28, 0.96);
  border: 1px solid rgba(251, 191, 36, 0.45);
  border-radius: 10px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  z-index: 5;
}

.pop-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #fde68a;
}

.pop-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.pop-step {
  background: rgba(30, 41, 59, 0.85);
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 5px;
  color: #e2e8f0;
  font-size: 10px;
  padding: 1px 5px;
  cursor: pointer;
}

.pop-idx {
  font-size: 10.5px;
  color: #cbd5e1;
}

.pop-close {
  background: transparent;
  border: none;
  color: #94a3b8;
  cursor: pointer;
  font-size: 12px;
  margin-left: 2px;
}

.pop-meta {
  font-size: 10.5px;
  color: #7dd3fc;
}

.pop-img {
  width: 100%;
  height: 92px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.25);
}

.pop-sum {
  font-size: 11px;
  color: #cbd5e1;
  line-height: 1.38;
}

.profile-strip {
  background: rgba(9, 13, 22, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.14);
  border-radius: 10px;
  padding: 6px 10px;
  cursor: crosshair;
}

.prof-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 3px;
}

.prof-title {
  font-size: 11px;
  font-weight: 700;
  color: #94a3b8;
}

.prof-hover-readout {
  font-size: 11px;
  font-weight: 700;
  color: #fde68a;
}

.prof-range {
  font-size: 10.5px;
  color: #5eead4;
}

.prof-svg {
  width: 100%;
  height: 62px;
  display: block;
}

/* ==================== 手机竖屏适配 ==================== */
@media (max-width: 560px) {
  .footprint-card {
    padding: 9px 9px;
    gap: 7px;
  }
  .fp-toolbar {
    gap: 5px;
  }
  .fp-group {
    gap: 4px;
  }
  .fp-pill {
    padding: 4px 8px;
    font-size: 11.5px;
    gap: 4px;
  }
  .fp-icon-btn {
    padding: 3px 7px;
    font-size: 11.5px;
  }
  .fp-legend {
    top: 6px;
    left: 6px;
    max-width: calc(100% - 12px);
    flex-wrap: wrap;
    gap: 2px 4px;
    padding: 3px 8px;
    font-size: 9.5px;
    border-radius: 10px;
    line-height: 1.4;
  }
  .lg-dot {
    width: 6px;
    height: 6px;
    margin-left: 2px;
  }
  .node-hover-pill {
    top: 40px;
    right: 6px;
    font-size: 10px;
    max-width: calc(100% - 12px);
  }
  .fp-route-badge {
    left: 6px;
    bottom: 6px;
    max-width: calc(100% - 70px);
    padding: 2px 7px;
    font-size: 10px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .fp-scale {
    right: 6px;
    bottom: 6px;
    padding: 2px 7px;
    font-size: 10px;
    gap: 4px;
  }
  .fp-scale .scale-bar,
  .fp-scale > span:not(.lod-tag) {
    display: none;
  }
  .pin-popover {
    top: 34px;
    left: 6px;
    right: 6px;
    width: auto;
    max-height: 70%;
    overflow-y: auto;
  }
  .prof-header {
    gap: 4px 8px;
  }
  .profile-strip {
    padding: 5px 8px;
  }
  .prof-svg {
    height: 54px;
  }
}
</style>
