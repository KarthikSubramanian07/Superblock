from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from fastapi.testclient import TestClient

from app.main import app
from app.session_state import edge_packet_store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
with patch.dict(
    os.environ,
    {"AGENT_SEED": "test-seed", "AGENT_ENDPOINT": "https://agent.example/submit"},
):
    import asi1_superblock_skill as chat_skill
import superblock_skill

PACKET = {
    "user_id": "u1",
    "timestamp": "2026-04-24T10:15:30Z",
    "h3_index": "8929a1d7577ffff",
    "als_score": 0.82,
    "context": "walking",
    "noise_db": 72.0,
}


class SkillTests(unittest.TestCase):
    """The skills read the same JSON the real routes return."""

    def setUp(self) -> None:
        edge_packet_store.clear()
        self.addCleanup(edge_packet_store.clear)
        client = TestClient(app)

        def to_app(url, json=None, headers=None, timeout=None):
            reply = client.post(urlsplit(url).path, json=json, headers=headers)
            response = requests.Response()
            response.status_code = reply.status_code
            response._content = reply.content
            return response

        for patcher in (
            patch.dict(os.environ, {"DEMO_MODE": "true"}),
            patch("requests.post", to_app),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_chat_skill_reports_the_ranked_plan(self) -> None:
        edge_packet_store.append_packets([PACKET])
        text = chat_skill.query_backend_orchestration()
        self.assertIn("8929a1d7577ffff", text)
        self.assertIn("Estimated cost: $", text)
        self.assertNotIn("Unknown", text)

    def test_chat_skill_never_invents_a_report(self) -> None:
        self.assertIn("no sensor data", chat_skill.query_backend_orchestration())
        with patch.dict(os.environ, {"DEMO_MODE": "false"}):
            self.assertEqual(
                chat_skill.query_backend_orchestration(), chat_skill.BACKEND_UNAVAILABLE
            )
        with patch("requests.post", side_effect=requests.ConnectionError):
            self.assertEqual(
                chat_skill.query_backend_orchestration(), chat_skill.BACKEND_UNAVAILABLE
            )

    def test_omegaclaw_skill_shows_the_diagnosis(self) -> None:
        edge_packet_store.append_packets([PACKET])
        text = superblock_skill.superblock_analyze()
        self.assertIn("Main Stressor: Extreme Thermal Load", text)
        self.assertNotIn("Unknown", text)
        self.assertNotIn("No recommendations yet", text)
        self.assertIn("is currently a red_zone", text)


if __name__ == "__main__":
    unittest.main()
