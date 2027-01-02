from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests
from pydantic import Field
from uagents import Agent, Context, Model

AGENTS_DIR = Path(__file__).resolve().parents[2]
if str(AGENTS_DIR) not in sys.path:
    sys.path.insert(0, str(AGENTS_DIR))

from agent_secrets import resolve_agent_seed


class EdgePacketMessage(Model):
    user_id: str
    timestamp: str
    h3_index: str
    als_score: float = Field(ge=0.0, le=1.0)
    context: str
    noise_db: float = Field(ge=0.0, le=140.0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a uAgent that forwards privacy-safe watch packets to FastAPI.",
    )
    parser.add_argument("--name", default="living-city-ingestor")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--seed",
        default=None,
        help="Agent seed phrase. Defaults to INGESTION_AGENT_SEED or AGENT_SEED.",
    )
    parser.add_argument(
        "--backend-url",
        default="http://127.0.0.1:8000/ingest/edge-packets",
        help="FastAPI edge ingestion endpoint.",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    seed = args.seed or resolve_agent_seed(
        "ingestion", demo_fallback="living-city-ingestor-seed"
    )
    agent = Agent(name=args.name, seed=seed, port=args.port)

    @agent.on_message(model=EdgePacketMessage)
    async def handle_packet(ctx: Context, sender: str, msg: EdgePacketMessage) -> None:
        response = requests.post(
            args.backend_url,
            json={"packets": [msg.model_dump()]},
            timeout=30,
        )
        response.raise_for_status()
        ctx.logger.info("Forwarded packet from %s into backend tile store", sender)

    agent.run()


if __name__ == "__main__":
    main()
