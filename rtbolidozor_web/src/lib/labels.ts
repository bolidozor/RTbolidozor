export const DIRECTIONS = ['top', 'right', 'bottom', 'left'] as const
export type Direction = (typeof DIRECTIONS)[number]

export interface Label {
  x: number
  y: number
  width: number
}
export type Box = [left: number, top: number, right: number, bottom: number]

const HEIGHT = 28
const GAP = 8
const POINT = 9
const ROUNDS = 4
// Better a label on the edge of another label than on a point
const COVERED_POINT = 3

function boxOf({ x, y, width }: Label, direction: Direction): Box {
  if (direction === 'top') return [x - width / 2, y - GAP - HEIGHT, x + width / 2, y - GAP]
  if (direction === 'bottom') return [x - width / 2, y + GAP, x + width / 2, y + GAP + HEIGHT]
  if (direction === 'right') return [x + GAP, y - HEIGHT / 2, x + GAP + width, y + HEIGHT / 2]
  return [x - GAP - width, y - HEIGHT / 2, x - GAP, y + HEIGHT / 2]
}

function overlap(a: Box, b: Box): number {
  return Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) * Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]))
}

/** Sides on which the labels of map points cover each other and the points least and stay on the map. All in pixels. */
export function placeLabels(labels: Label[], map: Box): Direction[] {
  const points = labels.map(({ x, y }): Box => [x - POINT, y - POINT, x + POINT, y + POINT])
  const cost = (directions: Direction[], i: number, direction: Direction) => {
    const box = boxOf(labels[i], direction)
    const hidden = (box[2] - box[0]) * HEIGHT - overlap(box, map)
    return labels.reduce(
      (sum, other, j) =>
        j === i ? sum : sum + overlap(box, boxOf(other, directions[j])) + COVERED_POINT * overlap(box, points[j]),
      hidden,
    )
  }
  // Labels are improved one by one, which can get stuck, so it starts from every side
  const attempts = DIRECTIONS.map((side) => {
    const directions: Direction[] = labels.map(() => side)
    for (let round = 0; round < ROUNDS; round++) {
      labels.forEach((_, i) => {
        directions[i] = DIRECTIONS.reduce((best, next) => (cost(directions, i, next) < cost(directions, i, best) ? next : best))
      })
    }
    return {
      directions,
      total: directions.reduce((sum, direction, i) => sum + cost(directions, i, direction), 0),
    }
  })
  return attempts.reduce((best, next) => (next.total < best.total ? next : best)).directions
}
