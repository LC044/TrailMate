export interface DrivePulse {
  seq: number
  kind: string
  roll: number
  pitch: number
}

// Damped impulse evaluated against monotonic time, independent of the render FPS.
export class DriveMotion {
  private last = -1
  private start = 0
  private pitch = 0
  private roll = 0

  receive(pulse: DrivePulse | null | undefined, now: number, blocked: boolean) {
    if (!pulse || this.last === pulse.seq) return
    this.last = pulse.seq
    this.start = now
    this.pitch = blocked ? 0 : Math.max(-1, Math.min(1, pulse.pitch || 0))
    this.roll = blocked ? 0 : Math.max(-1, Math.min(1, pulse.roll || 0))
  }

  sample(now: number, blocked: boolean) {
    const t = (now - this.start) / 1000
    if (blocked || t < 0 || t >= 1.25) this.pitch = this.roll = 0
    if (!this.pitch && !this.roll) return null
    const impulse = 1.9 * Math.exp(-4.4 * t) * Math.sin(7 * t)
    return { pitch: this.pitch * impulse, roll: this.roll * impulse }
  }
}
