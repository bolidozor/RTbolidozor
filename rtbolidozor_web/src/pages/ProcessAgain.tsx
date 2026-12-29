import { useEffect, useRef, useState } from 'react'
import { getJson, type ReportTask } from '../lib/api'
import { formatDateTime } from '../lib/time'

const REFRESH = 2000

const isActive = (task: ReportTask | null) => task?.state === 'waiting' || task?.state === 'running'

/** A button for staff that measures one multi-station event again, and what the server is doing with it. */
export default function ProcessAgain({ id, onDone }: { id: string; onDone: () => void }) {
  const url = `/portal/multibolid/${id}/report/`
  const [task, setTask] = useState<ReportTask | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const active = isActive(task)
  const wasActive = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    // Visitors do not have to know about a button that is not for them
    getJson<ReportTask>(url, controller.signal).then(setTask, () => {})
    return () => controller.abort()
  }, [url])

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    const timer = setInterval(() => {
      getJson<ReportTask>(url, controller.signal).then(
        (answer) => {
          setTask(answer)
          setProblem(null)
        },
        () => {
          if (!controller.signal.aborted) setProblem('The server does not answer, trying again.')
        },
      )
    }, REFRESH)
    return () => {
      clearInterval(timer)
      controller.abort()
    }
  }, [active, url])

  useEffect(() => {
    if (wasActive.current && task?.state === 'done') onDone()
    wasActive.current = active
  }, [active, task, onDone])

  if (!task?.allowed) return null

  const start = async () => {
    setSending(true)
    setProblem(null)
    try {
      const response = await fetch(url, { method: 'POST', headers: { Accept: 'application/json', 'X-CSRFToken': task.token ?? '' } })
      if (!response.ok) throw new Error(String(response.status))
      setTask((await response.json()) as ReportTask)
    } catch {
      setProblem('The processing could not be started. Reload the page and try again.')
    }
    setSending(false)
  }

  const text = {
    waiting: 'Waiting for a free worker…',
    running: 'Processing…',
    done: `Processed again ${formatDateTime(task.ended)}.`,
    failed: `Processing failed ${formatDateTime(task.ended)}: ${task.message}`,
  }
  return (
    <div className="process-again">
      <button type="button" className="button" onClick={start} disabled={active || sending || !task.possible}>
        Process again
      </button>
      <p role="status" className={task.state === 'failed' || problem ? 'bad' : 'muted'}>
        {problem ??
          (task.state
            ? text[task.state]
            : task.possible
              ? 'Finds the head echoes and makes the report again.'
              : 'Only events with verified times can be processed.')}{' '}
        {task.log && <a href={task.log}>Log</a>}
      </p>
    </div>
  )
}
