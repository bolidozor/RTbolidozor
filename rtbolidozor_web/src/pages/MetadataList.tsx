import type { Metadata } from '../lib/api'
import './MetadataList.css'

export default function MetadataList({ metadata }: { metadata?: Metadata }) {
  const entries = Object.entries(metadata ?? {})
  if (!entries.length) return null
  return (
    <div className="metadata">
      <h4>Metadata</h4>
      <dl>
        {entries.map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
