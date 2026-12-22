import { DoubleSide, Group, LatheGeometry, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  Shape, ShapeGeometry, Vector2, type Object3D } from 'three'

// Coordinates in VRM metres, relative to the normalised head bone.
export function addStarHat(head: Object3D) {
  const hat = new Group()
  head.add(hat)
  hat.position.set(.016, .16, -.016)
  hat.rotation.set(-.04, Math.PI, -.105)
  function lathe(points: number[][], color: string) {
    const mesh = new Mesh(
      new LatheGeometry(points.map(([r, h]) => new Vector2(r, h)), 64),
      new MeshStandardMaterial({ color, side: DoubleSide, roughness: .83 }),
    )
    hat.add(mesh)
    return mesh
  }
  lathe([[.001, .202], [.027, .18], [.078, .13], [.117, .082], [.14, .015],
    [.236, -.004], [.268, -.008], [.277, -.003], [.272, .003], [.14, .036]], '#48326f')
  lathe([[.14, .029], [.122, .077]], '#261942')
  lathe([[.14, .026], [.139, .032]], '#ffc05b')
  lathe([[.277, -.004], [.277, -.001]], '#ffc971')
  const glow = new MeshBasicMaterial({ color: '#ffcf67', side: DoubleSide })
  function star(radius: number, x: number, y: number, z: number) {
    const shape = new Shape()
    for (let i = 0; i < 10; i++) {
      const angle = i * Math.PI / 5
      const r = i % 2 ? radius * .46 : radius
      const px = Math.sin(angle) * r, py = Math.cos(angle) * r
      if (i) shape.lineTo(px, py)
      else shape.moveTo(px, py)
    }
    const jewel = new Mesh(new ShapeGeometry(shape), glow)
    jewel.position.set(x, y, z)
    hat.add(jewel)
  }
  star(.035, -.061, .054, .137)
  star(.012, -.105, .074, .108)
  star(.009, -.025, .079, .132)
  star(.01, .085, .05, .114)
}
