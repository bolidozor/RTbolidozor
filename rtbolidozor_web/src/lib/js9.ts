// JS9 is a set of plain scripts served from /js9/. They are large, so they are
// loaded only when somebody switches the event browser to the JS9 viewer.

interface JS9Api {
  /** Set once the WebAssembly part, which reads FITS files, is running too. */
  readied?: boolean
  AddDivs(id: string): void
  Load(url: string, options: { display: string; onload?: () => void }): void
  SetColormap(name: string, options: { display: string }): void
  CloseImage(options: { display: string }): void
}

declare global {
  interface Window {
    JS9?: JS9Api
    JS9Prefs?: { globalOpts: Record<string, unknown> }
  }
}

const READY_TIMEOUT = 30_000
const STYLES = ['js9support.css', 'js9.css']
const SCRIPTS = ['js9prefs.js', 'js9support.min.js', 'js9.min.js', 'js9plugins.js']

let loading: Promise<JS9Api> | undefined

function append(element: HTMLScriptElement | HTMLLinkElement): Promise<void> {
  return new Promise((resolve, reject) => {
    element.onload = () => resolve()
    element.onerror = () => reject(new Error('JS9 could not be loaded'))
    document.head.append(element)
  })
}

async function load(): Promise<JS9Api> {
  for (const file of STYLES) {
    const link = document.createElement('link')
    link.rel = 'stylesheet'
    link.href = `/js9/${file}`
    void append(link).catch(console.error)
  }
  for (const file of SCRIPTS) {
    const script = document.createElement('script')
    script.src = `/js9/${file}`
    await append(script)
    // The site has no JS9 helper server; without this JS9 waits for one.
    if (window.JS9Prefs) window.JS9Prefs.globalOpts.helperType = 'none'
  }
  for (let waited = 0; waited < READY_TIMEOUT; waited += 50) {
    if (window.JS9?.readied) return window.JS9
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
  throw new Error('JS9 did not start')
}

export function loadJS9(): Promise<JS9Api> {
  loading ??= load().catch((error) => {
    loading = undefined
    throw error
  })
  return loading
}
