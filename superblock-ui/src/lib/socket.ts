import type { Tile } from '@/types'
import { getAccessToken } from '@/lib/auth'

const WS_URL = (import.meta.env.VITE_WS_URL as string | undefined) ?? 'ws://localhost:8000/ws/map/tiles'

// The backend closes with this code when the login is missing or has expired.
const POLICY_VIOLATION = 1008

export interface TileSocket {
  close: () => void
}

export function createTileSocket(
  onTiles: (tiles: Tile[]) => void,
  onStatusChange: (connected: boolean) => void,
  onLoginRequired: () => void,
): TileSocket {
  let ws: WebSocket | null = null
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  let closed = false

  function connect() {
    try {
      ws = new WebSocket(WS_URL)
    } catch {
      onStatusChange(false)
      scheduleReconnect()
      return
    }

    const socket = ws
    ws.onopen = async () => {
      onStatusChange(true)
      // A browser cannot set headers on a WebSocket, so the token is the first message.
      const access_token = await getAccessToken()
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ access_token }))
    }

    ws.onmessage = (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data as string)
        const tiles: Tile[] = Array.isArray(data) ? data : (data as { tiles: Tile[] }).tiles
        if (Array.isArray(tiles)) onTiles(tiles)
      } catch { /* ignore malformed frames */ }
    }

    ws.onclose = (e: CloseEvent) => {
      onStatusChange(false)
      if (closed) return
      if (e.code === POLICY_VIOLATION) onLoginRequired()
      else scheduleReconnect()
    }

    ws.onerror = () => {
      onStatusChange(false)
    }
  }

  function scheduleReconnect() {
    if (closed) return
    const delay = Number(import.meta.env.VITE_WS_RECONNECT_MS ?? 5000)
    reconnectTimer = setTimeout(connect, delay)
  }

  connect()

  return {
    close() {
      closed = true
      if (reconnectTimer) clearTimeout(reconnectTimer)
      ws?.close()
    },
  }
}
