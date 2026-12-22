import {
  CatmullRomCurve3, Color, Float32BufferAttribute, Group, Mesh, MeshPhongMaterial,
  SphereGeometry, TubeGeometry, Vector3, type Object3D,
} from 'three'

type Point = [number, number, number]
const ink = '#24192d'
const hair = '#302640'
const teal = '#168589'
const gold = '#ffb137'
const navy = '#18253e'

function group(parent: Object3D, ...at: Point) {
  const part = new Group()
  part.position.set(...at)
  parent.add(part)
  return part
}

function solid(parent: Object3D, geometry: SphereGeometry | TubeGeometry, color: string) {
  const mesh = new Mesh(geometry, new MeshPhongMaterial({ color, shininess: 22, specular: 0x161319 }))
  parent.add(mesh)
  return mesh
}

function oval(parent: Object3D, color: string, at: Point, radii: Point) {
  const mesh = solid(parent, new SphereGeometry(1, 32, 20), color)
  mesh.position.set(...at)
  mesh.scale.set(...radii)
  return mesh
}

// Sweep a strand along its centreline. The radius profile shapes soft tips and eyelids.
function sweep(parent: Object3D, color: string, line: Point[], radius: number, taper = 0) {
  const path = new CatmullRomCurve3(line.map(p => new Vector3(...p)))
  const geometry = new TubeGeometry(path, 24, radius, 12, false)
  if (taper) {
    const points = geometry.attributes.position
    const v = new Vector3()
    for (let i = 0; i <= 24; i++) {
      const centre = path.getPointAt(i / 24)
      const width = Math.pow(Math.sin(Math.PI * i / 24), taper)
      for (let j = i * 13; j < i * 13 + 13; j++) {
        v.fromBufferAttribute(points, j).lerp(centre, 1 - width)
        points.setXYZ(j, v.x, v.y, v.z)
      }
    }
    geometry.computeVertexNormals()
  }
  return solid(parent, geometry, color)
}

function sculptFace(head: Group) {
  const geometry = new SphereGeometry(1, 96, 64)
  const points = geometry.attributes.position
  const colors: number[] = []
  const blush = new Color('#f47e79')
  const skin = new Color('#ffceb0')
  const shade = new Color('#bc655e')
  for (let i = 0; i < points.count; i++) {
    const y = points.getY(i)
    const x = points.getX(i) * (.96 + Math.min(0, y) * .12)
    const z = points.getZ(i)
    const spot = (cx: number, cy: number, rx: number, ry: number) =>
      Math.exp(-(((Math.abs(x) - cx) / rx) ** 2 + ((y - cy) / ry) ** 2))
    const nose = spot(0, -.33, .095, .09)
    const cheek = spot(.53, -.34, .225, .145)
    const chin = spot(0, -.69, .47, .29)
    const depth = z > 0 ? .119 * nose + .025 * cheek + .095 * chin : 0
    points.setXYZ(i, x, y * .94, z * .91 + depth)
    const color = skin.clone().lerp(blush, .65 * cheek + .37 * nose)
      .lerp(shade, .33 * spot(.4, .064, .3, .153) + .36 * spot(.64, .43, .37, .16) + .33 * Math.max(0, y))
    colors.push(color.r, color.g, color.b)
  }
  geometry.setAttribute('color', new Float32BufferAttribute(colors, 3))
  geometry.computeVertexNormals()
  const face = solid(head, geometry, 'white')
  face.material.vertexColors = true
  face.material.specular.setHex(0x0a0603)
}

function makeEye(head: Group, side: number) {
  const socket = group(head, side * .388, -.115, .805)
  socket.rotation.y = side * .43
  socket.rotation.x = .11
  const lid = group(socket, 0, 0, 0)
  oval(lid, '#fff9ef', [0, 0, -.009], [.253, .174, .067])
  const iris = group(lid, 0, 0, .042)
  oval(iris, ink, [0, 0, 0], [.148, .164, .042])
  oval(iris, '#146779', [0, -.018, .014], [.128, .136, .038])
  oval(iris, '#43cfb7', [0, -.071, .026], [.099, .073, .027])
  oval(iris, '#10162b', [0, .024, .031], [.101, .118, .036])
  oval(iris, 'white', [-.051, .079, .065], [.045, .043, .014])
  oval(iris, '#dcffff', [.061, -.065, .062], [.019, .019, .009])
  const lashes = group(lid, 0, 0, 0)
  lashes.scale.x = side
  sweep(lashes, ink, [[-.25, 0, .022], [-.15, .132, .055], [.054, .16, .06], [.21, .11, .048], [.295, .134, .02]], .028, .46)
  sweep(lashes, ink, [[.155, .14, .047], [.234, .078, .043], [.247, -.022, .019]], .019, .43)
  const closed = sweep(socket, ink, [[-.231, -.02, .03], [0, .03, .043], [.231, -.02, .03]], .019, .4)
  const brow = group(socket, 0, .313, -.004)
  const arch = sweep(brow, hair, [[-.19, -.028, 0], [-.016, .034, .02], [.136, .02, .008], [.226, -.036, -.01]], .024, .46)
  arch.scale.x = side
  return { side, lid, iris, brow, closed }
}

