// Authored against the bundled Mao Pro rig. Times are in seconds, independent of frame rate.
export type MaoAction = 'cover' | 'look_left' | 'look_right' | 'wink' | 'nod' | 'cheer' | 'listen' | 'bow' | 'sigh' | 'salute'
export const maoStates: Record<string, MaoAction> = {
  joy: 'cheer', playful: 'wink', gentle: 'listen', serious: 'nod', sweet: 'bow',
  cool: 'look_right', shy: 'cover', buddy: 'salute', sad: 'sigh',
}
export const maoLabels: Record<MaoAction, string> = {
  cover: '捂脸偷看', look_left: '看左窗', look_right: '看右窗', wink: '眨眼歪头', nod: '点头',
  cheer: '举拳欢呼', listen: '侧耳倾听', bow: '低头致意', sigh: '垂眸轻叹', salute: '抬手致意',
}

interface Rig {
  setParameterValueById(id: string, value: number, weight?: number): void
  setPartOpacityById(id: string, value: number): void
}

function ease(value: number) {
  const x = Math.max(0, Math.min(1, value))
  return x * x * (3 - 2 * x)
}

export class MaoMotion {
  private start = 0
  private action?: MaoAction
  private arm = false

  get active() { return !!this.action }

  play(action?: MaoAction, now = performance.now()) {
    this.start = now
    this.action = action
  }

  update(rig: Rig, now: number) {
    const kind = this.action
    const t = (now - this.start) / 1000
    const windowLook = kind === 'look_left' || kind === 'look_right'
    const duration = windowLook ? 4.2 : kind === 'cover' ? 3.2 : kind === 'wink' ? 1.5 : 2.1
    if (t >= duration) this.action = undefined

    // The alternate arm is a separate drawing. Restore the idle drawing on interruption too.
    const raised = !!this.action && (kind === 'cover' || kind === 'cheer' || kind === 'salute')
    if (raised || this.arm) {
      rig.setPartOpacityById('PartArmLA', raised ? 0 : 1)
      rig.setPartOpacityById('PartArmLB', raised ? 1 : 0)
    }
    this.arm = raised
    if (!this.action) return
    const blend = (delay: number, rise: number, fall: number) =>
      ease((t - delay) / rise) * ease((duration - t) / fall)
    const w = blend(0, .45, .5)
    const set = (key: string, value: number, weight = w) => rig.setParameterValueById('Param' + key, value, weight)
    const eyelids = (open: number, smile: number) => {
      for (const side of ['L', 'R']) {
        set('Eye' + side + 'Open', open)
        set('Eye' + side + 'Smile', smile)
      }
    }
    if (windowLook) {
      const side = kind === 'look_left' ? -1 : 1
      const gaze = blend(0, .19, .85)
      const turn = blend(.09, .76, .7)
      const body = blend(.25, .86, .56)
      set('EyeBallX', side * (.92 - .35 * turn + .15 * Math.sin(3*t)), gaze)
      set('EyeBallY', .1 + .32 * Math.sin(1.9*t), gaze)
      set('AngleX', side * 29, turn)
      set('AngleY', 5 + 6 * Math.sin(1.9*t), turn)
      set('AngleZ', -side * 6, turn)
      set('BodyAngleX', side * 9, body)
      set('BodyAngleZ', -side * 3, body)
      return
    }
    if (raised) {
      const up = blend(0, .48, .47)
      const cover = kind === 'cover'
      const pump = kind === 'cheer' ? Math.sin(t * 10) : 0
      set('ArmLB01', -30 + up * (cover ? 60 : kind === 'salute' ? 48 : 24 + pump * 6), 1)
      set('ArmLB02', 30 - up * (cover ? 60 : kind === 'salute' ? 52 : 35), 1)
      set('ArmLB03', cover ? -30 : 6)
      set('HandLB', cover ? 10 : -10)
      set('LeftShoulderUp', cover ? -10 : 6 + 4 * pump)
      set('BodyAngleX', 0)
      set('AngleX', cover ? 27 : -7)
      set('AngleZ', cover ? -13 : -7)
      set('AngleY', cover ? -12 + 8 * ease((t - 1.5) / .55) : 6 + 5 * pump)
      if (cover) {
        set('Cheek', 1)
        eyelids(.04, .9)
        const peek = ease((t - 1.3) / .35)
        set('EyeROpen', .04 + .88 * peek)
        set('EyeBallX', -.55 * peek)
      } else if (kind === 'cheer') eyelids(.08, 1)
      return
    }
    if (kind === 'wink') {
      set('AngleZ', -16)
      set('EyeLOpen', 0, blend(.12, .2, .68))
      set('EyeLSmile', 1)
      set('Cheek', 1)
    } else if (kind === 'nod') {
      set('AngleY', -7 + 9 * Math.cos(7 * t))
      set('AngleZ', 0)
    } else if (kind === 'listen') {
      set('AngleZ', 14)
      set('AngleX', -10)
      set('EyeBallX', .36)
      set('AngleY', -4 + 3 * Math.sin(4*t))
    } else {
      const bow = kind === 'bow'
      set('AngleY', bow ? -22 : -15)
      set('BodyAngleY', bow ? -8 : -3)
      set('EyeBallY', -.6)
      eyelids(bow ? .05 : .55, bow ? 1 : 0)
      if (!bow) {
        set('MouthUp', 0)
        set('MouthDown', .65)
        set('LeftShoulderUp', -6)
        set('RightShoulderUp', -6)
      }
    }
  }
}

