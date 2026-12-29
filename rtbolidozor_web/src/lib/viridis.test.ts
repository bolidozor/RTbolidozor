import { expect, it } from 'vitest'
import { channelTable, grayToScale, SCALE } from './viridis'

it('gives the same loudness the same color in old and new pictures', () => {
  expect(grayToScale(SCALE)).toEqual({ slope: 1, intercept: 0 })
  const { slope, intercept } = grayToScale()
  // 14 dB is in the middle of the old range
  expect(intercept + slope / 2).toBeCloseTo((14 - SCALE[0]) / (SCALE[1] - SCALE[0]))
})

it('goes from dark violet to yellow', () => {
  const ends = ([0, 1, 2] as const).map((channel) => channelTable(channel).split(' ').map(Number)).map((v) => [v[0], v.at(-1)])
  expect(ends).toEqual([[0.267, 0.992], [0.004, 0.906], [0.329, 0.145]])
})
