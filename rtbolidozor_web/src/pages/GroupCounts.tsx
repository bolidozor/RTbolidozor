import type { MultiStationEvent } from '../lib/api'
import { groupCounts } from '../lib/meteor'
import './GroupCounts.css'

/** How well a meteor was observed: stations, cameras and where the Doppler shift of its head could be measured. */
export default function GroupCounts({ group }: { group: MultiStationEvent }) {
  const { stations, cameras, measured } = groupCounts(group)
  const counts: [label: string, value: string, known: boolean][] = [
    ['Stations', String(stations), true],
    ['GMN cameras', cameras === null ? 'no match' : String(cameras), cameras !== null],
    ['Doppler measured', measured === null ? 'not processed' : `${measured} of ${stations}`, measured !== null],
  ]
  return (
    <dl className="group-counts">
      {counts.map(([label, value, known]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd className={known ? 'numeric' : 'unknown'}>{value}</dd>
        </div>
      ))}
    </dl>
  )
}
