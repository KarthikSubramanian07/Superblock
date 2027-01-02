import { beforeEach, expect, test, vi } from 'vitest'
import { getMockHotspotIds, getMockTilesAtIndex } from '@/data/mock'
import { useStore } from './useStore'

const [tileA, tileB] = getMockHotspotIds()
const initial = useStore.getState()

const settle = () => new Promise(resolve => setTimeout(resolve, 0))

// Each request waits until the test answers it.
let pending: { url: string; reply: (body: unknown) => void }[]

async function takeRequest(path: string) {
  await settle()
  const index = pending.findIndex(p => p.url.includes(path))
  expect(index, `no request for ${path}`).toBeGreaterThanOrEqual(0)
  return pending.splice(index, 1)[0]
}

const alertFor = (h3_index: string) => ({
  h3_index, summary: `about ${h3_index}`, primary_stressor: '', stressors: [],
  als_score: 0.8, severity: 'high', recommended_action: '',
})

beforeEach(() => {
  pending = []
  vi.stubGlobal('fetch', (url: string) => new Promise(resolve => {
    pending.push({ url, reply: body => resolve(new Response(JSON.stringify(body))) })
  }))
  useStore.setState(initial, true)
})

test('moving the time slider keeps the live tiles', () => {
  const live = [{ h3_index: tileA, als_score: 0.9, context: 'walking' as const, noise_db: 70 }]
  useStore.setState({ isLive: true, tiles: live })
  useStore.getState().setTimeIndex(6)
  expect(useStore.getState().tiles).toBe(live)

  useStore.setState({ isLive: false })
  useStore.getState().setTimeIndex(6)
  expect(useStore.getState().tiles).toBe(getMockTilesAtIndex(6))
})

test('picking another hotspot clears the finished simulation', async () => {
  const s = useStore.getState()
  s.setSelectedHex(tileA)
  s.setSelectedIntervention('parklet')
  const run = s.runSimulation()
  ;(await takeRequest('/simulate')).reply({ before: { avg_als: 0.8 }, after: { avg_als: 0.7 } })
  await run
  expect(useStore.getState().simResult?.h3_index).toBe(tileA)

  s.setSelectedHex(tileB)
  expect(useStore.getState().simResult).toBeNull()
})

test('a simulation that finishes after switching hotspot is dropped', async () => {
  const s = useStore.getState()
  s.setSelectedHex(tileA)
  s.setSelectedIntervention('parklet')
  const run = s.runSimulation()
  s.setSelectedHex(tileB)
  expect(useStore.getState().simRunning).toBe(false)
  ;(await takeRequest('/simulate')).reply({ before: { avg_als: 0.8 }, after: { avg_als: 0.7 } })
  await run
  expect(useStore.getState().simResult).toBeNull()
})

test('a diagnosis is shown only for the selected tile', async () => {
  const s = useStore.getState()
  useStore.setState({ isLive: true })

  s.setSelectedHex(tileA)
  const slow = await takeRequest('/red-zone-alerts')
  s.setSelectedHex(tileB)
  ;(await takeRequest('/red-zone-alerts')).reply({ alerts: [alertFor(tileA), alertFor(tileB)] })
  await settle()
  slow.reply({ alerts: [alertFor(tileA)] })
  await settle()
  expect(useStore.getState().diagnosisResult?.h3_index).toBe(tileB)

  s.setSelectedHex(tileB)
  ;(await takeRequest('/red-zone-alerts')).reply({ alerts: [alertFor(tileA)] })
  await settle()
  expect(useStore.getState().diagnosisResult).toBeNull()
})
