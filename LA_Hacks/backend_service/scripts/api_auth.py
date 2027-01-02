"""Login header for the command-line clients."""

from __future__ import annotations

import os


def auth_headers() -> dict[str, str]:
    """Bearer header from SUPERBLOCK_ACCESS_TOKEN; a DEMO_MODE=true backend needs none."""
    token = os.getenv("SUPERBLOCK_ACCESS_TOKEN", "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}
