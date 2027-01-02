from __future__ import annotations

import os
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from app.session_state import watch_event_store
from app.settings import get_settings
from tests.test_als import make_watch_event

# Everything else must ask for a login. Add a route here only if its answer holds
# no health or location data about anyone.
PUBLIC_ROUTES = {
    "GET /health",
    "GET /als/health",
    "GET /model/info",
    "GET /als/model/info",
    "GET /contracts/app-ingestion",
    "GET /planner/interventions",
    "GET /agents",
    "GET /demo/status",
    "GET /mongo/stats",
    "POST /verify-human",
}

class ProductionModeTests(unittest.TestCase):
    def setUp(self) -> None:
        settings = get_settings()
        for patcher in (
            patch.dict(os.environ, {"DEMO_MODE": "false"}),
            patch.object(settings, "auth0_domain", "tenant.example"),
            patch.object(settings, "auth0_audience", "https://api.example"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        watch_event_store.clear()
        self.addCleanup(watch_event_store.clear)
        watch_event_store.append_events(
            "auth0|alice", [make_watch_event("2026-04-24T10:15:30Z", heart_rate=91)]
        )
        self.client = TestClient(app)

    def as_user(self, subject: str):
        return patch("app.security.get_auth0_user", return_value={"sub": subject})

    def test_every_other_route_rejects_anonymous_callers(self) -> None:
        checked = 0
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in route.methods:
                if f"{method} {route.path}" in PUBLIC_ROUTES:
                    continue
                url = route.path.replace("{user_id}", "auth0|alice").replace(
                    "{h3_index}", "8929a1d7577ffff"
                )
                with self.subTest(route=f"{method} {route.path}"):
                    response = self.client.request(method, url, json={})
                    self.assertEqual(response.status_code, 401)
                checked += 1
        self.assertGreater(checked, 15)

    def test_raw_watch_events_need_a_login(self) -> None:
        response = self.client.get("/ingest/watch-events/auth0|alice")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("heart_rate", response.text)

    def test_raw_watch_events_are_readable_only_by_their_owner(self) -> None:
        with self.as_user("auth0|mallory"):
            response = self.client.get(
                "/ingest/watch-events/auth0|alice", headers={"Authorization": "Bearer t"}
            )
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("heart_rate", response.text)

        with self.as_user("auth0|alice"):
            response = self.client.get(
                "/ingest/watch-events/auth0|alice", headers={"Authorization": "Bearer t"}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["latest_event"]["metrics"]["heart_rate"], 91)

    def assert_socket_refused(self, first_message: object) -> None:
        with self.client.websocket_connect("/ws/map/tiles") as socket:
            socket.send_json(first_message)
            with self.assertRaises(WebSocketDisconnect) as closed:
                socket.receive_json()
        self.assertEqual(closed.exception.code, 1008)

    def test_map_socket_sends_nothing_without_a_login(self) -> None:
        for message in ({"access_token": None}, {"access_token": ""}, {}, [], "text"):
            with self.subTest(message=message):
                self.assert_socket_refused(message)
        with patch(
            "app.security.get_auth0_user", side_effect=HTTPException(status_code=401)
        ):
            self.assert_socket_refused({"access_token": "forged"})

    def test_map_socket_streams_until_the_login_expires(self) -> None:
        with (
            patch(
                "app.security.get_auth0_user",
                return_value={"sub": "u", "exp": time.time() + 1},
            ),
            self.client.websocket_connect("/ws/map/tiles") as socket,
        ):
            socket.send_json({"access_token": "t"})
            self.assertIn("tiles", socket.receive_json())
            with self.assertRaises(WebSocketDisconnect) as closed:
                socket.receive_json()
        self.assertEqual(closed.exception.code, 1008)


if __name__ == "__main__":
    unittest.main()