function makeHair(head: Group) {
  oval(head, ink, [0, -.056, -.43], [1.13, 1.22, .82])
  oval(head, hair, [0, .475, -.126], [1.065, .737, .997])
  for (const s of [-1, 1]) {
    for (let i = 0; i < 3; i++) {
      sweep(head, i === 1 ? hair : '#392d49', [
        [s * .32, 1, .025], [s * .9, .52, .22 - i * .25],
        [s * (1.012 + i * .025), -.36, .14 - i * .23],
        [s * (.81 + i * .14), -1.16 + i * .13, .28 - i * .27],
      ], .203, .43)
    }
  }
  // Asymmetric fringe, side locks and two enamel barrettes.
  sweep(head, '#42324e', [[.48, .86, .39], [.02, .86, .62], [-.57, .55, .722], [-.88, -.03, .48]], .235, .6)
  sweep(head, '#382b48', [[.475, .91, .45], [.19, .775, .79], [-.13, .523, .886], [-.62, .306, .754]], .157, .63)
  sweep(head, '#453651', [[.362, .9, .546], [.419, .62, .808], [.654, .405, .684], [.832, .214, .583]], .15, .55)
  sweep(head, hair, [[.39, .94, .48], [.644, .645, .68], [.824, .184, .567], [.79, -.44, .528]], .155, .49)
  sweep(head, hair, [[-.55, .768, .41], [-.857, .294, .487], [-.87, -.169, .44], [-.75, -.67, .44]], .132, .53)
  for (const i of [0, 1]) {
    const pin = oval(head, i ? gold : '#6cf5db', [.76 + i * .041, .46 - i * .102, .79 - i * .032], [.139, .029, .031])
    pin.rotation.set(0, .43, .32)
  }
  sweep(head, navy, [[-1.115, .025, 0], [-.91, .85, 0], [0, 1.24, 0], [.91, .85, 0], [1.115, .025, 0]], .077)
  for (const s of [-1, 1]) {
    const ear = group(head, s * 1.125, -.17, .081)
    ear.rotation.y = -s * .32
    oval(ear, navy, [0, 0, 0], [.187, .419, .365])
    oval(ear, '#3acabd', [s * .084, 0, 0], [.154, .368, .324])
    oval(ear, '#1c4055', [s * .132, 0, 0], [.119, .31, .26])
    oval(ear, gold, [s * .219, -.05, .078], [.04, .099, .096])
  }
}

function makeJacket(body: Group) {
  oval(body, '#dc9472', [0, -1, 0], [.299, .61, .317])
  oval(body, navy, [0, -1.351, .02], [.419, .212, .405])
  oval(body, navy, [0, -2.97, 0], [.989, 1.732, .548])
  oval(body, '#10394c', [0, -1.45, -.28], [1.02, .467, .538])
  for (const s of [-1, 1]) {
    const half = group(body, 0, 0, 0)
    half.scale.x = s
    oval(half, teal, [.642, -3.02, .041], [.631, 1.637, .593]).rotation.z = .075
    oval(half, '#25a69d', [.525, -1.444, .054], [.575, .298, .534]).rotation.z = .51
    sweep(half, '#ff9c31', [[.904, -1.186, .205], [.716, -1.326, .544], [.398, -1.542, .61], [.173, -1.744, .491]], .093, .28)
    sweep(half, navy, [[.221, -1.677, .497], [.119, -1.988, .505], [.073, -2.36, .519], [.059, -3.04, .552], [.107, -4.23, .445]], .035)
    sweep(half, '#f6ebcd', [[.546, -1.459, .614], [.46, -1.726, .62], [.426, -2, .602]], .021)
    oval(half, gold, [.426, -2, .602], [.039, .088, .038])
  }
  // Mountain badge.
  oval(body, navy, [.753, -2.112, .578], [.182, .183, .035])
  sweep(body, '#74ead9', [[.623, -2.172, .605], [.702, -2.041, .615], [.76, -2.119, .615], [.808, -2.075, .615], [.874, -2.172, .605]], .02)
  oval(body, gold, [.789, -2.011, .612], [.031, .031, .012])
}

export function makeTraveller(parent: Object3D) {
  const body = group(parent, 0, 0, 0)
  makeJacket(body)
  oval(body, navy, [0, -4.12, 0], [1.04, .59, .58])
  const limbs = [-1, 1].map(side => {
    const arm = group(body, side * .94, -1.95, 0)
    oval(arm, '#107079', [0, -.48, 0], [.416, .955, .431])
    const elbow = group(arm, 0, -1.13, 0)
    oval(elbow, teal, [0, -.47, 0], [.358, .83, .37])
    oval(elbow, navy, [0, -1.04, 0], [.326, .203, .33])
    oval(elbow, '#ffceb0', [0, -1.38, 0], [.249, .403, .248])
    oval(elbow, '#ffceb0', [0, -1.32, .19], [.117, .208, .131])
    const thigh = group(body, side * .51, -4.13, 0)
    oval(thigh, navy, [0, -.694, 0], [.476, 1.136, .488])
    const knee = group(thigh, 0, -1.54, 0)
    oval(knee, navy, [0, -.57, 0], [.386, 1.046, .398])
    const foot = group(knee, 0, -1.41, 0)
    oval(foot, teal, [0, -.04, .167], [.435, .391, .67])
    oval(foot, gold, [0, -.277, .176], [.453, .146, .694])
    return { side, arm, elbow, thigh, knee, foot }
  })
  const head = group(body, 0, 0, 0)
  sculptFace(head)
  makeHair(head)
  const eyes = [-1, 1].map(side => makeEye(head, side))
  const mouth = group(head, 0, -.547, .821)
  mouth.rotation.x = .4
  const smile = sweep(mouth, '#8f3742', [[-.168, .034, -.018], [0, -.007, 0], [.168, .034, -.018]], .014, .34)
  const lips = oval(mouth, '#651d32', [0, 0, 0], [.147, .086, .021])
  const tongue = oval(mouth, '#ef8180', [0, -.045, .015], [.084, .032, .009])
  return { body, head, limbs, floor: -7.51, legLength: 2.95, eyes, mouth, smile, lips, tongue }
}
