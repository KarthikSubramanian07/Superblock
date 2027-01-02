from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.session_state import edge_packet_store

H3_INDEX = "8929a1d7577ffff"


def packet(timestamp: str) -> dict:
    return {
        "user_id": "u1",
        "timestamp": timestamp,
        "h3_index": H3_INDEX,
        "als_score": 0.5,
        "context": "walking",
        "noise_db": 60.0,
    }


class EdgeIngestTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch.dict(os.environ, {"DEMO_MODE": "true"})
        patcher.start()
        self.addCleanup(patcher.stop)
        edge_packet_store.clear()
        self.addCleanup(edge_packet_store.clear)
        self.client = TestClient(app)

    def ingest(self, *timestamps: str):
        response = self.client.post(
            "/ingest/edge-packets", json={"packets": [packet(t) for t in timestamps]}
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def bucket_starts(self, minutes: int) -> list[str]:
        response = self.client.get(f"/map/tiles/history?bucket_minutes={minutes}")
        self.assertEqual(response.status_code, 200)
        return [bucket["bucket_start"] for bucket in response.json()["buckets"]]

    def test_batch_may_mix_timestamps_with_and_without_a_zone(self) -> None:
        body = self.ingest("2026-04-24T10:15:30", "2026-04-24T09:00:00Z")
        self.assertEqual(body["latest_timestamp"], "2026-04-24T10:15:30Z")

    def test_history_buckets_longer_than_an_hour(self) -> None:
        self.ingest("2026-04-24T10:15:30Z", "2026-04-24T11:40:00Z", "2026-04-25T00:00:00Z")
        self.assertEqual(
            self.bucket_starts(120), ["2026-04-24T10:00:00Z", "2026-04-25T00:00:00Z"]
        )
        self.assertEqual(
            self.bucket_starts(1440), ["2026-04-24T00:00:00Z", "2026-04-25T00:00:00Z"]
        )
        self.assertEqual(len(self.bucket_starts(60)), 3)

    def test_history_rejects_impossible_bucket_sizes(self) -> None:
        self.ingest("2026-04-24T10:15:30Z")
        for minutes in (0, -5, 1441):
            response = self.client.get(f"/map/tiles/history?bucket_minutes={minutes}")
            self.assertEqual(response.status_code, 422)

    def test_latest_timestamp_compares_moments_not_text(self) -> None:
        self.ingest("2026-04-24T10:00:00+09:00", "2026-04-24T05:00:00Z")
        latest = self.client.get("/demo/status").json()["latest_edge_timestamp"]
        self.assertEqual(latest, "2026-04-24T05:00:00Z")

    def test_reset_never_reuses_a_version(self) -> None:
        self.ingest("2026-04-24T10:15:30Z")
        seen = edge_packet_store.get_version()
        self.client.post("/demo/reset")
        self.ingest("2026-04-24T10:16:30Z")
        self.assertNotEqual(edge_packet_store.get_version(), seen)

    def test_max_edge_packets_setting_is_used(self) -> None:
        code = (
            "from app.session_state import edge_packet_store as store;"
            "print(store.append_packets([{}] * 300))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "MAX_EDGE_PACKETS": "100"},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), "100")


class TileSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_handler_ends_when_the_tab_closes(self) -> None:
        incoming: asyncio.Queue = asyncio.Queue()
        sent: list[dict] = []
        first_frame = asyncio.Event()

        async def send(message: dict) -> None:
            sent.append(message)
            if message["type"] == "websocket.send":
                first_frame.set()

        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws/map/tiles",
            "raw_path": b"/ws/map/tiles",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "subprotocols": [],
            "client": ("test", 1),
            "server": ("test", 80),
        }
        incoming.put_nowait({"type": "websocket.connect"})
        handler = asyncio.create_task(app(scope, incoming.get, send))
        await asyncio.wait_for(first_frame.wait(), 5)
        self.assertIn("tiles", json.loads(sent[-1]["text"]))

        incoming.put_nowait({"type": "websocket.disconnect", "code": 1001})
        await asyncio.wait_for(handler, 3)


if __name__ == "__main__":
    unittest.main()
