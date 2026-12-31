import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { MultiStationEvent } from '../lib/api'
import { event, gmnMatch, group, MARKS_URL, meteorReport, observatory, page, rating, REPORT_URL, reportMarks, snapshot, station, stationSnapshots, stats, timeStatistics } from '../test/data'
import { mockApi, renderApp } from '../test/render'

// jsdom cannot draw SVG charts; the chart data has its own tests.
vi.mock('react-apexcharts', () => ({
  default: ({ series }: { series: { name: string }[] }) => <div data-testid="chart">{series[0].name}</div>,
}))

const EVENTS = '/events?from=2026-12-27T10:00&to=2026-12-27T11:00'

describe('application', () => {
  it('shows the home page and follows the menu', async () => {
    const { address } = renderApp('/')
    expect(screen.getByRole('heading', { level: 1, name: /Hear meteors/ })).toBeInTheDocument()
    await userEvent.click(within(screen.getByRole('navigation', { name: 'Main' })).getByRole('link', { name: 'About' }))
    expect(screen.getByRole('heading', { name: 'About Bolidozor' })).toBeInTheDocument()
    expect(address()).toBe('/about')
  })

  it('opens and closes the menu on small screens', async () => {
    renderApp('/')
    const menu = within(screen.getByRole('navigation', { name: 'Mobile' }))
    const more = menu.getByRole('button', { name: 'More' })
    expect(menu.queryByRole('link', { name: 'Contact' })).not.toBeInTheDocument()
    await userEvent.click(more)
    await userEvent.click(menu.getByRole('link', { name: 'Contact' }))
    expect(screen.getByRole('heading', { name: 'Get in touch' })).toBeInTheDocument()
    for (const name of ['Join our Discord', 'Discord']) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', 'https://discord.gg/jHq5BhtyJA')
    }
    expect(more).toHaveAttribute('aria-expanded', 'false')
  })

  it('says when a page does not exist', () => {
    renderApp('/nothing')
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
  })
})

