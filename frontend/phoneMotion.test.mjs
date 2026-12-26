// node --experimental-strip-types --test phoneMotion.test.mjs
import test from 'node:test'
import assert from 'node:assert/strict'
import { Calibration, Suspension, currentMotion, motionFeed } from './src/components/phoneMotion.ts'

const zero = [0, 0, 0]
function stationary(g, n = 250) {
  const c = new Calibration()
  for (let i = 0; i < n; i++) c.add(g, [0.1, 0.2, 0.3])
  return c
}
test('portrait, landscape, mount change and missing linear acceleration', () => {
  for (const gravity of [
    [0, 9.81, 0],
    [9.81, 0, 0],
  ]) {
    const filter = stationary(gravity).finish()
    const w = gravity[1] ? [0, -15, 0] : [-15, 0, 0]
    const f = filter([...gravity.slice(0, 2), -3], w, null, 0.1)
    assert.ok(f.forward > 2 && f.yaw > 14)
    assert.throws(() => filter(gravity, [100, 0, 0], zero, 0.1))
    assert.throws(() => filter([0, 0, 9.81], zero, zero, 0.5))
  }
  assert.throws(() => stationary([0, 0, 9.81]).finish())
  assert.throws(() => stationary([0, 9.81, 0], 50).finish())
  const unstable = stationary([0, 9.81, 0])
  for (let i = 0; i < 50; i++) unstable.add([3, 9.81, 0], zero)
  assert.throws(() => unstable.finish())
})
test('body leads head, feed expires, suppression clears inertia', () => {
  const spring = new Suspension()
  const forces = { forward: -3, lateral: -2, yaw: -16, bump: 0 }
  motionFeed.local = { ...forces, at: 100 }
  motionFeed.remote = { ...forces, at: 90 }
  assert.equal(currentMotion(110), motionFeed.local)
  assert.equal(currentMotion(560), undefined)
  const body = spring.sample(16, forces)
  assert.ok(body.pitch < body.headPitch && body.roll < body.headRoll)
  assert.equal(spring.sample(32), null)
  assert.ok(spring.sample(48, { ...forces, forward: 0, bump: 4 }).pitch > 0)
})
