import {
  Box3,
  BufferGeometry,
  CanvasTexture,
  Color,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  LineBasicMaterial,
  LineSegments,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  type Object3D,
  PerspectiveCamera,
  Points,
  PointsMaterial,
  Scene,
  SphereGeometry,
  SRGBColorSpace,
  TOUCH,
  Vector3,
  WebGLRenderer,
} from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { Line2 } from 'three/addons/lines/Line2.js'
import { LineGeometry } from 'three/addons/lines/LineGeometry.js'
import { LineMaterial } from 'three/addons/lines/LineMaterial.js'
import world from '../assets/world.json'
import type { GmnMatch } from '../lib/api'
import { placeLabels } from '../lib/labels'
import { extent, GRAVES, OTHER_COLOR, PATH_COLOR, placeAt, type Site } from '../lib/meteor'
import { type Ellipsoid, gravesPoint, pathPoint, type Point, pointAt, type Range, reflections, stationPoint } from '../lib/space'

const SEA = '#1a1430'
const LAND = '#3a2f52'
const COAST = '#8d80a8'
const BORDER = '#6a5c86'
const GRID = '#4a3f66'
const BACKGROUND = '#0e0a16'

// Lines lie a little above the ground, so that the flat triangles of the globe do not cover them
const ABOVE_KM = 1.5
const FIELD_OF_VIEW = 35
const NEAREST_KM = 15
const FARTHEST_KM = 26_000
const EARTH_KM = 6371
/** Names of stations are readable from this distance. */
const NAMES_KM = 6000
const LETTER = 7.5
const LABEL_PADDING = 14
/** The furthest tilt from the vertical. */
const LOWEST = (87 * Math.PI) / 180
const DEGREE = Math.PI / 180

export type View = 'overview' | 'above' | 'meteor' | 'earth'

export interface GlobeScene {
  /** Shows only the ellipsoids with these ids. */
  show: (ids: string[]) => void
  view: (name: View) => void
  /** Turns by degrees around the vertical and towards the horizon. */
  turn: (around: number, down: number) => void
  /** Changes the distance; under 1 comes closer. */
  zoom: (factor: number) => void
  dispose: () => void
}

const vector = (point: Point) => new Vector3(...point)

/** Pairs of points for `LineSegments` from lines in hundredths of a degree. */
function segments(lines: number[][]): number[] {
  const all: number[] = []
  for (const line of lines) {
    for (let i = 0; i + 3 < line.length; i += 2) {
      const [lon, lat, nextLon, nextLat] = line.slice(i, i + 4)
      // The map is cut there, it is no coast
      if ((Math.abs(lon) > 17990 && Math.abs(nextLon) > 17990) || lat < -8990 || nextLat < -8990) continue
      all.push(...pointAt([lat / 100, lon / 100], ABOVE_KM), ...pointAt([nextLat / 100, nextLon / 100], ABOVE_KM))
    }
  }
  return all
}

function thinLines(positions: number[], color: string, opacity = 1) {
  const geometry = new BufferGeometry().setAttribute('position', new Float32BufferAttribute(positions, 3))
  return new LineSegments(geometry, new LineBasicMaterial({ color, opacity, transparent: opacity < 1 }))
}

function thickLine(points: Point[], color: string, width: number, dash = 0) {
  const line = new Line2(
    new LineGeometry().setPositions(points.flat()),
    new LineMaterial({ color, linewidth: width, dashed: dash > 0, dashSize: dash, gapSize: dash * 0.8 }),
  )
  return line.computeLineDistances()
}

/** Points of a ring without jumps from 180° E to 180° W. A ring around the South Pole gets a way over the pole. */
function unwrap(ring: number[]): [lon: number, lat: number][] {
  const points: [number, number][] = []
  let shift = 0
  for (let i = 0; i < ring.length; i += 2) {
    if (i && Math.abs(ring[i] - ring[i - 2]) > 18000) shift += ring[i] < ring[i - 2] ? 36000 : -36000
    points.push([ring[i] + shift, ring[i + 1]])
  }
  const [first, last] = [points[0][0], points[points.length - 1][0]]
  return Math.abs(last - first) > 18000 ? [...points, [last, -9000], [first, -9000]] : points
}