describe('event browser', () => {
  const events = [
    event(1, '2026-12-27T10:15:00Z'),
    event(2, '2026-12-27T10:30:00Z', station('BBB-R1')),
  ]
  const answers = {
    '/api/v1/events/': page(events),
    '/api/v1/multiStationEvent/': page([group('g', events)]),
    '/api/v1/snapshots/': [stationSnapshots(station('AAA-R1'), [snapshot(7, '2026-12-27T10:15:00Z')])],
  }
  const dot = (name: RegExp) => screen.findByRole('button', { name })

  it('opens an hour that ended two hours ago when the address has no window', async () => {
    const requests = mockApi(answers)
    const { address } = renderApp('/events')
    await screen.findByText('2 events from 2 stations')
    const params = new URL(requests.find((url) => url.startsWith('/api/v1/events/'))!, 'http://x').searchParams
    const [from, to] = ['from', 'to'].map((name) => Date.parse(params.get(name)!))
    expect(to - from).toBe(3_600_000)
    expect(Math.abs(Date.now() - 7_200_000 - to)).toBeLessThan(120_000)
    expect(address()).toMatch(/^\/events\?from=.+&to=.+/)
  })

  it('shows the detail of the event the visitor picks', async () => {
    mockApi(answers)
    const { address } = renderApp(EVENTS)
    await userEvent.click(await dot(/Station AAA-R1/))
    const detail = screen.getByRole('article')
    expect(within(detail).getByText('26543.2 Hz')).toBeInTheDocument()
    expect(within(detail).getByText('1_AAA-R1')).toBeInTheDocument()
    expect(await within(detail).findByAltText('Snapshot')).toHaveAttribute(
      'src',
      '/f.png?http://space.astro.cz/bolidozor/7_snap.fits',
    )
    expect(address()).toBe(`${EVENTS}&selected=1`)

    await userEvent.click(await dot(/Station BBB-R1/))
    expect(screen.getAllByRole('article')).toHaveLength(1)
    expect(await screen.findByText('No snapshot')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Close detail' }))
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(address()).toBe(EVENTS)
  })

  it('shows metadata only when the event has some', async () => {
    const [first, second] = events
    mockApi({ ...answers, '/api/v1/events/': page([{ ...first, metadata: { note: 'Bright', fit: { speed: 59.1 }, checked: true } }, { ...second, metadata: {} }]) })
    renderApp(`${EVENTS}&selected=1,2`)
    expect(await screen.findAllByText('Metadata')).toHaveLength(1)
    expect(screen.getByText('Bright')).toBeInTheDocument()
    expect(screen.getByText('{"speed":59.1}')).toBeInTheDocument()
    expect(screen.getByText('true')).toBeInTheDocument()
  })

  it('steps through events in the order of time', async () => {
    mockApi(answers)
    const { address } = renderApp(`${EVENTS}&selected=1`)
    await userEvent.click(await screen.findByRole('button', { name: 'Next event' }))
    expect(address()).toBe(`${EVENTS}&selected=2`)
    expect(screen.getByRole('button', { name: 'Next event' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Previous event' })).toBeEnabled()
  })

  it('opens the events named in the address and lets more be added', async () => {
    mockApi(answers)
    const { address } = renderApp(`${EVENTS}&selected=1,2`)
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2))
    expect(screen.getByRole('button', { name: 'Multi' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(await dot(/Station AAA-R1/))
    expect(address()).toBe(`${EVENTS}&selected=2`)
  })

  it('moves and resizes the window', async () => {
    mockApi(answers)
    const { address } = renderApp(EVENTS)
    await userEvent.click(await screen.findByRole('button', { name: 'Shift forward' }))
    expect(address()).toBe('/events?from=2026-12-27T10:30&to=2026-12-27T11:30')
    await userEvent.click(screen.getByRole('button', { name: '6 h' }))
    expect(address()).toBe('/events?from=2026-12-27T10:30&to=2026-12-27T16:30')
  })

  it('says when there are no events and when loading fails', async () => {
    mockApi({ ...answers, '/api/v1/events/': page([]) })
    renderApp(EVENTS)
    expect(await screen.findByText(/No events in this window/)).toBeInTheDocument()

    mockApi({ ...answers, '/api/v1/events/': new Error() })
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(await screen.findByText(/The server answered 500/)).toBeInTheDocument()
  })

  it('says when the window has more events than the server sends', async () => {
    mockApi({ ...answers, '/api/v1/events/': page(events, { count: 1500 }) })
    renderApp(EVENTS)
    expect(await screen.findByText('First 2 of 1500 events from 2 stations')).toBeInTheDocument()
  })
})

describe('multi-station events', () => {
  const groups = [group('abc', [event(1, '2026-12-27T10:15:00Z'), event(2, '2026-12-27T10:15:01Z', station('BBB-R1'))])]

  it('lists groups page by page', async () => {
    const requests = mockApi({ '/api/v1/multiStationEvent/': page(groups, { next: 'more' }) })
    const { address } = renderApp('/multibolid')
    expect(await screen.findByText('Doppler measured')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Newer' })[0]).toBeDisabled()
    await userEvent.click(screen.getAllByRole('button', { name: 'Older' })[0])
    expect(address()).toBe('/multibolid?page=2')
    expect(requests.at(-1)).toBe('/api/v1/multiStationEvent/?page=2&doppler=1')
  })

  it('shows the same events as a table and remembers it', async () => {
    const matched = { ...groups[0], gmn: [gmnMatch(groups[0].events)], doppler_stations: 1, rating: rating({ stars: 3.8 }) }
    const requests = mockApi({ '/api/v1/multiStationEvent/': page([matched, { ...groups[0], id: 'plain' }], { next: 'more' }) })
    const { address, unmount } = renderApp('/multibolid?page=7&gmn=1')
    await screen.findAllByRole('article')
    await userEvent.click(screen.getByRole('button', { name: 'Table' }))
    // The 61st event is on the second page of fifty
    expect(address()).toBe('/multibolid?page=2&gmn=1&view=table')
    expect(requests.at(-1)).toBe('/api/v1/multiStationEvent/?page=2&gmn=1&doppler=1&page_size=50&curves=0')
    const table = within(await screen.findByRole('table'))
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(document.querySelector('main img')).toBeNull()
    const [, first, second] = table.getAllByRole('row')
    expect(within(first).getByRole('link')).toHaveAttribute('href', '/multibolid/abc')
    const cells = (row: HTMLElement) => within(row).getAllByRole('cell').map((cell) => cell.textContent)
    expect(cells(first).slice(0, 3)).toEqual(['3.8', '2', '1'])
    expect(cells(first)[6]).toBe('5')
    expect(cells(second).slice(5, 11)).toEqual(['—', '—', '—', '—', '—', '—'])

    unmount()
    renderApp('/multibolid')
    expect(await screen.findByRole('table')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Pictures' }))
    expect(await screen.findAllByRole('article')).toHaveLength(2)
    localStorage.clear()
  })

  it('filters by stars and by stations with Doppler in both views', async () => {
    const requests = mockApi({ '/api/v1/multiStationEvent/': page(groups, { count: 1234 }) })
    const { address } = renderApp('/multibolid?page=3&gmn=1&view=table')
    await screen.findByText('1,234 events')
    await userEvent.selectOptions(screen.getByLabelText('Stars'), '3 or more')
    expect(address()).toBe('/multibolid?gmn=1&view=table&stars=3')
    await userEvent.selectOptions(screen.getByLabelText('Stations with Doppler'), '2 or more')
    expect(address()).toBe('/multibolid?gmn=1&view=table&stars=3&doppler=2')
    await waitFor(() =>
      expect(requests.at(-1)).toBe(
        '/api/v1/multiStationEvent/?page=1&gmn=1&doppler=1&min_stars=3&min_doppler=2&page_size=50&curves=0',
      ),
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Pictures' }))
    await waitFor(() =>
      expect(requests.at(-1)).toBe('/api/v1/multiStationEvent/?page=1&gmn=1&doppler=1&min_stars=3&min_doppler=2'),
    )
    await userEvent.selectOptions(screen.getByLabelText('Stars'), 'Any')
    expect(address()).not.toContain('stars')
    localStorage.clear()
  })

  it('ignores wrong filters in the address and says when nothing matches', async () => {
    const requests = mockApi({ '/api/v1/multiStationEvent/': page([]) })
    renderApp('/multibolid?stars=x&doppler=5')
    expect(await screen.findByText('No events match these filters.')).toBeInTheDocument()
    expect(requests.at(-1)).toBe('/api/v1/multiStationEvent/?page=1&doppler=1&min_doppler=5')
  })

  it('shows the picture of a recording on hover, or after a tap', async () => {
    mockApi({ '/api/v1/multiStationEvent/': page(groups) })
    renderApp('/multibolid?view=table')
    const button = await screen.findByRole('button', { name: /^BBB-R1/ })
    const picture = () => screen.queryByRole('img', { name: /^Detection by/ })
    await userEvent.hover(button)
    await waitFor(() => expect(picture()).toBeInTheDocument())
    await userEvent.unhover(button)
    expect(picture()).not.toBeInTheDocument()

    await userEvent.pointer({ keys: '[TouchA]', target: button })
    expect(picture()).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-expanded', 'true')
    await userEvent.keyboard('{Escape}')
    expect(picture()).not.toBeInTheDocument()
    await userEvent.click(button)
    expect(picture()).toBeInTheDocument()
    await userEvent.click(screen.getByRole('heading', { level: 1 }))
    expect(picture()).not.toBeInTheDocument()
  })

  it('counts stations, cameras and measured stations, and tells unknown from zero', async () => {
    const twice = group('more', [...groups[0].events, event(3, '2026-12-27T10:15:02Z')])
    mockApi({
      '/api/v1/multiStationEvent/': page([
        { ...groups[0], doppler_stations: null },
        { ...groups[0], id: 'none', doppler_stations: 0 },
        { ...twice, gmn: [gmnMatch(twice.events)], doppler_stations: 1 },
      ]),
    })
    renderApp('/multibolid')
    await screen.findAllByText('Doppler measured')
    expect(screen.getAllByRole('article').map((card) => card.querySelector('.group-counts')!.textContent)).toEqual([
      'Stations2GMN camerasno matchDoppler measurednot processed',
      'Stations2GMN camerasno matchDoppler measured0 of 2',
      'Stations2GMN cameras5Doppler measured1 of 2',
    ])
  })

  it('shows stars with votes and a link to vote, but not for cancelled events', async () => {
    const voted = { ...groups[0], rating: rating({ stars: 3.8, votes: 1, votes_average: 4.5 }) }
    mockApi({
      '/api/v1/multiStationEvent/': page([voted, { ...voted, id: 'x', rating: rating() }, { ...voted, id: 'y', status: 'cancelled' as const }]),
    })
    renderApp('/multibolid')
    expect(await screen.findByRole('img', { name: 'Rating 3.8 of 5 stars' })).toBeInTheDocument()
    expect(screen.getByText('1 vote')).toBeInTheDocument()
    expect(screen.getByText('automatic')).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Rate' }).map((link) => link.getAttribute('href'))).toEqual([
      '/portal/multibolid/abc/',
      '/portal/multibolid/x/',
    ])
  })

  it('explains the rating on the page of one event', async () => {
    mockApi({
      '/api/v1/multiStationEvent/': page([{ ...groups[0], rating: rating({ stars: 3.8, votes: 1, votes_average: 4.5 }) }]),
      '/api/v1/observatories/': [],
    })
    renderApp('/multibolid/abc')
    expect(await screen.findByText(/^Automatic rating 3.5: stations 1.5/)).toHaveTextContent('People gave 4.5 on average (1).')
  })

  it('opens the page of one event from the list', async () => {
    mockApi({ '/api/v1/multiStationEvent/': page(groups), '/api/v1/observatories/': [] })
    const { address } = renderApp('/multibolid')
    await userEvent.click(await screen.findByRole('link', { name: 'Details' }))
    expect(address()).toBe('/multibolid/abc')
    expect(await screen.findByRole('heading', { level: 1, name: '2026-12-27 10:15:00 UTC' })).toBeInTheDocument()
  })
})

describe('state of a multi-station event', () => {
  const calibrated = {
    ...event(1, '2026-12-27T10:15:09Z'),
    corrected_start_time: '2026-12-27T10:15:00.123456Z',
    time_source: 'gps' as const,
  }

  it('shows corrected times and marks preliminary groups', async () => {
    mockApi({ '/api/v1/multiStationEvent/': page([{ ...group('abc', [calibrated]), status: 'preliminary' }]) })
    renderApp('/multibolid')
    expect(await screen.findByText('preliminary')).toBeInTheDocument()
    expect(screen.getByRole('table', { hidden: true })).toHaveTextContent('10:15:00.123GPS')
  })

  it('says why a match with cameras is uncertain', async () => {
    const match = gmnMatch([calibrated, { ...event(2, '2026-12-27T10:15:09Z'), station: station('BBB-R1') }], { grade: 'candidate' })
    mockApi({ '/api/v1/multiStationEvent/': page([{ ...group('abc', [calibrated]), gmn: [match] }]) })
    renderApp('/multibolid')
    expect(await screen.findByText('uncertain')).toHaveAttribute('title', expect.stringContaining('Only two stations'))
  })

  it('shows the path seen by cameras and filters by it', async () => {
    const match = gmnMatch([calibrated, { ...event(2, '2026-12-27T10:15:09Z'), station: station('BBB-R1') }], { optical_lead: 0.12 })
    const requests = mockApi({ '/api/v1/multiStationEvent/': page([{ ...group('abc', [calibrated]), gmn: [match] }]) })
    renderApp('/multibolid')
    const path = await screen.findByRole('region', { name: 'Path seen by cameras' })
    expect(path).toHaveTextContent('speed confirmed')
    expect(path).toHaveTextContent('PER')
    expect(path).toHaveTextContent('0.12 s before the part')
    expect(path).toHaveTextContent('CC BY 4.0')
    expect(path).toHaveTextContent('101 %')
    expect(path).toHaveTextContent('not measurable')
    await userEvent.click(screen.getByRole('button', { name: 'Seen by cameras' }))
    await waitFor(() => expect(requests.at(-1)).toBe('/api/v1/multiStationEvent/?page=1&gmn=1&doppler=1'))
    expect(screen.getByRole('link', { name: 'Download CSV' })).toHaveAttribute('href', '/api/v1/gmnMatch.csv')
  })
})

describe('page of a multi-station event', () => {
  const a = {
    ...event(1, '2026-12-27T10:15:09Z'),
    corrected_start_time: '2026-12-27T10:15:00.123456Z',
    time_source: 'gps' as const,
    time_error: 0.000003,
  }
  const b = { ...event(2, '2026-12-27T10:15:09Z', station('BBB-R1')), corrected_start_time: '2026-12-27T10:15:00.623456Z' }
  const observatories = [observatory('AAA', [a.station]), observatory('BBB', [b.station])]
  const answer = (more: Partial<MultiStationEvent>, id = 'abc') => ({
    '/api/v1/multiStationEvent/': page([{ ...group(id, [a, b]), ...more }]),
    '/api/v1/observatories/': observatories,
  })

  it('shows every recording with its times and files', async () => {
    const requests = mockApi(answer({ metadata: { reviewed: true } }))
    renderApp('/multibolid/abc')
    const first = (await screen.findByRole('heading', { level: 3, name: 'Station AAA-R1' })).closest('li')!
    expect(first).toHaveTextContent('10:15:00.123')
    expect(first).toHaveTextContent('GPS ± 3 µs')
    expect(first).toHaveTextContent('26543.2 Hz')
    expect(within(first).getByRole('link', { name: 'Open in events' }).getAttribute('href')).toContain('selected=1')
    expect(within(first).getByRole('link', { name: 'RAW file' })).toHaveAttribute('href', a.raw_file!.link)
    expect(screen.getByText('+0.500 s')).toBeInTheDocument()
    expect(screen.getByText('reviewed')).toBeInTheDocument()
    expect(screen.getByText(/No camera path belongs to this event/)).toBeInTheDocument()
    expect(requests).toContain('/api/v1/multiStationEvent/?id=abc')
    expect(document.title).toContain('2026-12-27 10:15:09 UTC')
  })

  it('shows the path, the side view and what each station measured', async () => {
    mockApi(answer({ gmn: [gmnMatch([a, b])], doppler_stations: 2 }))
    renderApp('/multibolid/abc')
    expect((await screen.findByText('Doppler measured')).parentElement).toHaveTextContent('2 of 2')
    expect(screen.getByText('GMN cameras').parentElement).toHaveTextContent('5')
    expect(await screen.findByRole('region', { name: 'Map of the meteor and the stations' })).toHaveTextContent('GRAVES')
    expect(await screen.findByRole('region', { name: 'Side view' })).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: 'Path seen by cameras' })).toHaveTextContent('PER')
    const first = screen.getByRole('heading', { level: 3, name: 'Station AAA-R1' }).closest('li')!
    expect(first).toHaveTextContent('Reflection height100.5 km')
    expect(first).toHaveTextContent('Speed from the echo61.1 km/s')
  })

  it('has a globe only with a camera path or measured distances', async () => {
    const heard = [a, b]
    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: meteorReport(heard) })
    const { unmount } = renderApp('/multibolid/abc')
    await screen.findByRole('region', { name: 'Report' })
    expect(screen.queryByRole('region', { name: 'Globe' })).not.toBeInTheDocument()
    unmount()

    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: meteorReport(heard), [MARKS_URL]: reportMarks(heard) })
    renderApp('/multibolid/abc')
    const globe = within(await screen.findByRole('region', { name: 'Globe' }))
    expect(globe.getByText(/No camera path belongs/)).toBeInTheDocument()
    expect(globe.getByText('Without a measured distance: Station BBB-R1.')).toBeInTheDocument()
    const buttons = within(globe.getByRole('group', { name: 'Ellipsoids of Station AAA-R1' })).getAllByRole('button')
    const pressed = () => buttons.map((button) => button.getAttribute('aria-pressed'))
    expect(buttons[0]).toHaveTextContent('857 ± 4 km')
    expect(pressed()).toEqual(['true', 'false'])
    await userEvent.click(buttons[1])
    await userEvent.click(buttons[0])
    expect(pressed()).toEqual(['false', 'true'])
  })

  it('draws the report, with speeds only when cameras saw the meteor', async () => {
    const heard = [a, b, event(3, '2026-12-27T10:15:09Z', station('CCC-R1'))]
    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: meteorReport(heard) })
    const { unmount } = renderApp('/multibolid/abc')
    const report = within(await screen.findByRole('region', { name: 'Report' }))
    expect(report.getByRole('row', { name: /AAA-R1/ })).toHaveTextContent('+0.0 ms8.76 ± 0.03—8.80 ± 0.03')
    expect(report.getByRole('row', { name: /BBB-R1/ })).toHaveTextContent('0.62 s, not GPS')
    expect(report.getByText(/possibly shifted: Station BBB-R1/)).toBeInTheDocument()
    expect(report.getByText(/No echo of the head was found/)).toBeInTheDocument()
    expect(report.queryByRole('columnheader', { name: 'Speed' })).not.toBeInTheDocument()
    const picture = report.getByRole('img', { name: 'Wavelet, Station AAA-R1' })
    expect(picture.querySelector('image')).toHaveAttribute('href', '/storage/multibolids/2026/12/abc/AAA-R1_w.webp?v=1')
    const all = () => report.getByRole('img', { name: 'All methods, Station AAA-R1' }).querySelectorAll('path')
    expect(all()).toHaveLength(2)
    await userEvent.click(report.getByRole('button', { name: 'I/Q' }))
    expect(all()).toHaveLength(1)
    unmount()

    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: meteorReport(heard, true) })
    renderApp('/multibolid/abc')
    expect(await screen.findByRole('row', { name: /AAA-R1.*61.9 km\/s/ })).toBeInTheDocument()
    const chart = screen.getByRole('img', { name: 'Doppler shift at all stations' })
    const lines = () => ['.measured', '.expected'].map((kind) => chart.querySelectorAll(kind).length)
    // Two of three stations measured; every expected curve has a dotted and a dashed piece
    expect(lines()).toEqual([2, 6])
    const buttons = within(screen.getByRole('group', { name: 'Lines in the chart' }))
    await userEvent.click(buttons.getByRole('button', { name: 'Station AAA-R1' }))
    expect(lines()).toEqual([1, 4])
    await userEvent.click(buttons.getByRole('button', { name: 'Expected' }))
    expect(lines()).toEqual([1, 0])
  })

  describe('processing again', () => {
    const PORTAL = '/portal/multibolid/abc/report/'
    const allowed = { allowed: true, possible: true, token: 't', state: null }
    const button = { name: 'Process again' }

    it('is only for staff', async () => {
      for (const portal of [{ allowed: false }, new Error('gone')]) {
        const requests = mockApi({ ...answer({}), [PORTAL]: portal })
        const { unmount } = renderApp('/multibolid/abc')
        await screen.findByRole('heading', { level: 3, name: 'Station AAA-R1' })
        await waitFor(() => expect(requests).toContain(PORTAL))
        await act(async () => {})
        expect(screen.queryByRole('button', button)).not.toBeInTheDocument()
        unmount()
      }
    })

    it('follows the task and shows the new report', async () => {
      const answers: Record<string, unknown> = { ...answer({ doppler_stations: 0 }), [PORTAL]: allowed }
      const requests = mockApi(answers)
      renderApp('/multibolid/abc')
      const start = await screen.findByRole('button', button)
      vi.useFakeTimers({ shouldAdvanceTime: true })
      try {
        answers[PORTAL] = { ...allowed, state: 'waiting', log: '/portal/tasks/detail/1/' }
        fireEvent.click(start)
        expect(await screen.findByText(/Waiting for a free worker/)).toBeInTheDocument()
        expect(start).toBeDisabled()
        answers[PORTAL] = { ...allowed, state: 'running', log: '/portal/tasks/detail/1/' }
        await act(() => vi.advanceTimersByTimeAsync(2000))
        expect(await screen.findByText(/Processing…/)).toBeInTheDocument()
        expect(screen.getByRole('link', { name: 'Log' })).toHaveAttribute('href', '/portal/tasks/detail/1/')
        Object.assign(answers, answer({ doppler_stations: 2 }), { [PORTAL]: { ...allowed, state: 'done', ended: '2026-12-29T12:00:00Z' } })
        await act(() => vi.advanceTimersByTimeAsync(2000))
        expect(await screen.findByText(/Processed again 2026-12-29 12:00:00 UTC/)).toBeInTheDocument()
        await waitFor(() => expect(screen.getByText('Doppler measured').parentElement).toHaveTextContent('2 of 2'))
        expect(start).toBeEnabled()
        const asked = requests.length
        await act(() => vi.advanceTimersByTimeAsync(10_000))
        expect(requests).toHaveLength(asked)
      } finally {
        vi.useRealTimers()
      }
    })

    it('says why it failed and when it is not possible', async () => {
      mockApi({ ...answer({}), [PORTAL]: { ...allowed, state: 'failed', ended: '2026-12-29T12:00:00Z', message: 'The storage is not mounted' } })
      const { unmount } = renderApp('/multibolid/abc')
      expect(await screen.findByText(/Processing failed .*: The storage is not mounted/)).toBeInTheDocument()
      unmount()
      mockApi({ ...answer({ status: 'preliminary' }), [PORTAL]: { ...allowed, possible: false } })
      renderApp('/multibolid/abc')
      expect(await screen.findByRole('button', button)).toBeDisabled()
      expect(screen.getByText(/Only events with verified times/)).toBeInTheDocument()
    })
  })

  it('compares when the switches of GRAVES came to the stations', async () => {
    const heard = [a, b, event(3, '2026-12-27T10:15:09Z', station('CCC-R1'))]
    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: meteorReport(heard), [MARKS_URL]: reportMarks(heard) })
    renderApp('/multibolid/abc')
    const section = within(await screen.findByRole('region', { name: 'Switches of the GRAVES beam' }))
    expect(section.getByText('compared with this one').closest('li')).toHaveTextContent('Station AAA-R1')
    expect(section.getByText('+0.200 ± 0.017 ms, path +60 km').closest('li')).toHaveTextContent('Station CCC-R1')
    expect(section.getByText(/not comparable here: Station BBB-R1/)).toBeInTheDocument()
    expect(section.getByRole('columnheader', { name: '00:54:41.6' })).toBeInTheDocument()
    expect(section.getByRole('row', { name: /CCC-R1/ })).toHaveTextContent('+3.106 ms917 ± 4 km+3.122 ms922 ± 4 km')

    expect(section.queryByRole('columnheader', { name: 'Path by GMN' })).not.toBeInTheDocument()

    const picture = section.getByRole('img', { name: 'Whole recording, Station AAA-R1' })
    expect(picture.querySelector('image')).toHaveAttribute('href', '/storage/multibolids/2026/12/abc/AAA-R1_whole.webp?v=1')
    const count = (kind: string) => picture.querySelectorAll(kind).length
    expect(['.switch', '.grid', 'path.lost', 'path.pulse'].map(count)).toEqual([2, 1, 2, 3])
    await userEvent.click(section.getByRole('button', { name: 'Marks of the receivers' }))
    expect(['.switch', 'path.lost', 'path.pulse'].map(count)).toEqual([2, 0, 0])

    const head = screen.getByRole('img', { name: 'All methods, Station AAA-R1' })
    expect(head.querySelectorAll('.switch')).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'GRAVES switches' }))
    expect(head.querySelectorAll('.switch')).toHaveLength(0)
  })

  it('compares the length of the signal path with the cameras', async () => {
    const heard = [a, b, event(3, '2026-12-27T10:15:09Z', station('CCC-R1'))]
    mockApi({
      ...answer({ report: REPORT_URL, gmn: [gmnMatch(heard)] }), [REPORT_URL]: meteorReport(heard, true), [MARKS_URL]: reportMarks(heard),
    })
    renderApp('/multibolid/abc')
    const section = within(await screen.findByRole('region', { name: 'Switches of the GRAVES beam' }))
    expect(section.getByRole('columnheader', { name: 'Path by GMN' })).toBeInTheDocument()
    expect(section.getByRole('row', { name: /CCC-R1/ })).toHaveTextContent(
      '960 km+3.106 ms917 ± 4 km−43 km from GMN+3.122 ms922 ± 4 km−38 km from GMN',
    )
    expect(section.getByRole('row', { name: /BBB-R1/ })).toHaveTextContent('930 km——')
  })

  it('draws only the expected shift until the report is made or when it cannot be loaded', async () => {
    const chart = { name: 'Doppler shift at all stations' }
    mockApi(answer({ gmn: [gmnMatch([a, b])], report: null }))
    const { unmount } = renderApp('/multibolid/abc')
    expect((await screen.findByRole('img', chart)).querySelectorAll('.expected').length).toBeGreaterThan(1)
    expect(screen.getByText(/no measurements to show/)).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Expected Doppler shift of the head' })).not.toBeInTheDocument()
    unmount()

    mockApi({ ...answer({ gmn: [gmnMatch([a, b])], report: REPORT_URL }), [REPORT_URL]: new Error('gone') })
    renderApp('/multibolid/abc')
    expect(await screen.findByRole('img', chart)).toBeInTheDocument()
  })

  it('marks the measured zero crossing beside the one expected from the cameras', async () => {
    const report = { ...meteorReport([a, b], true), zero: '2026-12-27T10:15:09+00:00' }
    mockApi({
      ...answer({ gmn: [gmnMatch([a, b])], report: REPORT_URL, recording_lengths: { 1: 11.5 } }),
      [REPORT_URL]: report,
    })
    renderApp('/multibolid/abc')
    const timing = (await screen.findByRole('heading', { name: 'Recording times' })).closest('section')!
    expect(timing).toHaveTextContent('Zero crossing 10:15:09.600, +0.200 s from the cameras')
    expect(timing.querySelectorAll('.track .passed')).toHaveLength(1)
    expect(timing.querySelectorAll('.track .echo')).toHaveLength(1)
    expect(timing.querySelectorAll('.track .reflection')).toHaveLength(2)
    expect(timing).toHaveTextContent('the length is not known')
    expect(timing.closest('.beside')).toContainElement(screen.getByRole('img', { name: 'Doppler shift at all stations' }))
    expect(screen.getAllByText('Length of the recording')[0].parentElement).toHaveTextContent('11.5 s')
  })

  it('keeps the page when the report cannot be loaded', async () => {
    mockApi({ ...answer({ report: REPORT_URL }), [REPORT_URL]: new Error('gone') })
    renderApp('/multibolid/abc')
    expect(await screen.findByText(/The report could not be loaded/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Recordings' })).toBeInTheDocument()
  })

  it('follows old addresses and merged events', async () => {
    mockApi(answer({}, 'new'))
    const { address } = renderApp('/multibolid?id=old')
    expect(await screen.findByRole('heading', { level: 2, name: 'Recordings' })).toBeInTheDocument()
    expect(address()).toBe('/multibolid/new')
  })

  it('explains a cancelled event and an unknown address', async () => {
    mockApi(answer({ status: 'cancelled' }))
    const { unmount } = renderApp('/multibolid/abc')
    expect(await screen.findByText(/no longer belong together/)).toBeInTheDocument()
    unmount()
    mockApi({ '/api/v1/multiStationEvent/': page([]) })
    renderApp('/multibolid/nothing')
    expect(await screen.findByText('This event was not found.')).toBeInTheDocument()
  })
})

