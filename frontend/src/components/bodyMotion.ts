import { MathUtils, type Object3D } from 'three'

export type Action = 'walk' | 'spin' | 'wave'
export interface Limb {
  arm: Object3D
  elbow: Object3D
  thigh: Object3D
  knee: Object3D
  foot: Object3D
  side: number
}

const tau = Math.PI * 2
const smooth = MathUtils.smootherstep
export const duration = { walk: 6, spin: 2.5, wave: 2.8 }

// Walk a closed circle. Match each stance foot's backwards travel to the root speed.
export function pose(limbs: Limb[], vrm: boolean, action: Action | null, seconds: number,
  radius: number, legLength: number) {
  const u = action ? Math.min(1, seconds / duration[action]) : 0
  const walk = action === 'walk' ? u : 0
  const spin = action === 'spin' ? u : 0
  const wave = action === 'wave' ? Math.sin(Math.PI * u) ** 2 : 0
  const progress = MathUtils.clamp((walk - .12) / .76, 0, 1)
  const stride = smooth(progress, 0, .09) * (1 - smooth(progress, .91, 1))
  const travel = progress - Math.sin(tau * progress) * .035
  const heading = (smooth(walk, 0, .12) - smooth(walk, .88, 1)) * Math.PI / 2
  const angle = travel * tau
  const phase = angle * 4
  const swing = Math.min(.54, radius * tau / (16 * legLength)) * stride
  const twirl = Math.sin(spin * Math.PI) ** 2
  const lift = Math.sin(phase) ** 2 * stride
  for (const { side, arm, elbow, thigh, knee, foot } of limbs) {
    const step = side * (1 - 2 * Math.acos(Math.cos(phase)) / Math.PI)
    const bend = Math.max(0, -side * Math.sin(phase)) * stride * .76
    const sign = vrm ? 1 : -1
    thigh.rotation.x = sign * (step * swing + bend * .48 + twirl * .13)
    knee.rotation.x = -sign * (bend + twirl * .21)
    foot.rotation.x = -thigh.rotation.x - knee.rotation.x - sign * bend * .32
    const hello = side === 1 ? wave : 0
    arm.rotation.order = 'XZY'
    arm.rotation.x = -sign * step * swing * .94
    arm.rotation.z = side * ((vrm ? -1.31 : .2) + twirl * .86 + hello * 1.19)
    elbow.rotation.z = side * hello * (1.36 + .49 * Math.sin(seconds * 10))
    elbow.rotation.y = vrm ? side * .16 * stride : 0
    elbow.rotation.x = vrm ? 0 : -.16 * stride
  }
  return {
    x: radius * Math.sin(angle),
    z: radius * (Math.cos(angle) - 1),
    yaw: heading + angle + tau * smooth(spin, 0, 1),
    bounce: legLength * (.008 * lift - swing * swing * .44 * (1 - lift)),
    roll: -.035 * Math.sin(phase) * stride + wave * .055,
  }
}
