import { describe, expect, it } from 'vitest'
import { placeLabels, type Box } from './labels'

const MAP: Box = [0, 0, 1000, 500]

describe('placeLabels', () => {
  it('keeps the labels of close stations apart and off the points', () => {
    // Třebíč, Františkovy Lázně, Jindřichův Hradec and Žebrák on a map that reaches to GRAVES
    const stations = [
      { x: 548, y: 144, width: 125 },
      { x: 387, y: 80, width: 71 },
      { x: 508, y: 150, width: 116 },
      { x: 457, y: 97, width: 98 },
    ]
    expect(placeLabels(stations, [0, 0, 624, 420])).toEqual(['top', 'left', 'bottom', 'top'])
  })

  it('keeps a label on the map', () => {
    expect(placeLabels([{ x: 500, y: 10, width: 80 }], MAP)).toEqual(['bottom'])
    expect(placeLabels([{ x: 990, y: 250, width: 80 }], MAP)).toEqual(['left'])
  })

  it('puts a lone label above its point', () => {
    expect(placeLabels([{ x: 500, y: 250, width: 80 }], MAP)).toEqual(['top'])
    expect(placeLabels([], MAP)).toEqual([])
  })
})