describe('snapshot viewer', () => {
  it('moves by a minute and keeps the time in the address', async () => {
    const requests = mockApi({
      '/api/v1/snapshots/': [stationSnapshots(station('AAA-R1'), [snapshot(7, '2026-12-27T10:15:00Z')])],
    })
    const { address } = renderApp('/snapView?time=2026-12-27T10:15:30')
    expect(await screen.findByRole('heading', { name: 'Station AAA-R1' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'One minute earlier' }))
    expect(address()).toBe('/snapView?time=2026-12-27T10:14:30')
    await waitFor(() => expect(requests.at(-1)).toBe('/api/v1/snapshots/20261227T101430/'))
  })

  it('says when there is no data', async () => {
    mockApi({ '/api/v1/snapshots/': [] })
    renderApp('/SnapView?time=2026-12-27T10:15:30')
    expect(await screen.findByText(/No data for 2026-12-27 10:15:30 UTC/)).toBeInTheDocument()
  })
})

describe('stations', () => {
  it('lists observatories with charts of active stations only', async () => {
    mockApi({
      '/api/v1/observatories/': [
        observatory('AAA', [station('AAA-R1', 'retired')]),
        observatory('BBB', [station('BBB-R1')]),
      ],
    })
    renderApp('/stations')
    const headings = await screen.findAllByRole('heading', { level: 3 })
    expect(headings.map((h) => h.textContent)).toEqual([
      expect.stringContaining('BBB'),
      expect.stringContaining('AAA'),
    ])
    expect(screen.getAllByAltText(/RMOB/)).toHaveLength(1)
  })
})

