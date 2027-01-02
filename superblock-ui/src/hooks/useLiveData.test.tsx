import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { getMockTilesAtIndex } from '@/data/mock'
import { useStore } from '@/store/useStore'
import { useLiveData } from './useLiveData'

const getAccessToken = vi.hoisted(() => vi.fn<() => Promise<string | null>>())
vi.mock('@/lib/auth', () => ({
  getAccessToken,
  authFetch: (url: string) => fetch(url),
  completeLogin: async () => false,
}))

class FakeSocket {
  static readonly OPEN = 1
  static all: FakeSocket[] = []
  readyState = 1
  sent: string[] = []
  onopen?: () => void
  onmessage?: (e: { data: string }) => void
  onclose?: (e: { code: number }) => void
  onerror?: () => void
  closed = false
  constructor() { FakeSocket.all.push(this) }
  close() { this.closed = true }
  send(data: string) { this.sent.push(data) }
  push(tiles: unknown[]) { this.onmessage?.({ data: JSON.stringify({ tiles }) }) }
}

const TILE = { h3_index: '8929a1d7577ffff', als_score: 0.9, context: 'walking', noise_db: 70 }
const initial = useStore.getState()
let root: Root
let answerHealth: () => void

function Probe() {
  useLiveData()
  return null
}

const toggleDemo = () => act(async () => useStore.getState().toggleDemoMode())

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('fetch', (url: string) => new Promise((resolve, reject) => {
    if (url.endsWith('/health')) answerHealth = () => resolve(new Response('{}'))
    else reject(new Error('offline'))
  }))
  getAccessToken.mockResolvedValue(null)
  FakeSocket.all = []
  useStore.setState(initial, true)
  root = createRoot(document.createElement('div'))
  await act(async () => root.render(<Probe />))
})

afterEach(() => act(async () => root.unmount()))

test('going back to demo before the health check ends opens no socket', async () => {
  await toggleDemo()
  await toggleDemo()
  await act(async () => answerHealth())
  expect(FakeSocket.all).toHaveLength(0)
  expect(useStore.getState().isLive).toBe(false)
})

test('a backend reset empties the live map', async () => {
  await toggleDemo()
  await act(async () => answerHealth())
  await act(async () => FakeSocket.all[0].push([TILE]))
  expect(useStore.getState().tiles).toEqual([TILE])
  await act(async () => FakeSocket.all[0].push([]))
  expect(useStore.getState().tiles).toEqual([])
})

test('an offline poll keeps the hour picked on the slider', async () => {
  vi.useFakeTimers()
  try {
    await toggleDemo()
    await act(async () => answerHealth())
    await act(async () => useStore.getState().setTimeIndex(6))
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })
    expect(useStore.getState().tiles).toBe(getMockTilesAtIndex(6))
  } finally {
    vi.useRealTimers()
  }
})

test('the map socket sends the login first', async () => {
  getAccessToken.mockResolvedValue('token-1')
  await toggleDemo()
  await act(async () => answerHealth())
  await act(async () => FakeSocket.all[0].onopen?.())
  expect(FakeSocket.all[0].sent).toEqual(['{"access_token":"token-1"}'])
})

test('a refused login stops reconnecting and asks for one', async () => {
  vi.useFakeTimers()
  try {
    await toggleDemo()
    await act(async () => answerHealth())
    await act(async () => FakeSocket.all[0].push([TILE]))
    await act(async () => FakeSocket.all[0].onclose?.({ code: 1008 }))
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000) })
    expect(FakeSocket.all).toHaveLength(1)
    expect(useStore.getState()).toMatchObject({ needsLogin: true, isLive: false })
    expect(useStore.getState().tiles).toBe(getMockTilesAtIndex(useStore.getState().timeIndex))

    await toggleDemo()
    expect(useStore.getState().needsLogin).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})
