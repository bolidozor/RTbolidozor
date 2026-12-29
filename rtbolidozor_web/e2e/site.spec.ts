import AxeBuilder from '@axe-core/playwright'
import { expect, test, type WebSocketRoute } from '@playwright/test'
import { mockBackend } from './mock'

const WINDOW = 'from=2026-12-14T01:00&to=2026-12-14T02:00'
const PAGES: [path: string, ready: string][] = [
  ['/', 'text=Latest meteors heard'],
  ['/map', '.marker'],
  [`/events?${WINDOW}&selected=1`, 'img[alt="Snapshot"]'],
  ['/multibolid', 'article .recording'],
  ['/multibolid?view=table', '.event-table td'],
  ['/multibolid/11111111-1111-4111-8111-111111111111', '.meteor-map .leaflet-interactive'],
  ['/snapView?time=2026-12-14T01:30:00', '.frame img'],
  ['/stations', '.receivers'],
  ['/stats', '.apexcharts-series'],
  ['/clocks', '.apexcharts-series'],
  ['/about', '.prose'],
  ['/contact', '.prose'],
]

let sockets: WebSocketRoute[]
let crashes: string[]

test.beforeEach(async ({ page }) => {
  sockets = []
  crashes = []
  page.on('pageerror', (error) => crashes.push(error.message))
  await mockBackend(page)
  await page.routeWebSocket('**/ws/', (socket) => void sockets.push(socket))
})

test.afterEach(() => expect(crashes).toEqual([]))

