export type Decibels = [low: number, high: number]

/** What the ends of the color scale mean, in decibels over the mean noise. */
export const SCALE: Decibels = [-3.6, 30.4]
/** Range of the gray pictures of reports that don't say it. */
const OLD_PICTURES: Decibels = [3, 25]

const VIRIDIS = [
  '#440154', '#48186a', '#472d7b', '#424086', '#3b528b', '#33638d', '#2c728e', '#26828e', '#21918c',
  '#1fa088', '#28ae80', '#3fbc73', '#5ec962', '#84d44b', '#addc30', '#d8e219', '#fde725',
]
export const GRADIENT = `linear-gradient(to right, ${VIRIDIS.join(', ')})`

/** Values of one channel, 0 red to 2 blue, for evenly spaced grays, as feFuncR and the others take them. */
export function channelTable(channel: 0 | 1 | 2): string {
  return VIRIDIS.map((color) => (parseInt(color.slice(1 + 2 * channel, 3 + 2 * channel), 16) / 255).toFixed(3)).join(' ')
}

/** Line that turns the gray of a picture into a place on the color scale, both from 0 to 1. */
export function grayToScale([low, high]: Decibels = OLD_PICTURES): { slope: number; intercept: number } {
  const length = SCALE[1] - SCALE[0]
  return { slope: (high - low) / length, intercept: (low - SCALE[0]) / length }
}
