import { useMemo, useState, type ReactNode } from 'react'
import ReactApexChart from 'react-apexcharts'
import { statsUrl, type Stats } from '../lib/api'
import {
  annualChart,
  dailyChart,
  durationChart,
  frequencyChart,
  hourlyChart,
  multiStationChart,
  stationsChart,
  workingStationsChart,
  type Chart,
  type Period,
} from '../lib/charts'
import { formatAge } from '../lib/time'
import { useJson } from '../lib/useJson'
import './Stats.css'
import { Notice, PageHead, Segmented } from './ui'

const PERIODS: Record<Period, { button: string; span: string; unit: string }> = {
  '5year': { button: '5 years', span: '5 years', unit: 'week, last 5 years' },
  year: { button: 'Year', span: '1 year', unit: 'day, last 365 days' },
  month: { button: 'Month', span: '30 days', unit: 'day, last 30 days' },
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
}

interface ChartCardProps {
  title: string
  note?: string
  chart: Chart
  type?: 'bar' | 'line'
  height: number
  full?: boolean
  children?: ReactNode
}

function ChartCard({ title, note, chart, type = 'bar', height, full, children }: ChartCardProps) {
  return (
    <section className={`card ${full ? 'full' : ''}`}>
      <h2>{title}</h2>
      {note && <p className="muted">{note}</p>}
      {children}
      <ReactApexChart type={type} height={height} options={chart.options} series={chart.series} />
    </section>
  )
}

function StatsContent({ stats }: { stats: Stats }) {
  const [period, setPeriod] = useState<Period>('year')
  const [station, setStation] = useState('all')
  const [multi, setMulti] = useState(false)
  const [normalized, setNormalized] = useState(false)

  const { summary } = stats
  const charts = useMemo(() => {
    const selection = { period, station, normalized }
    return {
      daily: dailyChart(stats, selection),
      multi: multiStationChart(stats, selection),
      working: workingStationsChart(stats, selection),
      hourly: hourlyChart(stats, selection),
      annual: annualChart(stats),
      stations: stationsChart(stats),
      duration: durationChart(stats),
      frequency: frequencyChart(stats),
    }
  }, [stats, period, station, normalized])

  return (
    <>
      <dl className="figures">
        <Figure label="detector records" value={summary.total_events.toLocaleString('en')} />
        <Figure label="multi-station events" value={summary.total_multibolid.toLocaleString('en')} />
        <Figure label={`active stations, ${PERIODS[period].span}`} value={String(summary[`active_stations_${period}`])} />
        <Figure label="average duration" value={summary.avg_duration ? `${summary.avg_duration.toFixed(2)} s` : '—'} />
      </dl>

      <div className="controls">
        <Segmented
          label="Period"
          options={(Object.keys(PERIODS) as Period[]).map((key) => [key, PERIODS[key].button])}
          value={period}
          onChange={setPeriod}
        />
        <Segmented
          label="Hours of the day"
          options={[
            [false, 'Counts'],
            [true, 'Normalized'],
          ]}
          value={normalized}
          onChange={setNormalized}
        />
        <label className="field">
          Station
          <select value={station} onChange={(e) => setStation(e.target.value)}>
            <option value="all">All stations</option>
            {stats.station_totals.map((s) => (
              <option key={s.station}>{s.station}</option>
            ))}
          </select>
        </label>
      </div>

      <div className="charts">
        <ChartCard
          title={`${multi ? 'Multi-station events' : 'Detections'} per ${PERIODS[period].unit}`}
          chart={(multi && charts.multi) || charts.daily}
          height={240}
          full
        >
          {charts.multi && (
            <Segmented
              label="Show"
              options={[
                [false, 'Detections'],
                [true, 'Multi-station'],
              ]}
              value={multi}
              onChange={setMulti}
            />
          )}
        </ChartCard>
        {charts.working && (
          <ChartCard
            title={`Working stations per day, last ${period === 'year' ? '365 days' : PERIODS[period].span}`}
            note={`Stations that sent a detection or a snapshot that day${period === '5year' ? ', weekly average' : ''}`}
            chart={charts.working}
            height={240}
            full
          />
        )}
        <ChartCard
          title="Activity by hour of the day (UTC)"
          note={`${period === 'month' ? 'Last month' : 'Last year'}${normalized ? ', relative to the busiest hour' : ''}`}
          chart={charts.hourly}
          height={240}
        />
        <ChartCard title="Busiest stations" note="All records in the database, not adjusted for how long a station has run" chart={charts.stations} height={240} />
        <ChartCard
          title="Activity through the year"
          note="1× is the yearly average. Each station is compared with its own usual level, on days when it worked."
          chart={charts.annual}
          type="line"
          height={260}
          full
        />
        <ChartCard title="Duration" note="Detections up to 10 s, logarithmic scale" chart={charts.duration} height={240} />
        <ChartCard title="Peak frequency" note="All detections" chart={charts.frequency} height={240} />
      </div>
    </>
  )
}

export default function StatsPage() {
  const { data: stats, loading, error } = useJson<Stats>(statsUrl)
  return (
    <div className="page stats-view">
      <PageHead title="Statistics">{stats && `Updated ${formatAge(stats.generated_at)}`}</PageHead>
      {loading && <Notice>Loading statistics…</Notice>}
      {error && <Notice error>{error}</Notice>}
      {stats && <StatsContent stats={stats} />}
    </div>
  )
}
