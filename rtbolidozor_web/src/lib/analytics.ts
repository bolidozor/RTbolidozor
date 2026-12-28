const ID = 'G-E6LQWSNHVS'
const HOST = 'rtbolidozor.astro.cz'

declare global {
  interface Window {
    dataLayer?: unknown[]
  }
}

// Google's script reads the `arguments` object itself, not an array.
const gtag: (...args: unknown[]) => void = function () {
  // eslint-disable-next-line prefer-rest-params
  window.dataLayer?.push(arguments)
}

/** Counts visits of the public site only, not of development or test copies. */
export function startAnalytics() {
  if (window.location.hostname !== HOST) return
  window.dataLayer = []
  gtag('js', new Date())
  gtag('config', ID, { send_page_view: false })
  const script = document.createElement('script')
  script.async = true
  script.src = `https://www.googletagmanager.com/gtag/js?id=${ID}`
  document.head.append(script)
}

export function trackPage(path: string) {
  gtag('event', 'page_view', { page_path: path })
}
