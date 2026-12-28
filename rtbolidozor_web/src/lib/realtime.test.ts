import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { realtimeUrl, subscribeToDetections } from './realtime'

class FakeSocket {
  static all: FakeSocket[] = []
  onmessage?: (event: { data: string }) => void
  onclose?: () => void
  constructor(public url: string) {
    FakeSocket.all.push(this)
  }
  close() {
    this.onclose?.()
  }
}

beforeEach(() => {
  FakeSocket.all = []
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', FakeSocket)
})
afterEach(() => vi.useRealTimers())

it('connects to the host the page came from', () => {
  expect(realtimeUrl({ protocol: 'https:', host: 'rtbolidozor.astro.cz' } as Location)).toBe(
    'wss://rtbolidozor.astro.cz/ws/',
  )
  expect(realtimeUrl({ protocol: 'http:', host: 'localhost:5173' } as Location)).toBe('ws://localhost:5173/ws/')
})

it('reports detections and survives an unreadable message', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const onDetection = vi.fn()
  subscribeToDetections(onDetection)
  const [socket] = FakeSocket.all
  socket.onmessage!({ data: 'not json' })
  socket.onmessage!({ data: '{"message":{"type":"event","station":"A-R1","observatory":"A"}}' })
  expect(onDetection.mock.calls).toEqual([[{ type: 'event', station: 'A-R1', observatory: 'A' }]])
})

it('connects again after the connection drops', () => {
  subscribeToDetections(vi.fn())
  FakeSocket.all[0].onclose!()
  expect(FakeSocket.all).toHaveLength(1)
  vi.advanceTimersByTime(5_000)
  expect(FakeSocket.all).toHaveLength(2)
})

it('stays closed once the page is left', () => {
  const unsubscribe = subscribeToDetections(vi.fn())
  unsubscribe()
  vi.advanceTimersByTime(60_000)
  expect(FakeSocket.all).toHaveLength(1)
})
