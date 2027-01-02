from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

import zetic_mac_edge_node as edge_node

ENDPOINT = "http://backend.test/ingest/edge-packets"


class EdgeNodeTests(unittest.TestCase):
    def run_node(self, *flags: str, key: str = "", cloud_status: int = 200):
        event = {
            "timestamp": "2026-04-24T10:15:30Z",
            "location": {"lat": 34.0488, "lng": -118.2518},
            "metrics": {
                "heart_rate": 91,
                "wrist_temperature": 0.164,
                "environmental_sound_level": 27.1,
                "physical_effort": 0.075,
                "walking_speed": 1.2,
            },
        }
        posts: list[tuple[str, dict]] = []

        def fake_post(url, json=None, **_kwargs):
            posts.append((url, json))
            reply = Mock(status_code=cloud_status if "zetic" in url else 200)
            reply.json.return_value = {"outputs": [[0.42]]}
            if reply.status_code != 200:
                reply.raise_for_status.side_effect = requests.HTTPError("500")
            return reply

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "events.json"
            data.write_text(json.dumps([{"user_id": "u1", "events": [event]}]))
            argv = [
                "edge", "--data", str(data), "--endpoint", ENDPOINT, "--speed", "0",
                "--onnx-model", str(BACKEND_DIR / "artifacts/als/als_model.onnx"), *flags,
            ]
            with (
                patch.object(sys, "argv", argv),
                patch.object(edge_node, "ZETIC_DEPLOYMENT_KEY", key),
                patch.object(edge_node.requests, "post", fake_post),
                contextlib.redirect_stdout(output),
            ):
                edge_node.main()
        return posts, output.getvalue()

    def test_a_configured_key_alone_sends_nothing_to_the_cloud(self) -> None:
        posts, _ = self.run_node(key="placeholder")
        self.assertEqual([url for url, _ in posts], [ENDPOINT])
        packet = posts[0][1]["packets"][0]
        self.assertNotIn("heart_rate", packet)
        self.assertEqual(packet["inference_engine"], "onnxruntime_cpu")

    def test_cloud_inference_is_explicit_and_says_so(self) -> None:
        posts, output = self.run_node("--cloud-inference", key="placeholder")
        self.assertIn("melange.zetic.ai", posts[0][0])
        self.assertEqual(posts[1][1]["packets"][0]["als_score"], 0.42)
        self.assertIn("Raw readings sent to ZETIC", output)
        self.assertNotIn("not transmitted", output)
        self.assertNotIn("Discarding", output)

    def test_falls_back_to_the_local_model_when_the_api_fails(self) -> None:
        posts, _ = self.run_node("--cloud-inference", key="placeholder", cloud_status=500)
        packet = posts[1][1]["packets"][0]
        self.assertTrue(0.0 <= packet["als_score"] <= 1.0)
        self.assertEqual(packet["inference_engine"], "onnxruntime_cpu")

    def test_cloud_inference_without_a_key_stops(self) -> None:
        with self.assertRaisesRegex(SystemExit, "ZETIC_DEPLOYMENT_KEY"):
            self.run_node("--cloud-inference")


if __name__ == "__main__":
    unittest.main()
