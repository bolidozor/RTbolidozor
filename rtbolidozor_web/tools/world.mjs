// Makes src/assets/world.json, the coasts and borders of the globe, from Natural Earth (public domain).
// Europe is detailed, the rest of the world rough. Coordinates are hundredths of a degree: [lon, lat, lon, lat, ...].
//   npm install --no-save world-atlas@2 topojson-client@3 topojson-simplify@3 && node tools/world.mjs
import { readFileSync, writeFileSync } from 'node:fs'
import { feature, mesh } from 'topojson-client'
import { presimplify, simplify, sphericalTriangleArea } from 'topojson-simplify'

const near = ([lon, lat]) => lon > -12 && lon < 32 && lat > 35 && lat < 61

const world = JSON.parse(readFileSync('node_modules/world-atlas/countries-50m.json'))
const weighted = presimplify(world, (triangle) => sphericalTriangleArea(triangle) * (triangle.some(near) ? 400 : 1))
const small = simplify(weighted, 2.5e-5)

function flat(line) {
  const points = line.map(([lon, lat]) => [Math.round(lon * 100), Math.round(lat * 100)])
  return points.filter((point, i) => !i || `${point}` !== `${points[i - 1]}`).flat()
}

function size(ring) {
  const range = (values) => Math.max(...values) - Math.min(...values)
  return range(ring.map(([lon]) => lon)) + range(ring.map(([, lat]) => lat))
}

const { features } = feature(small, small.objects.land)
const polygons = features.flatMap(({ geometry: { type, coordinates } }) => (type === 'Polygon' ? [coordinates] : coordinates))
const land = polygons
  .flat()
  .filter((ring) => size(ring) > (ring.some(near) ? 0.25 : 2))
  .map(flat)
  .filter((ring) => ring.length >= 8)
const borders = mesh(small, small.objects.countries, (a, b) => a !== b)
  .coordinates.map(flat)
  .filter((line) => line.length >= 4)
writeFileSync('src/assets/world.json', JSON.stringify({ land, borders }))