// Silent reactions run on the existing render clock. No timers, speech or gesture events.
type Attention = 'idle' | 'listening' | 'thinking'
type Fidget = 'settle' | 'glance' | 'window'

export class MaoAttention {
  private state?: Attention
  private since = 0
  private next = 0
  private windowAt = 0
  private lastFrame = -Infinity
  private activity?: Fidget
  private previous?: Fidget
  private side = 1
  private nodAt = 0

  constructor(private random = Math.random) {}

  reset() {
    this.state = undefined
    this.activity = undefined
  }

  update(rig: Rig, now: number, state: Attention | undefined, cruising: boolean) {
    if (!state || now - this.lastFrame > 1500) this.reset()
    this.lastFrame = now
    if (!state) return
    if (state !== this.state) {
      this.state = state
      this.since = now
      this.activity = undefined
      this.side = this.random() < .5 ? -1 : 1
      this.next = now + 12000 + this.random() * 12000
      this.windowAt = now + 45000 + this.random() * 35000
      this.nodAt = now + 1300 + this.random() * 1400
    }
    const set = (id: string, value: number, weight: number) =>
      rig.setParameterValueById('Param' + id, value, weight)
    if (state === 'listening') {
      const focus = ease((now - this.since) / 320)
      set('EyeBallX', 0, focus)
      set('EyeBallY', .06, focus)
      set('AngleX', 0, focus * .85)
      const t = (now - this.nodAt) / 780
      if (t >= 0 && t < 1) set('AngleY', -7, Math.sin(Math.PI * t) ** 2)
      if (t >= 1) this.nodAt = now + 5000 + this.random() * 4000
      return
    }
    if (state === 'thinking') {
      const t = now - this.since
      const gaze = ease((t - 180) / 250) * ease((2600 - t) / 650)
      set('EyeBallY', .48, gaze)
      set('EyeBallX', .32 * this.side, gaze)
      set('AngleX', 7 * this.side, ease((t - 320) / 500) * gaze)
      return
    }

    if (!cruising) {
      this.windowAt = now + 45000
      if (this.activity === 'window') this.activity = undefined
    }
    if (!this.activity && now >= this.next) {
      this.activity = cruising && now >= this.windowAt ? 'window'
        : this.previous === 'settle' ? 'glance'
        : this.previous === 'glance' ? 'settle'
        : this.random() < .5 ? 'settle' : 'glance'
      this.previous = this.activity
      this.side = this.random() < .5 ? -1 : 1
      this.since = now
      this.next = now + 17000 + this.random() * 15000
      if (this.activity === 'window') this.windowAt = now + 55000 + this.random() * 40000
    }
    if (!this.activity) return
    const t = (now - this.since) / 1000
    const duration = this.activity === 'window' ? 3.6 : this.activity === 'glance' ? 1.9 : 2.8
    if (t >= duration) {
      this.activity = undefined
      return
    }
    const pulse = (delay: number, rise: number, fall: number) =>
      ease((t - delay) / rise) * ease((duration - t) / fall)
    if (this.activity === 'settle') {
      const lift = pulse(0, 1.1, 1.5)
      set('LeftShoulderUp', 3, lift)
      set('RightShoulderUp', 2, lift)
      set('AngleZ', this.side * 6, pulse(.18, 1, 1.1))
      set('AngleY', 4, lift)
      return
    }
    const far = this.activity === 'window'
    const eyes = pulse(0, .22, .85)
    const head = pulse(.13, far ? .85 : .48, .68)
    set('EyeBallX', this.side * (far ? .7 : .4), eyes)
    set('EyeBallY', far ? .15 + .14 * Math.sin(2 * t) : -.18, eyes)
    set('AngleX', this.side * (far ? 22 : 7), head)
    set('AngleY', far ? 6 : -3, head)
    if (far) set('BodyAngleX', this.side * 5, pulse(.32, 1, .55))
  }
}
