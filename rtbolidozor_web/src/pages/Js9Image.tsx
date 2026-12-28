import { useEffect, useId, useRef, useState } from 'react'
import { loadJS9 } from '../lib/js9'
import { Notice } from './ui'

/** An interactive JS9 display with one FITS file. */
export default function Js9Image({ url }: { url: string }) {
  const id = `js9-${useId().replace(/\W/g, '')}`
  const frame = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    let close: (() => void) | undefined
    loadJS9().then(
      (js9) => {
        if (cancelled) return
        // JS9 takes its size from these attributes, not from the style sheet.
        const display = document.getElementById(id)!
        display.dataset.width = `${frame.current!.clientWidth}px`
        display.dataset.height = `${Math.min(frame.current!.clientWidth, 400)}px`
        js9.AddDivs(id)
        js9.Load(url, { display: id, onload: () => js9.SetColormap('b', { display: id }) })
        close = () => js9.CloseImage({ display: id })
      },
      (reason: Error) => {
        if (!cancelled) setError(reason.message)
      },
    )
    return () => {
      cancelled = true
      close?.()
    }
  }, [id, url])

  if (error) return <Notice error>{error}</Notice>
  // No JS9 class here: at its start JS9 would take over the element by itself, in the wrong size.
  return (
    <div ref={frame}>
      <div id={id} />
    </div>
  )
}
