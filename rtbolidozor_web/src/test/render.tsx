import { render } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router'
import { vi } from 'vitest'
import App from '../App'

type Answers = Record<string, unknown>

/**
 * Answers fetch by the longest matching beginning of the address. An Error as
 * the answer means HTTP 500. Returns the list of addresses asked for.
 */
export function mockApi(answers: Answers): string[] {
  const requests: string[] = []
  vi.stubGlobal('fetch', async (url: string) => {
    requests.push(url)
    const prefix = Object.keys(answers)
      .filter((key) => url.startsWith(key))
      .sort((a, b) => b.length - a.length)[0]
    if (prefix === undefined) throw new Error(`Unexpected request: ${url}`)
    const answer = answers[prefix]
    return answer instanceof Error ? new Response('', { status: 500 }) : Response.json(answer)
  })
  return requests
}

export function renderApp(path: string) {
  let location = ''
  function Address() {
    const { pathname, search } = useLocation()
    location = pathname + decodeURIComponent(search)
    return null
  }
  const result = render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Address />
    </MemoryRouter>,
  )
  return { ...result, address: () => location }
}
