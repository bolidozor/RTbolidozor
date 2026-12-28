import { useMemo } from 'react'
import ReactApexChart from 'react-apexcharts'
import type { GmnMatch } from '../lib/api'
import { sideViewChart } from '../lib/charts'

/** The meteor from the side, with the places where each station heard it. */
export default function SideView({ match, colors }: { match: GmnMatch; colors: Record<string, string> }) {
  const chart = useMemo(() => sideViewChart(match, colors), [match, colors])
  return (
    <section aria-label="Side view">
      <h3>Side view and reflection points</h3>
      <p className="muted">Height against the distance along the path. Dashed where the cameras did not see the meteor.</p>
      <ReactApexChart type="line" height={300} options={chart.options} series={chart.series} />
    </section>
  )
}
