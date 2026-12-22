import { Group, Vector3 } from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { VRMLoaderPlugin, VRMUtils, type VRM } from '@pixiv/three-vrm'
import type { AvatarMotion } from './companion3d'
import { addStarHat } from './starHat'

export async function loadAvatar(id: string, signal: AbortSignal) {
  const loader = new GLTFLoader()
  loader.register(parser => new VRMLoaderPlugin(parser))
  const file = id === 'wish' ? 'Vivi' : id
  const res = await fetch('/models/vrm/' + file + '.vrm', { signal })
  if (!res.ok) throw Error('VRM unavailable')
  const data = await loader.parseAsync(await res.arrayBuffer(), '')
  const vrm: VRM = data.userData.vrm
  const dispose = () => VRMUtils.deepDispose(data.scene)
  if (signal.aborted || !vrm?.expressionManager) {
    dispose()
    throw Error('VRM unavailable')
  }
  const face = vrm.expressionManager
  VRMUtils.rotateVRM0(vrm)
  const bones = vrm.humanoid
  const head = bones.getNormalizedBoneNode('head')!
  const limbs = (['left', 'right'] as const).map((s, i) => ({
    side: i ? 1 : -1,
    arm: bones.getNormalizedBoneNode(`${s}UpperArm`)!,
    elbow: bones.getNormalizedBoneNode(`${s}LowerArm`)!,
    thigh: bones.getNormalizedBoneNode(`${s}UpperLeg`)!,
    knee: bones.getNormalizedBoneNode(`${s}LowerLeg`)!,
    foot: bones.getNormalizedBoneNode(`${s}Foot`)!,
  }))
  const body = new Group()
  body.add(vrm.scene)
  const witch = id === 'wish'
  if (witch) addStarHat(head)
  vrm.scene.position.y = -head.getWorldPosition(new Vector3()).y - (witch ? .12 : .019)
  body.scale.setScalar(witch ? 5.25 : 6.1)
  body.updateMatrixWorld(true)
  const ankle = limbs[0].foot.getWorldPosition(new Vector3()).y
  const floor = ankle - .108 * body.scale.y
  const legLength = limbs[0].thigh.getWorldPosition(new Vector3()).y - ankle
  // Solve cloth in the character's frame so turning the root doesn't drag it sideways.
  vrm.springBoneManager?.joints.forEach(joint => {
    if (!joint.bone.name.startsWith('Hair')) joint.center = vrm.scene
  })
  vrm.springBoneManager?.reset()
  vrm.scene.traverse(node => { node.frustumCulled = false })

  function animate(state: AvatarMotion, dt: number, open: number, blink: number, wink: number) {
    const { aa, ee, ih, oh, ou } = state.mouthVowels
    const energy = aa + ee + ih + oh + ou
    const weight = open / Math.max(.01, energy)
    face.setValue('aa', energy < .01 ? open : aa * weight)
    face.setValue('ee', ee * weight)
    face.setValue('ih', ih * weight)
    face.setValue('oh', oh * weight)
    face.setValue('ou', ou * weight)
    face.setValue('blink', blink)
    face.setValue('blinkRight', wink * (1 - blink))
    const mood = state.expressionId
    const serious = state.emotion === 'warn' || mood === 'serious' || mood === 'cool'
    const sad = mood === 'sad' || state.emotion === 'care'
    const joy = state.emotion === 'excited' || mood === 'joy' || mood === 'playful'
    face.setValue('angry', serious ? .46 : 0)
    face.setValue('sad', !serious && sad ? .46 : 0)
    face.setValue('relaxed', serious || sad ? 0 : .35 * (1 - open))
    face.setValue('happy', !serious && joy ? .28 * (1 - open) : 0)
    vrm.update(dt)
  }
  return { head, body, limbs, floor, legLength, animate, dispose, minWidth: witch ? 3.32 : 2.94 }
}
