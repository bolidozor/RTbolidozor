import { useEffect, useRef } from 'react'

const WIDTH = 480
const HEIGHT = 220

// From silence to the strongest signal.
const COLORS = [
  [14, 10, 22],
  [48, 22, 92],
  [128, 38, 128],
  [222, 73, 104],
  [254, 159, 109],
  [252, 236, 190],
]

function color(level: number): number[] {
  const at = Math.max(0, Math.min(0.999, level)) * (COLORS.length - 1)
  const i = Math.floor(at)
  return COLORS[i].map((from, channel) => from + (COLORS[i + 1][channel] - from) * (at - i))
}

/** Strength of a meteor echo: a head echo falling in frequency, then a fading trail. */
function echo(x: number, y: number, start: number, center: number, power: number, length: number): number {
  const t = x - start
  if (t < 0) return 0
  const head = center - 95 * Math.exp(-t / 9)
  const headEcho = Math.exp(-(((y - head) / 2.5) ** 2)) * Math.exp(-t / 26)
  const drift = center + Math.sin(t / 17) * 1.5
  const width = 2.5 + 5 * Math.exp(-t / (length / 2))
  const trail =
    Math.exp(-(((y - drift) / width) ** 2)) * Math.exp(-t / length) * Math.min(1, t / 14) * (0.85 + 0.15 * Math.cos(t / 5))
  return power * (0.6 * headEcho + trail)
}

/** A drawing of what a station records: time goes right, frequency up. */
export default function Waterfall() {
  const canvas = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const context = canvas.current?.getContext('2d')
    if (!context) return
    const image = context.createImageData(WIDTH, HEIGHT)
    let seed = 7
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647
    for (let y = 0; y < HEIGHT; y++) {
      for (let x = 0; x < WIDTH; x++) {
        const noise = 0.03 + 0.2 * random() ** 3
        const level =
          noise +
          echo(x, y, 170, 128, 1, 130) * (0.8 + 0.2 * random()) +
          echo(x, y, 60, 134, 0.45, 18) +
          echo(x, y, 405, 126, 0.55, 30)
        const [r, g, b] = color(level)
        image.data.set([r, g, b, 255], (y * WIDTH + x) * 4)
      }
    }
    context.putImageData(image, 0, 0)
  }, [])

  return (
    <canvas
      ref={canvas}
      width={WIDTH}
      height={HEIGHT}
      role="img"
      aria-label="Drawing of a meteor echo in a radio recording: a quickly falling head echo followed by a fading trail"
    />
  )
}