describe('statistics', () => {
  it('shows the summary for the chosen period and station', async () => {
    mockApi({ '/api/v1/stats/': stats })
    renderApp('/stats')
    expect(await screen.findByText('Detections per day, last 365 days')).toBeInTheDocument()
    expect(screen.getByText('1.23 s')).toBeInTheDocument()
    expect(screen.getByText('20')).toBeInTheDocument()
    expect(screen.getByText(/compared with its own usual level/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Month' }))
    expect(screen.getByText('10')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Station'), 'AAA-R1')
    expect(screen.getAllByTestId('chart')[0]).toHaveTextContent('AAA-R1')
  })

  it('switches the first chart to multi-station events', async () => {
    mockApi({ '/api/v1/stats/': stats })
    renderApp('/stats')
    await userEvent.click(await screen.findByRole('button', { name: 'Multi-station' }))
    expect(screen.getByText('Multi-station events per day, last 365 days')).toBeInTheDocument()
    expect(screen.getAllByTestId('chart')[0]).toHaveTextContent('Multi-station events')
    expect(screen.getByText('Working stations per day, last 365 days')).toBeInTheDocument()
  })

  it('works without the counts of days', async () => {
    mockApi({ '/api/v1/stats/': { ...stats, day_counts: undefined } })
    renderApp('/stats')
    expect(await screen.findByText('Detections per day, last 365 days')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Multi-station' })).not.toBeInTheDocument()
  })
})

describe('station clocks', () => {
  it('shows the offsets of the station the visitor picks', async () => {
    const hour = '2026-12-27T10:00:00Z'
    const requests = mockApi({
      '/api/v1/timeStatistics/': [
        timeStatistics(hour),
        timeStatistics(hour, { station: 'BBB-R1', sample_offset: null, marks_rejected: 2 }),
      ],
      '/api/v1/timeStatistics/?station=AAA-R1': [timeStatistics(hour)],
      '/api/v1/timeStatistics/?station=BBB-R1': [
        timeStatistics(hour, { station: 'BBB-R1', sample_offset: null, marks_on_utc: false }),
      ],
    })
    const { address } = renderApp('/clocks')
    expect(await screen.findByRole('row', { name: /AAA-R1 \+3\.922 s 1\.10 ppm −12 ms 40 55 of 55/ })).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /BBB-R1 —.*2 rejected/ })).toBeInTheDocument()
    expect(await screen.findAllByTestId('chart')).toHaveLength(2)

    await userEvent.click(screen.getByRole('link', { name: 'BBB-R1' }))
    expect(address()).toBe('/clocks?station=BBB-R1')
    expect(await screen.findByText('No GPS marks in this period.')).toBeInTheDocument()
    expect(screen.getByText(/not on whole ten seconds UTC/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Day' }))
    const params = new URL(requests.at(-1)!, 'http://x').searchParams
    expect(Date.parse(params.get('to')!) - Date.parse(params.get('from')!)).toBe(24 * 3_600_000)
  })
})

describe('map', () => {
  it('highlights an observatory when it detects a meteor', async () => {
    let socket: { onmessage?: (event: { data: string }) => void } = {}
    vi.stubGlobal(
      'WebSocket',
      class {
        onmessage?: (event: { data: string }) => void
        constructor() {
          // eslint-disable-next-line @typescript-eslint/no-this-alias
          socket = this
        }
        close() {}
      },
    )
    mockApi({
      '/api/v1/observatories/': [
        observatory('AAA', [station('AAA-R1')]),
        observatory('BBB', [station('BBB-R1')]),
      ],
      '/api/v1/gmnMatch/': page([]),
    })
    const { container } = renderApp('/map')
    await waitFor(() => expect(container.querySelectorAll('.marker.inactive')).toHaveLength(2))
    act(() => socket.onmessage!({ data: '{"message":{"observatory":"BBB"}}' }))
    expect(container.querySelectorAll('.marker.event')).toHaveLength(1)
    expect(container.querySelectorAll('.marker.inactive')).toHaveLength(1)
    expect(within(screen.getByLabelText('Live detections')).getByRole('listitem')).toHaveTextContent('BBB')
  })

  it('shows meteors seen by cameras in the chosen days, and says where the paths come from', async () => {
    vi.stubGlobal('WebSocket', class { close() {} })
    const heard = [event(1, '2026-08-12T21:22:41Z'), event(2, '2026-08-12T21:22:41Z', station('BBB-R1'))]
    const path = '/api/v1/gmnMatch/?from=2026-08-01T00%3A00%3A00Z&to=2026-08-31T23%3A59%3A59.999Z&curves=0&page_size=100'
    const second = gmnMatch(heard, { grade: 'candidate' })
    second.trajectory.identifier = 'second'
    const requests = mockApi({
      '/api/v1/observatories/': [observatory('AAA', [station('AAA-R1')])],
      '/api/v1/gmnMatch/': { ...page([]), matched_since: '2026-05-20' },
      [path]: page([gmnMatch(heard)], { count: 2, next: 'more' }),
      [`${path}&page=2`]: page([second], { count: 2 }),
    })
    const { container, address } = renderApp('/map?from=2026-08-01&to=2026-12-01')
    const panel = within(await screen.findByRole('region', { name: 'Meteors seen by cameras' }))
    expect(await panel.findByRole('link', { name: '2 meteors' })).toHaveAttribute('href', '/multibolid?gmn=1')
    expect(panel.getByRole('link', { name: 'Global Meteor Network' })).toBeInTheDocument()
    expect(panel.getByRole('link', { name: 'CC BY 4.0' })).toBeInTheDocument()
    await waitFor(() => expect(container.querySelectorAll('.track-target')).toHaveLength(2))
    fireEvent.change(panel.getByLabelText('To'), { target: { value: '0002-01-20' } })
    expect(address()).toBe('/map?from=2026-08-01&to=2026-12-01')
    fireEvent.change(panel.getByLabelText('To'), { target: { value: '2026-01-31' } })
    expect(address()).toBe('/map?from=2026-01-31&to=2026-01-31')
    expect(await panel.findByText(/before 2026-05-20 have not been matched yet/)).toBeInTheDocument()
    expect(requests.at(-1)).toContain('from=2026-01-31')
  })

  it('shows recordings and the rating of the selected meteor, also when the pictures are missing', async () => {
    vi.stubGlobal('WebSocket', class { close() {} })
    const heard = [event(1, '2026-12-20T21:22:41Z'), { ...event(2, '2026-12-20T21:22:41Z', station('BBB-R1')), met_file: null }]
    const match = gmnMatch(heard, { multibolid: 'abc' })
    const answers = { '/api/v1/observatories/': [], '/api/v1/gmnMatch/': page([match]) }
    const address = `/map?meteor=${match.trajectory.identifier}`
    mockApi({ ...answers, '/api/v1/multiStationEvent/?id=abc': page([{ ...group('abc', heard), rating: rating() }]) })
    const { unmount } = renderApp(address)
    const panel = within(await screen.findByRole('region', { name: 'Selected meteor' }))
    expect(await panel.findByRole('img', { name: 'Rating 3.5 of 5 stars' })).toBeInTheDocument()
    expect(panel.getByRole('img', { name: 'Detection by AAA-R1' })).toBeInTheDocument()
    expect(panel.getByText('No picture')).toBeInTheDocument()
    unmount()

    mockApi({ ...answers, '/api/v1/multiStationEvent/': new Error() })
    renderApp(address)
    expect(await screen.findByText('The pictures could not be loaded.')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Heard by' })).toHaveTextContent('BBB-R1')
  })
})