for (const [path, ready] of PAGES) {
  test(`${path} fits the screen, is accessible and has no errors`, async ({ page }) => {
    const errors: string[] = []
    page.on('console', (message) => message.type() === 'error' && errors.push(message.text()))

    await page.goto(path)
    await expect(page.locator(ready).first()).toBeAttached()
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)

    const overflow = await page.evaluate(() => {
      const { scrollWidth, clientWidth } = document.documentElement
      return Math.max(scrollWidth, document.body.scrollWidth) - clientWidth
    })
    expect(overflow).toBeLessThanOrEqual(0)

    // The insides of the map and of the charts belong to their libraries.
    const { violations } = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa'])
      .exclude('.leaflet-container')
      .exclude('.apexcharts-canvas')
      .analyze()
    expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(', ')}`)).toEqual([])
    expect(errors).toEqual([])

    if (process.env.SCREENSHOTS) {
      const name = path.replace('?view=', '-').replace(/\?.*/, '').slice(1).replace('/', '-') || 'home'
      await page.waitForTimeout(400)
      await page.screenshot({ path: `${process.env.SCREENSHOTS}/${name}-${test.info().project.name}.png`, fullPage: path !== '/map' })
    }
  })
}

test('every page is reachable from the menu', async ({ page, isMobile }) => {
  await page.goto('/')
  const small = page.viewportSize()!.width < 1000
  const menu = page.getByRole('navigation', { name: small ? 'Mobile' : 'Main' })
  const open = async (name: string) => {
    const link = menu.getByRole('link', { name, exact: true })
    if (small && !(await link.isVisible())) await menu.getByRole('button', { name: 'More' }).click()
    await (isMobile ? link.tap() : link.click())
  }
  await open('Events')
  await expect(page.getByRole('heading', { level: 1, name: 'Event browser' })).toBeVisible()
  await open('Stations')
  await expect(page.getByRole('heading', { level: 1, name: 'Stations' })).toBeVisible()
  await open('Map')
  await expect(page.locator('.leaflet-container')).toBeVisible()
})

test('the labels of the timeline stay inside its card', async ({ page }) => {
  await page.goto(`/events?${WINDOW}`)
  const card = (await page.locator('.timeline').boundingBox())!
  for (const label of await page.locator('.axis > span').all()) {
    const box = (await label.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(card.x)
    expect(box.x + box.width).toBeLessThanOrEqual(card.x + card.width)
  }
})

test('a recording in the table opens its picture inside the window', async ({ page, hasTouch }) => {
  await page.goto('/multibolid?view=table')
  await expect(page.locator('.event-table img, .picture-popup')).toHaveCount(0)
  const button = page.locator('.recorded button').first()
  await button.scrollIntoViewIfNeeded()
  if (hasTouch) await button.tap()
  else await button.hover()
  const popup = page.locator('.picture-popup')
  await expect(popup.getByRole('img')).toBeVisible()
  const box = (await popup.boundingBox())!
  const size = page.viewportSize()!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.y).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(size.width)
  expect(box.y + box.height).toBeLessThanOrEqual(size.height)
  if (process.env.SCREENSHOTS) await page.screenshot({ path: `${process.env.SCREENSHOTS}/popup-${test.info().project.name}.png` })
})

test('the globe loads only when it is on the screen and turns', async ({ page }) => {
  const loaded: string[] = []
  page.on('request', (request) => request.url().includes('/assets/Globe-') && request.url().endsWith('.js') && loaded.push(request.url()))
  await page.goto('/multibolid/11111111-1111-4111-8111-111111111111')
  await expect(page.getByRole('region', { name: 'Report' })).toBeAttached()
  const globe = page.getByRole('region', { name: 'Globe' })
  await expect(globe).toBeAttached()
  expect(loaded).toEqual([])

  await globe.scrollIntoViewIfNeeded()
  const view = globe.getByRole('group', { name: 'Globe with the meteor and the stations' })
  await expect(view.locator('canvas')).toBeVisible()
  expect(loaded).toHaveLength(1)
  const label = view.getByText('GRAVES')
  await expect(label).toBeVisible()
  const look = async (act: () => Promise<void>) => {
    const before = await label.boundingBox()
    await act()
    await expect.poll(() => label.boundingBox()).not.toEqual(before)
  }
  await look(() => view.press('ArrowRight'))
  await look(() => globe.getByRole('button', { name: 'Meteor' }).click())
  await look(() => globe.getByRole('button', { name: 'Closer' }).click())
  await look(() => globe.getByRole('button', { name: 'Overview' }).click())
  await globe.getByRole('button', { name: /^9\d\d ± / }).first().click()
  const { violations } = await new AxeBuilder({ page }).include('.globe').withTags(['wcag2a', 'wcag2aa']).analyze()
  expect(violations.map((v) => v.id)).toEqual([])
  // The wheel over the globe scrolls the page
  if (!test.info().project.use.hasTouch) {
    await view.hover()
    const top = await page.evaluate(() => scrollY)
    await page.mouse.wheel(0, 200)
    await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(top)
  }
})

test('dragging in a picture of the report zooms all of them', async ({ page }) => {
  await page.goto('/multibolid/11111111-1111-4111-8111-111111111111')
  const picture = page.getByRole('img', { name: /^All methods/ }).first()
  await picture.scrollIntoViewIfNeeded()
  const width = () => picture.locator('image').evaluate((image) => Number(image.getAttribute('width')))
  const before = await width()
  const box = (await picture.boundingBox())!
  await page.mouse.move(box.x + box.width * 0.4, box.y + 80)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.7, box.y + 80)
  await page.mouse.up()
  expect(await width()).toBeGreaterThan(before * 2)
  await page.getByRole('button', { name: 'Show all' }).click()
  expect(await width()).toBeCloseTo(before)
})

test('a detection lights up on the map', async ({ page }) => {
  await page.goto('/map')
  await expect(page.getByText('Live', { exact: true })).toBeVisible()
  await expect(page.locator('.marker.inactive')).toHaveCount(6)
  sockets.at(-1)!.send(JSON.stringify({ message: { type: 'event', station: 'SVAKOV-R12', observatory: 'SVAKOV' } }))
  await expect(page.locator('.marker.event')).toHaveCount(1)
  await expect(page.getByLabel('Live detections')).toContainText('SVAKOV-R12')
  await expect(page.locator('.marker.active')).toHaveCount(1)
})

test('a meteor seen by cameras shows how the stations heard it', async ({ page, hasTouch }) => {
  await page.goto('/map')
  await expect(page.locator('.track-target')).toHaveCount(24)
  const lines = page.locator('.leaflet-overlay-pane path')
  const before = await lines.count()
  // The middle of the first path; its own box also covers places next to it
  const findMiddle = () =>
    page.locator('.track-target').first().evaluate((path: SVGPathElement) => {
      const { x, y } = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(path.getScreenCTM()!)
      return { x, y }
    })
  let middle = await findMiddle()
  if (hasTouch) await page.touchscreen.tap(middle.x, middle.y)
  else {
    await page.mouse.move(middle.x, middle.y)
    // Five ways of the signal, the extension and the path itself
    await expect(lines).toHaveCount(before + 7)
    await page.mouse.move(5, 300)
    await expect(lines).toHaveCount(before)
    await page.mouse.click(middle.x, middle.y)
  }
  const meteor = page.getByRole('region', { name: 'Selected meteor' })
  await expect(meteor.getByRole('list', { name: 'Heard by' }).getByRole('listitem')).toHaveCount(5)
  await expect(lines).toHaveCount(before + 7)
  await page.waitForTimeout(600)
  // A phone moves the lines above the panel
  middle = await findMiddle()
  if (hasTouch) expect(middle.y).toBeLessThan((await page.locator('.seen').boundingBox())!.y)
  if (process.env.SCREENSHOTS) await page.screenshot({ path: `${process.env.SCREENSHOTS}/path-${test.info().project.name}.png` })
  await meteor.getByRole('button', { name: 'Close' }).click()
  await expect(meteor).toHaveCount(0)
  if (hasTouch) await page.touchscreen.tap(middle.x, middle.y)
  else await page.mouse.click(middle.x, middle.y)
  await expect(meteor.getByRole('img', { name: /^Rating 4.3/ })).toBeVisible()
  await expect(meteor.getByRole('img', { name: /^Detection by/ })).toHaveCount(5)
  const picture = meteor.getByRole('button', { name: /^Detection by/ }).first()
  const { width } = (await picture.boundingBox())!
  await picture.click()
  expect((await picture.boundingBox())!.width).toBeGreaterThan(width * 2)
  if (process.env.SCREENSHOTS) await page.screenshot({ path: `${process.env.SCREENSHOTS}/large-${test.info().project.name}.png` })
  await meteor.getByRole('link', { name: 'Details' }).click()
  await expect(page).toHaveURL(/\/multibolid\/11111111/)
  await page.goBack()
  await expect(meteor).toBeVisible()
})

test('picks an event in the timeline, steps to the next one and survives a reload', async ({ page }) => {
  await page.goto(`/events?${WINDOW}`)
  await page.locator('.dot').nth(5).click()
  const detail = page.getByRole('article')
  await expect(detail).toHaveCount(1)
  const first = page.url()
  await detail.getByRole('button', { name: /^(Next|Previous) event$/ }).and(page.locator(':enabled')).first().click()
  expect(page.url()).not.toBe(first)
  await expect(detail).toHaveCount(1)
  await page.reload()
  await expect(detail).toHaveCount(1)
})

test('opens recordings in JS9 and closes them with the detail', async ({ page }) => {
  // The real JS9 comes with the image, see check-image.sh. This one only takes notes.
  await page.route('**/js9/**', (route) =>
    route.fulfill({
      contentType: route.request().url().endsWith('.css') ? 'text/css' : 'text/javascript',
      body: route.request().url().endsWith('js9.min.js')
        ? `window.calls = [];
           const note = (name) => (...args) => { window.calls.push(name); args[1]?.onload?.() };
           window.JS9 = { AddDivs: note('AddDivs'), Load: note('Load'), SetColormap: note('SetColormap'), CloseImage: note('CloseImage') };
           setTimeout(() => { window.JS9.readied = true }, 300)`
        : '',
    }),
  )
  const calls = () => page.evaluate(() => (window as unknown as { calls: string[] }).calls)
  await page.goto(`/events?${WINDOW}&selected=1`)
  await page.getByRole('button', { name: 'JS9' }).click()
  await expect.poll(calls).toEqual(['AddDivs', 'Load', 'SetColormap', 'AddDivs', 'Load', 'SetColormap'])
  await page.getByRole('button', { name: 'Close detail' }).click()
  await expect.poll(async () => (await calls()).slice(6)).toEqual(['CloseImage', 'CloseImage'])
})
