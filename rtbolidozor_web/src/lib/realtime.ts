const RECONNECT_DELAY = 5_000

export interface Detection {
  type: string
  station: string
  observatory: string
}

export function realtimeUrl({ protocol, host } = window.location): string {
  return `${protocol === 'https:' ? 'wss' : 'ws'}://${host}/ws/`
}

/**
 * Reports each detection in the network as it comes, and connects again when
 * the connection drops. Returns a function that ends the connection.
 */
export function subscribeToDetections(
  onDetection: (detection: Detection) => void,
  onConnected: (connected: boolean) => void = () => {},
): () => void {
  let socket: WebSocket
  let timer: ReturnType<typeof setTimeout> | undefined
  let closed = false

  function connect() {
    socket = new WebSocket(realtimeUrl())
    socket.onopen = () => onConnected(true)
    socket.onmessage = (event) => {
      let detection: Detection | undefined
      try {
        detection = JSON.parse(event.data).message
      } catch (error) {
        console.error('Unreadable realtime message', error)
      }
      if (detection) onDetection(detection)
    }
    socket.onclose = () => {
      if (closed) return
      onConnected(false)
      timer = setTimeout(connect, RECONNECT_DELAY)
    }
  }

  connect()
  return () => {
    closed = true
    clearTimeout(timer)
    socket.close()
  }
}

/** A short falling tone. Browsers stay silent until the visitor first clicks on the page. */
export function playDetectionSound() {
  if (!window.AudioContext) return
  const context = new AudioContext()
  const oscillator = context.createOscillator()
  const gain = context.createGain()
  const now = context.currentTime
  oscillator.connect(gain)
  gain.connect(context.destination)
  oscillator.frequency.setValueAtTime(880, now)
  oscillator.frequency.exponentialRampToValueAtTime(440, now + 0.3)
  gain.gain.setValueAtTime(0.4, now)
  gain.gain.exponentialRampToValueAtTime(0.001, now + 0.4)
  oscillator.onended = () => void context.close()
  oscillator.start(now)
  oscillator.stop(now + 0.4)
}
