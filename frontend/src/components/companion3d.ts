import {
  CircleGeometry, DirectionalLight, HemisphereLight, MathUtils, Mesh, MeshBasicMaterial,
  OrthographicCamera, Scene, WebGLRenderer,
} from 'three'
import type { MouthVowels } from '../composables/useTrailMateWs'
import type { GestureName } from './Live2dAvatarCanvas.vue'
import { makeTraveller } from './traveller'
import { duration, pose, type Action } from './bodyMotion'

export interface AvatarMotion {
  quietMotion?: boolean
  parkingPose?: string
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  mouthOpen: number
  mouthVowels: MouthVowels
  micVolume?: number
  nod?: boolean
  expressionId?: string
}

export function createStage(canvas: HTMLCanvasElement, state: AvatarMotion, unavailable: () => void,
  vrm?: Awaited<ReturnType<typeof import('./vrmAvatar').loadAvatar>>) {
  const renderer = new WebGLRenderer({ canvas, alpha: true, antialias: true })
  const scene = new Scene()
  const camera = new OrthographicCamera(-2, 2, 2, -2, .1, 40)
  camera.position.z = 12
  scene.add(new HemisphereLight(0xfff5ff, 0xffdbdd, vrm ? .68 : 1.75))
  function light(color: number, power: number, x: number, y: number, z: number) {
    const source = new DirectionalLight(color, power)
    source.position.set(x, y, z)
    scene.add(source)
  }
  if (vrm) {
    light(0xffffff, 1.9, -2, 3, 5)
    scene.add(vrm.body)
  } else {
    light(0xffeedf, 1.8, -3, 4, 5)
    light(0xc9e6ff, .48, 3, -.5, 4)
    light(0x67eaff, 3.7, 3, 2, -3)
    light(0xffb664, 2.8, -4, 1, -4)
  }

  const rig = vrm ?? makeTraveller(scene)
  const shadow = new Mesh(new CircleGeometry(1, 48), new MeshBasicMaterial({
    color: 0x010409, transparent: true, opacity: .62, depthWrite: false,
  }))
  shadow.scale.set(1.58, .15, 1)
  scene.add(shadow)
  let aspect = 1
  let zoom = 0
  let emphasis = 0
  let action: Action | null = null
  let elapsed = 0
  let onFinish: (() => void) | undefined
  function updateBody(dt: number, time: number, open: number) {
    const full = action !== null
    zoom = MathUtils.damp(zoom, full ? 1 : 0, 7, dt)
    const close = Math.max(4.05, (vrm?.minWidth ?? 2.94) / aspect)
    const wide = Math.max(2.5 - rig.floor, 5.6 / aspect)
    const span = MathUtils.lerp(close, wide, zoom)
    const top = Math.max(1.54 + (close - 4.05) * .42, close - 4.15)
    camera.top = MathUtils.lerp(top, (wide + rig.floor + 1.54) / 2, zoom)
    camera.bottom = camera.top - span
    camera.right = span * aspect / 2
    camera.left = -camera.right
    camera.updateProjectionMatrix()

    if (action && zoom > .94) {
      elapsed += dt
      if (elapsed >= duration[action]) {
        action = null
        onFinish?.()
        onFinish = undefined
      }
    }
    const radius = Math.min(wide * aspect / 2 - 1.78, rig.legLength * .87)
    const p = pose(rig.limbs, !!vrm, action, elapsed, radius, rig.legLength)
    // Keep conversational beats in the portrait framing. Smooth the audio envelope
    // so shoulders and hands follow phrases instead of shaking on every syllable.
    const talking = !full && !state.quietMotion && state.status === 'speaking'
    emphasis = MathUtils.damp(emphasis, talking ? Math.min(1, open * 2) : 0, 4, dt)
    const beat = emphasis * (.58 + .42 * Math.sin(time * 3.7))
    for (const { arm, elbow, side } of rig.limbs) {
      const amount = beat * (side === 1 ? 1 : .35)
      arm.rotation.z += side * amount * .32
      arm.rotation.x += (vrm ? 1 : -1) * amount * .48
      elbow.rotation.z += side * amount * .58
    }
    rig.body.position.x = p.x + rig.floor * Math.sin(p.roll)
    rig.body.position.y += p.bounce - p.z * .045
    rig.body.position.z = p.z
    rig.body.rotation.order = 'ZXY'
    rig.body.rotation.y += p.yaw + beat * .12
    rig.body.rotation.z = p.roll
    shadow.position.set(p.x, rig.floor - p.z * .045, p.z - 1)
  }
  let lookX = 0, lookY = 0
  let gesture: GestureName = 'greeting'
  let gestureStart = performance.now()
  let lastPose: string | undefined
  function playGesture(kind: GestureName) {
    gesture = kind
    gestureStart = performance.now()
  }

  function animate(now: number, dt: number) {
    const { head, body } = rig
    const t = now / 1000
    const mood = state.expressionId
    const open = Math.min(1, state.mouthOpen * 1.32)
    const speaking = state.status === 'speaking' || open > .03
    const resting = !speaking && state.status === 'idle' && state.parkingPose === 'rest'
    const thinking = state.status === 'thinking' || state.emotion === 'thinking'
    const listening = state.status === 'listening'
    const serious = state.emotion === 'warn' || mood === 'serious' || mood === 'cool'
    const cheerful = state.emotion === 'excited' || mood === 'joy' || mood === 'playful'
    if (state.parkingPose === 'welcome' && lastPose !== 'welcome') playGesture('greeting')
    lastPose = state.parkingPose

    const age = (now - gestureStart) / 1000
    const wave = resting || state.emotion === 'warn' ? 0 : Math.sin(Math.min(1, age / 1.25) * Math.PI)
    const tilt = listening ? .126 + (state.micVolume || 0) * .08 : thinking ? -.15 :
      resting ? -.135 : mood === 'shy' ? .139 : mood === 'playful' || mood === 'sweet' ? -.104 : 0
    const pitch = resting ? .226 : state.nod ? .16 : thinking ? -.085 :
      mood === 'sad' || mood === 'shy' ? .096 : mood === 'cool' ? -.066 : 0
    const yaw = thinking ? -.21 : Math.sin(t * .74) * (state.parkingPose === 'wait' ? .24 : .082)
    const nod = gesture === 'greeting' ? wave * Math.sin(age * 9) * .26 : 0
    const wink = gesture === 'special' ? wave : 0
    body.position.y = Math.sin(t * 1.92) * .018
    body.rotation.y = -.085 + .036 * Math.sin(t * .63)
    updateBody(dt, t, open)
    head.rotation.x = MathUtils.damp(head.rotation.x, pitch + nod + open * .077 - lookY * .15, 10, dt)
    head.rotation.y = MathUtils.damp(head.rotation.y, yaw + .096 + lookX * .36 - wink * .18, 7, dt)
    head.rotation.z = MathUtils.damp(head.rotation.z, tilt + .036 * Math.sin(t * 1.37) + wink * .23, 8, dt)
    const blink = Math.min(1, Math.abs((t % 4.15) - 3.8) * 9)
    if ('animate' in rig) return rig.animate(state, dt, open, resting ? 1 : 1 - blink, wink)
    const { eyes, smile, lips, tongue, mouth } = rig
    for (const eye of eyes) {
      const openness = resting || (eye.side === 1 && wink > .72) ? 0 : blink
      eye.lid.visible = openness > .14
      eye.closed.visible = !eye.lid.visible
      eye.lid.scale.y = openness * (serious ? .81 : cheerful ? 1.06 : 1)
      eye.iris.position.x = -.029 * eye.side + lookX * .042
      eye.iris.position.y = .005 + (thinking ? .018 : lookY * .014)
      eye.brow.rotation.z = eye.side * (serious ? .25 : mood === 'sad' || state.emotion === 'care' ? -.27 : 0)
      eye.brow.position.y = cheerful || listening ? .336 : serious ? .26 : .309
    }

    const { aa, ee, ih, oh, ou } = state.mouthVowels
    const spread = speaking ? ee + ih - ou - oh : 0
    mouth.scale.x = MathUtils.clamp((cheerful ? 1.18 : 1) + .42 * spread, .52, 1.34)
    smile.scale.y = mood === 'sad' ? -.87 : serious ? .28 : 1
    smile.visible = open < .055
    lips.visible = !smile.visible
    tongue.visible = open > .26
    lips.scale.y = .012 + open * (.097 + aa * .042)
    lips.position.y = -.38 * lips.scale.y
    tongue.position.y = lips.position.y - .51 * lips.scale.y
    tongue.scale.y = .36 * lips.scale.y
  }

  let frame = 0
  let lastFrame = 0
  function draw(now: number) {
    const speaking = state.status === 'speaking' || state.mouthOpen > .03
    const resting = !action && state.parkingPose === 'rest' && state.status === 'idle'
    if (speaking || now - lastFrame >= (resting ? 99 : 32)) {
      try {
        animate(now, Math.min(.1, (now - lastFrame) / 1000))
        renderer.render(scene, camera)
        lastFrame = now
      } catch {
        unavailable()
        return
      }
    }
    frame = requestAnimationFrame(draw)
  }
  const observer = new ResizeObserver(() => {
    cancelAnimationFrame(frame)
    const width = canvas.clientWidth, height = canvas.clientHeight
    if (!width || !height) return
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5))
    renderer.setSize(width, height, false)
    aspect = width / height
    lastFrame = 0
    frame = requestAnimationFrame(draw)
  })
  observer.observe(canvas)

  return {
    playGesture,
    cancelGesture() {
      gestureStart = performance.now() - 2000
      action = null
      onFinish = undefined
      emphasis = 0
    },
    playAction(value: Action, done: () => void) {
      action = value
      elapsed = 0
      onFinish = done
    },
    lookAt(event?: PointerEvent) {
      lookX = event ? (event.offsetX / canvas.clientWidth - .5) * 2 : 0
      lookY = event ? (.5 - event.offsetY / canvas.clientHeight) * 2 : 0
    },
    dispose() {
      observer.disconnect()
      cancelAnimationFrame(frame)
      scene.remove(shadow)
      shadow.geometry.dispose()
      shadow.material.dispose()
      if (vrm) vrm.dispose()
      else scene.traverse(node => {
        if (node instanceof Mesh) {
          node.geometry.dispose()
          node.material.dispose()
        }
      })
      renderer.dispose()
      renderer.forceContextLoss()
    },
  }
}
