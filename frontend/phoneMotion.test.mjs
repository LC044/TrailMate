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
    assert.equal(filter(gravity, [100, 0, 0], zero, 0.1), null)
    assert.ok(filter(gravity, zero, zero, 0.02))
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

const upright = [0, 9.81, 0]
const sideways = [9.81, 0, 0]
for (const hz of [15, 30, 50, 100]) {
  test('bumps, braking, momentary movement and actual remount at ' + hz + ' Hz', () => {
    const filter = stationary(upright).finish()
    const dt = 1 / hz
    for (let i = 0; i < hz * 6; i++) {
      const shock = i % hz === 0
      const result = filter(upright, shock ? [120, 0, 0] : zero, shock ? [0, 18, 0] : zero, dt)
      if (shock) assert.equal(result, null)
      else assert.equal(typeof result.forward, 'number')
    }
    for (let i = 0; i < 4 * hz; i++) {
      const f = filter([0, 9.81, 5], zero, null, dt)
      assert.ok(f.forward < (i > hz / 10 ? -4 : 0))
    }
    for (let i = 0; i < hz; i++) filter(upright, zero, zero, dt)
    for (let i = 0; i < 0.7 * hz; i++) assert.doesNotMatch(String(filter(sideways, zero, zero, dt)), /重校/)
    for (let i = 0; i < 2 * hz; i++) filter(upright, zero, zero, dt)
    assert.equal(filter(upright, zero, zero, dt).forward, 0)
    for (let i = 0; i < 4 * hz; i++) filter(sideways, zero, null, dt)
    assert.match(filter(sideways, zero, null, dt), /停车重校/)
    for (let i = 0; i < 2 * hz; i++) filter(upright, zero, null, dt)
    assert.equal(filter(upright, zero, null, dt).forward, 0)
    assert.match(filter(upright, zero, null, 1), /暂缓/)
    for (let i = 0; i < hz; i++) filter(upright, zero, null, dt)
    assert.equal(filter(upright, zero, null, dt).forward, 0)
  })
}