/** Seas and land. The coasts are drawn over it as lines, because the picture is too rough for them. */
function earth() {
  const canvas = document.createElement('canvas')
  canvas.width = 4096
  canvas.height = 2048
  const context = canvas.getContext('2d')!
  context.fillStyle = SEA
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.fillStyle = LAND
  context.beginPath()
  for (const ring of world.land) {
    const outline = unwrap(ring)
    // What reaches over the edge of the map continues on its other side
    for (const shift of [-36000, 0, 36000]) {
      outline.forEach(([lon, lat], i) => {
        const [x, y] = [((lon + shift + 18000) / 36000) * canvas.width, ((9000 - lat) / 18000) * canvas.height]
        if (i) context.lineTo(x, y)
        else context.moveTo(x, y)
      })
      context.closePath()
    }
  }
  context.fill('evenodd')
  const texture = new CanvasTexture(canvas)
  texture.colorSpace = SRGBColorSpace
  texture.anisotropy = 4

  const [columns, rows] = [360, 180]
  const positions: number[] = []
  const uvs: number[] = []
  const faces: number[] = []
  for (let row = 0; row <= rows; row++) {
    for (let column = 0; column <= columns; column++) {
      positions.push(...pointAt([90 - (180 * row) / rows, (360 * column) / columns - 180]))
      uvs.push(column / columns, 1 - row / rows)
      if (row < rows && column < columns) {
        const at = row * (columns + 1) + column
        faces.push(at, at + columns + 1, at + 1, at + 1, at + columns + 1, at + columns + 2)
      }
    }
  }
  const geometry = new BufferGeometry()
    .setAttribute('position', new Float32BufferAttribute(positions, 3))
    .setAttribute('uv', new Float32BufferAttribute(uvs, 2))
    .setIndex(faces)
  const group = new Group()
  group.add(new Mesh(geometry, new MeshBasicMaterial({ map: texture })))

  const grid: number[][] = []
  for (let lon = -180; lon < 180; lon += 10) grid.push(Array.from({ length: 81 }, (_, i) => [lon * 100, (i * 2 - 80) * 100]).flat())
  for (let lat = -80; lat <= 80; lat += 10) grid.push(Array.from({ length: 181 }, (_, i) => [(i * 2 - 180) * 100, lat * 100]).flat())
  group.add(thinLines(segments(grid), GRID, 0.5), thinLines(segments(world.borders), BORDER), thinLines(segments(world.land), COAST))
  return group
}

/** A transparent shell with lines around and along it, which show its shape. */
function shell({ center, axis, long, across }: Ellipsoid, color: string) {
  const along: number[] = []
  const around = 72
  const steps = 24
  const point = (tilt: number, turn: number) => [Math.sin(tilt) * Math.cos(turn), Math.cos(tilt), Math.sin(tilt) * Math.sin(turn)]
  const add = (from: number[], to: number[]) => along.push(...from, ...to)
  for (let i = 1; i < steps; i++) {
    for (let k = 0; k < around; k++) {
      const tilt = (i / steps) * Math.PI
      add(point(tilt, (k / around) * 2 * Math.PI), point(tilt, ((k + 1) / around) * 2 * Math.PI))
    }
  }
  for (let i = 0; i < steps; i++) {
    for (let k = 0; k < around; k++) {
      const turn = (i / steps) * 2 * Math.PI
      add(point((k / around) * Math.PI, turn), point(((k + 1) / around) * Math.PI, turn))
    }
  }
  const surface = new Mesh(
    new SphereGeometry(1, 128, 96),
    new MeshBasicMaterial({ color, opacity: 0.1, transparent: true, depthWrite: false, side: DoubleSide }),
  )
  const group = new Group()
  group.add(surface, thinLines(along, color, 0.3))

  // The y axis of the unit sphere becomes the axis of the ellipsoid
  const y = vector(axis)
  const x = new Vector3().crossVectors(vector(center), y).normalize()
  const z = new Vector3().crossVectors(x, y)
  group.matrixAutoUpdate = false
  group.matrix = new Matrix4()
    .makeBasis(x, y, z)
    .setPosition(vector(center))
    .multiply(new Matrix4().makeScale(across, long, across))
  return group
}

/** Round points of the same size at every distance. */
function dots(points: Point[], colors: string[], size: number) {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 64
  const context = canvas.getContext('2d')!
  for (const [radius, color] of [[32, '#666'], [24, '#fff']] as const) {
    context.fillStyle = color
    context.beginPath()
    context.arc(32, 32, radius, 0, 2 * Math.PI)
    context.fill()
  }
  const geometry = new BufferGeometry()
    .setAttribute('position', new Float32BufferAttribute(points.flat(), 3))
    .setAttribute('color', new Float32BufferAttribute(colors.flatMap((color) => new Color(color).toArray()), 3))
  const material = new PointsMaterial({
    size, sizeAttenuation: false, vertexColors: true, map: new CanvasTexture(canvas), alphaTest: 0.5, transparent: true, depthTest: false,
  })
  const result = new Points(geometry, material)
  result.renderOrder = 3
  return result
}

