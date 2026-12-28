import { useEffect, useState } from 'react'
import { getJson } from './api'

interface Loaded<T> {
  key: string
  data: T | null
  error: string | null
}

/**
 * Loads JSON from `url`, again whenever `url` or `version` changes.
 * While a new address loads, `data` still holds the previous answer.
 * `load` must be the same function every time.
 */
export function useJson<T>(
  url: string | null,
  version = 0,
  load: (url: string, signal: AbortSignal) => Promise<T> = getJson,
) {
  const key = `${version} ${url}`
  const [state, setState] = useState<Loaded<T>>({ key: '', data: null, error: null })

  useEffect(() => {
    if (url === null) return
    const controller = new AbortController()
    load(url, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ key, data, error: null })
      },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setState({ key, data: null, error: error instanceof Error ? error.message : String(error) })
        }
      },
    )
    return () => controller.abort()
  }, [url, key, load])

  const loading = url !== null && state.key !== key
  return { data: state.data, error: loading ? null : state.error, loading }
}
