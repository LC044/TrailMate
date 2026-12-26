// Device coordinates are independent of screen rotation. With the screen facing
// the rear, -Z projected on the road plane points towards the windscreen.
export type Vec = [number, number, number]
export type Forces = { forward: number; lateral: number; bump: number; yaw: number }
export type Reading = Forces & { at: number }
const dot = (a: Vec, b: Vec) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
const scale = (a: Vec, k: number): Vec => [a[0] * k, a[1] * k, a[2] * k]
const sub = (a: Vec, b: Vec): Vec => [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
const norm = (v: Vec) => Math.hypot(...v)
const unit = (v: Vec) => scale(v, 1 / norm(v))
const cross = (a: Vec, b: Vec): Vec => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
]
const clamp = (x: number) => Math.max(-1, Math.min(1, x))

export class Calibration {
  gravity: Vec = [0, 0, 0]
  bias: Vec = [0, 0, 0]
  count = 0
  variance = 0
  gyroVariance = 0
  add(g: Vec, w: Vec) {
    const dg = sub(g, this.gravity),
      dw = sub(w, this.bias)
    this.count++
    this.gravity = sub(this.gravity, scale(dg, -1 / this.count))
    this.bias = sub(this.bias, scale(dw, -1 / this.count))
    this.variance += dot(dg, sub(g, this.gravity))
    this.gyroVariance += dot(dw, sub(w, this.bias))
  }
  finish() {
    const up = unit(this.gravity)
    const flat = sub([0, 0, -1], scale(up, -up[2]))
    if (
      this.count < 75 ||
      Math.abs(norm(this.gravity) - 9.81) > 1 ||
      norm(this.bias) > 3 ||
      this.variance / this.count > 0.12 ||
      this.gyroVariance / this.count > 2
    )
      throw Error('请停稳并固定手机后重新校准')
    if (norm(flat) < 0.65) throw Error('请立起手机，屏幕朝向车尾')
    const front = unit(flat),
      right = cross(front, up)
    const threshold = Math.max(0.09, 1.6 * Math.sqrt(this.variance / this.count))
    let smooth: Vec = [0, 0, 0],
      tilt = 0
    return (g: Vec, w: Vec, linear: Vec | null, dt: number): Forces => {
      const angular = sub(w, this.bias)
      const a = linear || sub(g, this.gravity)
      const vertical = sub(g, linear || [0, 0, 0])
      // Reject abrupt handling immediately and persistent mount changes.
      tilt = dot(unit(vertical), up) < 0.94 ? tilt + dt : 0
      if (tilt > 0.45 || norm(angular) > 95 || norm(a) > 16 || norm(cross(angular, up)) > 55)
        throw Error('手机可能已移动，请停车重新校准')
      smooth = sub(smooth, scale(sub(smooth, a), 1 - Math.exp(-dt / 0.045)))
      const clean = (v: number) => (Math.abs(v) < threshold ? 0 : v)
      return {
        forward: clean(dot(smooth, front)),
        lateral: clean(dot(smooth, right)),
        bump: clean(dot(sub(a, smooth), up)),
        yaw: -dot(angular, up),
      }
    }
  }
}

// The renderer reads this directly without triggering a Vue render per sample.
export const motionFeed: { local?: Reading; remote?: Reading; preview?: Reading } = {}
export function currentMotion(now: number) {
  return [motionFeed.preview, motionFeed.local, motionFeed.remote].find(
    (x) => x && now - x.at >= 0 && now - x.at < 450,
  )
}

export class Suspension {
  private last = 0
  private axes = [0, 0, 0, 0]
  private speed = [0, 0, 0, 0]
  sample(t: number, f?: Forces) {
    const elapsed = t - this.last
    this.last = t
    if (!f || elapsed > 450) {
      this.axes.fill(0)
      this.speed.fill(0)
      if (!f) return null
    }
    const roll = clamp(f.lateral / 5 + f.yaw / 85)
    const pitch = clamp(f.forward / 5 + f.bump / 9)
    const dt = Math.min(elapsed, 50) / 1000
    const steps = Math.max(1, Math.ceil(dt * 120))
    for (let j = 0; j < steps; j++) {
      for (let i = 0; i < 4; i++) {
        const target = i < 2 ? (i ? pitch : roll) : this.axes[i - 2]
        const k = i < 2 ? 26 : 19
        const force = (target - this.axes[i]) * k * k - 1.45 * k * this.speed[i]
        this.speed[i] += (force * dt) / steps
        this.axes[i] += (this.speed[i] * dt) / steps
      }
    }
    const [r, p, headRoll, headPitch] = this.axes.map(clamp)
    return { roll: r, pitch: p, headRoll, headPitch }
  }
}