function release(object: Object3D) {
  object.traverse((one) => {
    if (one instanceof Mesh || one instanceof LineSegments || one instanceof Points) {
      one.geometry.dispose()
      const material = one.material as MeshBasicMaterial
      material.map?.dispose()
      material.dispose()
    }
  })
}

interface Label {
  text: string
  point: Vector3
  element: HTMLElement
}

/** Draws the globe into an element. Throws when the browser has no WebGL. */
export function createGlobe(
  container: HTMLElement,
  { sites, colors, match, ranges }: { sites: Site[]; colors: Record<string, string>; match?: GmnMatch; ranges: Range[] },
): GlobeScene {
  // The buffer is kept for printing
  const renderer = new WebGLRenderer({ antialias: true, preserveDrawingBuffer: true })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.domElement.setAttribute('aria-hidden', 'true')
  container.append(renderer.domElement)

  const scene = new Scene()
  scene.background = new Color(BACKGROUND)
  scene.add(earth())

  const color = (station: string) => colors[station] ?? OTHER_COLOR
  const shells = new Map(ranges.map((range) => [range.id, shell(range.shape, color(range.station))]))
  scene.add(...shells.values())

  const ground = [gravesPoint, ...sites.map(({ place }) => stationPoint(place))]
  const watched = ground.map(vector)
  let meteor: Vector3 | null = null
  if (match) {
    const path = match.trajectory
    const [start, end] = extent(path)
    meteor = vector(pathPoint(path, path.length / 2))
    watched.push(vector(pathPoint(path, start)), vector(pathPoint(path, end)))
    const seen = thickLine([pathPoint(path, 0), pathPoint(path, path.length)], PATH_COLOR, 5)
    const unseen = [[start, 0], [path.length, end]]
      .filter(([from, to]) => to > from)
      .map(([from, to]) => thickLine([pathPoint(path, from), pathPoint(path, to)], PATH_COLOR, 3, 2))
    // Where it was above the ground
    const below = (km: number) => pointAt(placeAt(path, km), ABOVE_KM)
    const shadow = thickLine([below(start), below(end)], PATH_COLOR, 1.5, 4)
    const heights = [start, end].map((km) => thickLine([below(km), pathPoint(path, km)], PATH_COLOR, 1, 4))
    for (const line of [seen, ...unseen]) line.renderOrder = 2
    scene.add(seen, ...unseen, shadow, ...heights)

    const heard = reflections(match, sites)
    for (const { station, from, to } of heard) scene.add(thinLines([...gravesPoint, ...from, ...from, ...to], color(station), 0.8))
    if (heard.length) scene.add(dots(heard.map(({ from }) => from), heard.map(({ station }) => color(station)), 9))
  }
  scene.add(dots(ground, ['#ffffff', ...sites.map(({ stations }) => color(stations[0]))], 14))

  const labels = [{ text: 'GRAVES', place: GRAVES }, ...sites.map(({ place, stations }) => ({ text: stations.join(', '), place }))].map(
    ({ text, place }): Label => {
      const element = document.createElement('span')
      element.className = 'globe-label'
      element.textContent = text
      element.setAttribute('aria-hidden', 'true')
      container.append(element)
      return { text, element, point: vector(stationPoint(place)) }
    },
  )

  const middle = new Box3().setFromPoints(watched).getCenter(new Vector3())
  const radius = Math.max(150, ...watched.map((point) => point.distanceTo(middle)))
  middle.setLength(EARTH_KM)

  const camera = new PerspectiveCamera(FIELD_OF_VIEW, 1, 1, FARTHEST_KM)
  camera.up.copy(middle).normalize()
  camera.position.copy(middle).multiplyScalar(2)
  const controls = new OrbitControls(camera, renderer.domElement)
  controls.enablePan = false
  controls.maxDistance = FARTHEST_KM
  controls.touches.TWO = TOUCH.DOLLY_ROTATE
  // One finger up or down scrolls the page, sideways it turns the globe; two fingers do the rest
  renderer.domElement.style.touchAction = 'pan-y'
  const keepScrolling = (event: WheelEvent) => {
    if (!event.ctrlKey) event.stopPropagation()
  }
  container.addEventListener('wheel', keepScrolling, { capture: true })

  let frame = 0
  function drawLabels() {
    const { clientWidth: width, clientHeight: height } = container
    const spots = labels.map(({ text, point }) => {
      const { x, y } = point.clone().project(camera)
      return { x: ((x + 1) / 2) * width, y: ((1 - y) / 2) * height, width: text.length * LETTER + LABEL_PADDING }
    })
    // From far away the names would cover each other. On a phone they would cover the meteor.
    const close = camera.position.distanceTo(middle) < NAMES_KM
    const shown = labels.map((_, i) => i === 0 || (close && width >= 600))
    const sides = placeLabels(spots.filter((_, i) => shown[i]), [0, 0, width, height])
    let next = 0
    labels.forEach(({ element }, i) => {
      element.hidden = !shown[i]
      if (!shown[i]) return
      element.dataset.side = sides[next++]
      element.style.left = `${spots[i].x}px`
      element.style.top = `${spots[i].y}px`
    })
  }
  function draw() {
    frame = 0
    const away = camera.position.distanceTo(controls.target)
    camera.near = away / 50
    camera.far = away + 2 * EARTH_KM
    camera.updateProjectionMatrix()
    renderer.render(scene, camera)
    drawLabels()
  }
  const redraw = () => {
    frame ||= requestAnimationFrame(draw)
  }
  controls.addEventListener('change', redraw)

  /** Looks at a target from a compass direction in degrees, `down` degrees from the vertical. */
  function look(target: Vector3, away: number, from: number, down: number) {
    const up = camera.up
    const east = new Vector3(0, 0, 1).cross(up).normalize()
    const north = up.clone().cross(east)
    const side = north.multiplyScalar(Math.cos(from * DEGREE)).addScaledVector(east, Math.sin(from * DEGREE))
    // The whole Earth turns around its centre. Elsewhere the camera stays above the horizon, so out of the ground.
    const centre = target.lengthSq() === 0
    controls.minDistance = centre ? EARTH_KM + 200 : NEAREST_KM
    controls.maxPolarAngle = centre ? Math.PI : LOWEST
    controls.target.copy(target)
    camera.position
      .copy(target)
      .addScaledVector(up, away * Math.cos(down * DEGREE))
      .addScaledVector(side, away * Math.sin(down * DEGREE))
    controls.update()
    redraw()
  }
  function view(name: View) {
    // The whole circle has to fit into the narrower side
    const fit = (km: number) => km / Math.sin((FIELD_OF_VIEW / 2) * DEGREE) / Math.min(1, camera.aspect)
    if (name === 'overview') look(middle, fit(radius) * 1.05, 180, 50)
    if (name === 'above') look(middle, fit(radius) * 1.1, 180, 0.5)
    if (name === 'earth') look(new Vector3(), fit(EARTH_KM * 1.05), 180, 0.5)
    if (name === 'meteor' && meteor) look(meteor, fit(55), 180, 70)
  }

  let placed = false
  const resize = new ResizeObserver(() => {
    const { clientWidth: width, clientHeight: height } = container
    if (!width || !height) return
    renderer.setSize(width, height)
    camera.aspect = width / height
    if (!placed) view('overview')
    placed = true
    redraw()
  })
  resize.observe(container)

  return {
    show(ids) {
      for (const [id, one] of shells) one.visible = ids.includes(id)
      redraw()
    },
    view,
    turn(around, down) {
      const offset = camera.position.clone().sub(controls.target)
      const away = offset.length()
      const up = camera.up
      const angle = Math.min(controls.maxPolarAngle - 0.01, Math.max(0.01, offset.angleTo(up) + down * DEGREE))
      const flat = offset.projectOnPlane(up).normalize().applyAxisAngle(up, around * DEGREE)
      camera.position
        .copy(controls.target)
        .addScaledVector(up, away * Math.cos(angle))
        .addScaledVector(flat, away * Math.sin(angle))
      controls.update()
      redraw()
    },
    zoom(factor) {
      const offset = camera.position.clone().sub(controls.target)
      offset.setLength(Math.min(FARTHEST_KM, Math.max(controls.minDistance, offset.length() * factor)))
      camera.position.copy(controls.target).add(offset)
      controls.update()
      redraw()
    },
    dispose() {
      cancelAnimationFrame(frame)
      resize.disconnect()
      container.removeEventListener('wheel', keepScrolling, { capture: true })
      controls.dispose()
      release(scene)
      renderer.dispose()
      renderer.forceContextLoss()
      container.replaceChildren()
    },
  }
}
