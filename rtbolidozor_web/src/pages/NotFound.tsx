import { Link } from 'react-router'
import { PageHead } from './ui'

export default function NotFound() {
  return (
    <div className="page">
      <PageHead title="Page not found" />
      <Link to="/">Back to the home page</Link>
    </div>
  )
}
