from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
load_dotenv(Path(__file__).parent.parent / ".env.local", override=True)

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.agent_integration import (
    build_agent_orchestration_flow,
    build_planning_request_for_agent,
    build_red_zone_alerts_for_agents,
    build_simulation_request_for_agent,
)
from app.als_feature_contract import ALS_DEFAULT_FILL_VALUE, ALS_FEATURE_LIMITS
from app.als_model_loader import (
    MissingAlsArtifactsError,
    get_loaded_als_model,
    predict_als_scores,
    score_to_band,
)
from app.als_pipeline import derive_als_features_from_watch_sequence
from app.edge_pipeline import aggregate_packets_to_tiles, build_privacy_packet, parse_timestamp
from app.edge_pipeline import build_agent_hotspots, build_history_buckets, build_hotspot_detail
from app.feature_contract import (
    COMPONENT_ABS_LIMIT,
    DEFAULT_FEATURE_FILL_VALUE,
    EXPECTED_FEATURES,
    MAGNITUDE_MAX_LIMIT,
)
from app.model_loader import (
    MissingArtifactsError,
    get_loaded_model,
    predict_classes,
    predict_probabilities,
    probabilities_to_classes,
    smooth_probabilities,
)
from app.live_agent_bridge import run_live_agent_workflow
from app.mongo_store import get_mongo_store
from app.schemas import (
    ALSModelInfoResponse,
    ALSPredictionRequest,
    ALSPredictionResponse,
    ALSSequencePredictionItemResponse,
    ALSSequencePredictionRequest,
    ALSSequencePredictionResponse,
    BatchContextPredictionRequest,
    BatchContextPredictionResponse,
    ContextPredictionRequest,
    ContextPredictionResponse,
    AgentPlanningRequestResponse,
    AgentRedZoneAlertResponse,
    AgentRedZoneAlertsResponse,
    AgentSimulationRequestResponse,
    AgentLiveWorkflowResponse,
    AgentWorkflowRequest,
    AgentWorkflowResponse,
    EdgeTelemetryIngestionRequest,
    EdgeTelemetryIngestionResponse,
    AgentHotspotResponse,
    AgentHotspotsResponse,
    AppIngestionContractResponse,
    HealthResponse,
    DemoResetResponse,
    DemoStatusResponse,
    HotspotDetailResponse,
    MapTileHistoryResponse,
    MapTilesResponse,
    ModelInfoResponse,
    SequenceBatchContextPredictionResponse,
    SequenceContextPredictionRequest,
    SequenceContextPredictionResponse,
    SimulationRequest,
    SimulationResponse,
    WatchALSSequencePredictionItemResponse,
    WatchALSSequencePredictionRequest,
    WatchALSSequencePredictionResponse,
    WatchEvent,
    WatchEventsIngestionRequest,
    WatchEventsIngestionResponse,
    WatchPrivacyPacketItemResponse,
    WatchPrivacyPacketSequenceResponse,
    WatchUserEventsResponse,
)
from app.session_state import (
    als_scalar_store,
    edge_packet_store,
    session_smoother_store,
    watch_event_store,
)
from app.simulation import simulate_intervention
from app.settings import get_settings
from app.security import authorize_websocket, demo_mode_enabled, require_own_user_id, require_write_access
from training.als_constants import ALS_FEATURE_NAMES
from app.world_id import verify_world_id_proof, WorldIDProof

app = FastAPI(title="The Living City Context Classifier", version="1.0.0")

_settings = get_settings()
_cors_origins = _settings.allowed_origins
# Safari/Chrome reject credentials with wildcard; never combine "*" with credentials.
_allow_credentials = "*" not in _cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins if _cors_origins else ["http://localhost:5173"],
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Connect to MongoDB Atlas on startup
mongo = get_mongo_store()


logger = logging.getLogger(__name__)


def _seed_from_mock_json() -> int:
    """Seed in-memory store from mockData.json peak-hour tiles (fallback when MongoDB unavailable)."""
    import json as _json, random as _random
    from datetime import datetime, timedelta, timezone
    candidates = [
        Path(__file__).parents[3] / "superblock-ui" / "src" / "data" / "mockData.json",
        Path(__file__).parents[4] / "superblock-ui" / "src" / "data" / "mockData.json",
    ]
    mock_path = next((p for p in candidates if p.exists()), None)
    if mock_path is None:
        logger.warning("mockData.json not found — skipping demo seed")
        return 0

    with open(mock_path) as f:
        mock = _json.load(f)

    frames = {t["label"]: t for t in mock.get("timeframes", [])}
    tiles = frames.get("2:00 PM", {}).get("tiles", [])
    if not tiles:
        return 0

    now = datetime.now(timezone.utc)
    packets = []
    for tile in tiles:
        for _ in range(3):
            ts = now - timedelta(minutes=_random.randint(0, 30), seconds=_random.randint(0, 59))
            packets.append({
                "user_id":   f"seed_u{_random.randint(1, 999):04d}",
                "h3_index":  tile["h3_index"],
                "als_score": tile["als_score"],
                "context":   tile["context"],
                "noise_db":  tile["noise_db"],
                "timestamp": ts.isoformat(),
            })

    edge_packet_store.append_packets(packets)
    return len(packets)


@app.on_event("startup")
def seed_on_startup() -> None:
    """Seed in-memory store: try MongoDB first, fall back to mockData.json."""
    packets = mongo.get_all_packets()
    if packets:
        edge_packet_store.append_packets(packets)
        logger.info("Seeded %d packets from MongoDB", len(packets))
        return
    n = _seed_from_mock_json()
    if n:
        logger.info("Seeded %d packets from mockData.json (MongoDB unavailable)", n)

OFFICIAL_INGESTION_PATH = "/ingest/edge-packets"
DEV_ONLY_PATHS = [
    "/ingest/watch-events",
    "/predict/als/watch/sequence",
    "/predict/als/watch/privacy-packets",
]
FRONTEND_ENDPOINTS = [
    "/map/tiles",
    "/ws/map/tiles",
    "/map/tiles/history",
    "/map/tiles/{h3_index}",
]
AGENT_ENDPOINTS = [
    "/agents/hotspots",
    "/agents/diagnosis/red-zone-alerts",
    "/agents/simulation-request/{h3_index}",
    "/agents/planning-request/{h3_index}",
    "/agents/orchestrate",
    "/agents/orchestrate/live",
]


def _build_app_ingestion_contract() -> AppIngestionContractResponse:
    return AppIngestionContractResponse(
        official_ingestion_path=OFFICIAL_INGESTION_PATH,
        method="POST",
        description=(
            "Production app and device builds should send only privacy-safe edge packets "
            "to this endpoint. Raw watch-event routes remain available for development only."
        ),
        packet_fields={
            "user_id": "string",
            "timestamp": "ISO 8601 UTC string",
            "h3_index": "H3 resolution 9 string",
            "als_score": "float in [0.0, 1.0]",
            "context": "stationary | walking | transit_like",
            "noise_db": "float in [0.0, 140.0]",
        },
        dev_only_paths=DEV_ONLY_PATHS,
        frontend_endpoints=FRONTEND_ENDPOINTS,
        agent_endpoints=AGENT_ENDPOINTS,
        example_payload={
            "packets": [
                {
                    "user_id": "demo_user_01",
                    "timestamp": "2026-04-24T10:15:30Z",
                    "h3_index": "8929a1d7577ffff",
                    "als_score": 0.82,
                    "context": "walking",
                    "noise_db": 72.0,
                }
            ]
        },
    )


def _latest_edge_timestamp(packets: list[dict[str, object]]) -> object | None:
    if not packets:
        return None
    return max(parse_timestamp(packet["timestamp"]) for packet in packets)


@app.post("/verify-human")
async def verify_human(proof: WorldIDProof):
    success = await verify_world_id_proof(proof.model_dump())
    return {"success": success, "demo_mode": demo_mode_enabled()}

@app.get("/health", response_model=HealthResponse)
def healthcheck() -> HealthResponse:
    settings = get_settings()
    try:
        loaded = get_loaded_model()
        return HealthResponse(
            status="ready",
            model_loaded=True,
            model_version=loaded.model_version,
        )
    except MissingArtifactsError:
        return HealthResponse(
            status="artifacts_missing",
            model_loaded=False,
            model_version=settings.model_version,
        )


@app.get("/als/health", response_model=HealthResponse)
def als_healthcheck() -> HealthResponse:
    settings = get_settings()
    try:
        loaded = get_loaded_als_model()
        return HealthResponse(
            status="ready",
            model_loaded=True,
            model_version=loaded.model_version,
        )
    except MissingAlsArtifactsError:
        return HealthResponse(
            status="artifacts_missing",
            model_loaded=False,
            model_version=settings.als_model_version,
        )


@app.get("/model/info", response_model=ModelInfoResponse)
def model_info() -> ModelInfoResponse:
    try:
        loaded = get_loaded_model()
    except MissingArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return ModelInfoResponse(
        model_version=loaded.model_version,
        classifier_name=loaded.classifier_name,
        classes=loaded.classes,
        feature_names=loaded.feature_names,
        training_metrics=loaded.training_metrics,
        feature_validation={
            "known_feature_count": len(EXPECTED_FEATURES),
            "missing_features_allowed": "true",
            "missing_feature_fill_value": DEFAULT_FEATURE_FILL_VALUE,
            "component_abs_limit": COMPONENT_ABS_LIMIT,
            "magnitude_max_limit": MAGNITUDE_MAX_LIMIT,
            "sequence_smoothing_default_window": 3,
        },
    )


@app.get("/als/model/info", response_model=ALSModelInfoResponse)
def als_model_info() -> ALSModelInfoResponse:
    try:
        loaded = get_loaded_als_model()
    except MissingAlsArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return ALSModelInfoResponse(
        model_version=loaded.model_version,
        regressor_name=loaded.regressor_name,
        feature_names=loaded.feature_names,
        training_metrics=loaded.training_metrics,
        feature_validation={
            "known_feature_count": len(ALS_FEATURE_NAMES),
            "missing_features_allowed": "true",
            "missing_feature_fill_value": ALS_DEFAULT_FILL_VALUE,
            "hr_min_limit": ALS_FEATURE_LIMITS["hr_mean"][0],
            "hr_max_limit": ALS_FEATURE_LIMITS["hr_mean"][1],
            "sequence_smoothing_default_window": 3,
        },
    )


@app.post("/ingest/watch-events", response_model=WatchEventsIngestionResponse)
def ingest_watch_events(
    payload: WatchEventsIngestionRequest,
    _auth: dict = Depends(require_write_access),
) -> WatchEventsIngestionResponse:
    serialized_events = [event.model_dump(mode="json") for event in payload.events]
    stored_events = watch_event_store.append_events(payload.user_id, serialized_events)
    latest_timestamp = max(event.timestamp for event in payload.events)

    return WatchEventsIngestionResponse(
        user_id=payload.user_id,
        accepted_events=len(payload.events),
        stored_events=stored_events,
        latest_timestamp=latest_timestamp,
    )


@app.get("/ingest/watch-events/{user_id}", response_model=WatchUserEventsResponse)
def get_watch_events(
    user_id: str,
    _auth: dict = Depends(require_own_user_id),
) -> WatchUserEventsResponse:
    stored_events = watch_event_store.get_events(user_id)
    latest_event = watch_event_store.get_latest_event(user_id)

    return WatchUserEventsResponse(
        user_id=user_id,
        event_count=len(stored_events),
        latest_event=WatchEvent.model_validate(latest_event) if latest_event else None,
        events=[WatchEvent.model_validate(event) for event in stored_events],
    )


@app.post("/ingest/edge-packets", response_model=EdgeTelemetryIngestionResponse)
async def ingest_edge_packets(
    payload: EdgeTelemetryIngestionRequest,
    _auth: dict = Depends(require_write_access),
) -> EdgeTelemetryIngestionResponse:
    serialized_packets: list[dict] = []
    for packet in payload.packets:
        data = packet.model_dump(mode="json")
        # Never trust client-asserted humanity; only set after server verification.
        data.pop("is_verified_human", None)
        proof = data.pop("humanity_proof", None)
        verified = False
        if proof:
            verified = await verify_world_id_proof(proof)
            if not verified and not demo_mode_enabled():
                raise HTTPException(
                    status_code=401,
                    detail="Invalid World ID proof",
                )
        elif not demo_mode_enabled():
            raise HTTPException(
                status_code=401,
                detail="World ID proof required when DEMO_MODE=false",
            )
        data["is_verified_human"] = verified
        serialized_packets.append(data)

    stored_packets = edge_packet_store.append_packets(serialized_packets)
    unique_tiles = len({packet.h3_index for packet in payload.packets})
    latest_timestamp = max(packet.timestamp for packet in payload.packets)
    logger.info(
        "Ingested %s edge packets across %s tile(s); latest=%s",
        len(payload.packets),
        unique_tiles,
        latest_timestamp.isoformat(),
    )

    # Persist to MongoDB Atlas for durable storage
    mongo.persist_packets(serialized_packets)

    return EdgeTelemetryIngestionResponse(
        accepted_packets=len(payload.packets),
        stored_packets=stored_packets,
        unique_tiles=unique_tiles,
        latest_timestamp=latest_timestamp,
        ingestion_mode="privacy_safe_edge_packets",
        official_contract=OFFICIAL_INGESTION_PATH,
    )


@app.get("/mongo/stats")
def mongo_stats():
    """Return MongoDB Atlas collection statistics."""
    return get_mongo_store().get_stats()


@app.get("/agents")
def get_agents():
    packets = edge_packet_store.get_packets()
    tiles = aggregate_packets_to_tiles(packets)
    red_zones = sum(1 for t in tiles if t.get("status") == "red_zone")
    return [
        {"id": "ingestion",  "label": "Ingestion Agent",  "status": "active",  "message": f"Processing {len(packets)} edge packets"},
        {"id": "mapping",    "label": "Mapping Agent",    "status": "active",  "message": f"{len(tiles)} tiles · {red_zones} red zones"},
        {"id": "diagnosis",  "label": "Diagnosis Agent",  "status": "idle",    "message": "Waiting for hotspot query"},
        {"id": "simulation", "label": "Simulation Agent", "status": "idle",    "message": "Ready"},
        {"id": "planner",    "label": "Planner Agent",    "status": "idle",    "message": "Ready"},
        {"id": "narrator",   "label": "Narrator Agent",   "status": "idle",    "message": "Ready"},
    ]


@app.get("/planner/interventions")
def get_planner_interventions():
    from app.simulation import INTERVENTION_LIBRARY
    label_map = {
        "shade_canopy":        ("Shade Canopy",        "🌿"),
        "longer_crossing_time":("Longer Walk Signal",  "🚦"),
        "parklet":             ("Parklet",             "🪑"),
        "pedestrian_bridge":   ("Pedestrian Bridge",   "🌉"),
    }
    desc_map = {
        "shade_canopy":        "Install shade sails along 5th St reducing surface temp by 4°C",
        "longer_crossing_time":"Extend pedestrian crossing time by 15s at 5th & Grand",
        "parklet":             "Install resting parklet with seating and greenery",
        "pedestrian_bridge":   "Grade-separated crossing eliminating vehicle conflict zone",
    }
    interventions = []
    for iid, vals in INTERVENTION_LIBRARY.items():
        label, icon = label_map.get(iid, (iid, "⚡"))
        cost = vals["cost_usd"]
        delta = vals["als_reduction"]
        interventions.append({
            "id":                  iid,
            "label":               label,
            "icon":                icon,
            "predicted_als_delta": -round(delta, 4),
            "estimated_cost_usd":  cost,
            "relief_coefficient":  round(delta / max(cost, 1), 10),
            "description":         desc_map.get(iid, ""),
        })
    return sorted(interventions, key=lambda x: x["relief_coefficient"], reverse=True)


@app.get("/map/tiles", response_model=MapTilesResponse)
def get_map_tiles(
    _auth: dict = Depends(require_write_access),
) -> MapTilesResponse:
    tiles = aggregate_packets_to_tiles(edge_packet_store.get_packets())
    return MapTilesResponse(tiles=tiles, tile_count=len(tiles))


@app.get("/contracts/app-ingestion", response_model=AppIngestionContractResponse)
def get_app_ingestion_contract() -> AppIngestionContractResponse:
    return _build_app_ingestion_contract()


@app.get("/demo/status", response_model=DemoStatusResponse)
def get_demo_status() -> DemoStatusResponse:
    packets = edge_packet_store.get_packets()
    tiles = aggregate_packets_to_tiles(packets)
    hotspots = build_agent_hotspots(packets, limit=50)
    return DemoStatusResponse(
        official_ingestion_path=OFFICIAL_INGESTION_PATH,
        edge_packet_count=edge_packet_store.total_packets(),
        watch_event_count=watch_event_store.total_events(),
        unique_edge_users=len({str(packet["user_id"]) for packet in packets}),
        active_tile_count=len(tiles),
        hotspot_count=len(hotspots),
        latest_edge_timestamp=_latest_edge_timestamp(packets),
        red_zone_count=sum(1 for tile in tiles if tile["status"] == "red_zone"),
        verified_human_packet_count=sum(1 for p in packets if p.get("is_verified_human", False)),
        dev_only_paths=DEV_ONLY_PATHS,
        frontend_endpoints=FRONTEND_ENDPOINTS,
        agent_endpoints=AGENT_ENDPOINTS,
    )


@app.post("/demo/reset", response_model=DemoResetResponse)
def reset_demo_state(
    _auth: dict = Depends(require_write_access),
) -> DemoResetResponse:
    cleared_edge_packets = edge_packet_store.total_packets()
    cleared_watch_events = watch_event_store.total_events()
    cleared_context_sessions = session_smoother_store.clear_all()
    cleared_als_sessions = als_scalar_store.clear_all()
    edge_packet_store.clear()
    watch_event_store.clear()
    logger.info(
        "Reset demo state: cleared %s edge packets, %s watch events, %s context sessions, %s als sessions",
        cleared_edge_packets,
        cleared_watch_events,
        cleared_context_sessions,
        cleared_als_sessions,
    )
    return DemoResetResponse(
        status="reset",
        cleared_edge_packets=cleared_edge_packets,
        cleared_watch_events=cleared_watch_events,
        cleared_context_sessions=cleared_context_sessions,
        cleared_als_sessions=cleared_als_sessions,
    )


@app.get("/map/tiles/history", response_model=MapTileHistoryResponse)
def get_map_tiles_history(
    bucket_minutes: int = Query(60, ge=1, le=1440),
    limit: int = 24,
    _auth: dict = Depends(require_write_access),
) -> MapTileHistoryResponse:
    buckets = build_history_buckets(
        edge_packet_store.get_packets(),
        bucket_minutes=bucket_minutes,
        limit=limit,
    )
    return MapTileHistoryResponse(
        buckets=buckets,
        bucket_minutes=bucket_minutes,
    )


@app.get("/map/tiles/{h3_index}", response_model=HotspotDetailResponse)
def get_hotspot_detail(
    h3_index: str,
    _auth: dict = Depends(require_write_access),
) -> HotspotDetailResponse:
    detail = build_hotspot_detail(edge_packet_store.get_packets(), h3_index)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Unknown h3_index: {h3_index}")
    return HotspotDetailResponse(**detail)


@app.get("/agents/hotspots", response_model=AgentHotspotsResponse)
def get_agent_hotspots(
    limit: int = 10,
    _auth: dict = Depends(require_write_access),
) -> AgentHotspotsResponse:
    hotspots = build_agent_hotspots(edge_packet_store.get_packets(), limit=limit)
    return AgentHotspotsResponse(
        hotspots=[
            AgentHotspotResponse(rank=index, **hotspot)
            for index, hotspot in enumerate(hotspots, start=1)
        ],
        hotspot_count=len(hotspots),
    )


@app.get("/agents/diagnosis/red-zone-alerts", response_model=AgentRedZoneAlertsResponse)
def get_agent_red_zone_alerts(
    limit: int = 10,
    _auth: dict = Depends(require_write_access),
) -> AgentRedZoneAlertsResponse:
    alerts = build_red_zone_alerts_for_agents(edge_packet_store.get_packets(), limit=limit)
    return AgentRedZoneAlertsResponse(
        alerts=[AgentRedZoneAlertResponse(**alert) for alert in alerts],
        alert_count=len(alerts),
    )


@app.get(
    "/agents/simulation-request/{h3_index}",
    response_model=AgentSimulationRequestResponse,
)
def get_agent_simulation_request(
    h3_index: str,
    _auth: dict = Depends(require_write_access),
) -> AgentSimulationRequestResponse:
    request_payload = build_simulation_request_for_agent(
        edge_packet_store.get_packets(),
        h3_index=h3_index,
    )
    if request_payload is None:
        raise HTTPException(status_code=404, detail=f"Unknown h3_index: {h3_index}")
    return AgentSimulationRequestResponse(**request_payload)


@app.get(
    "/agents/planning-request/{h3_index}",
    response_model=AgentPlanningRequestResponse,
)
def get_agent_planning_request(
    h3_index: str,
    _auth: dict = Depends(require_write_access),
) -> AgentPlanningRequestResponse:
    request_payload = build_planning_request_for_agent(
        edge_packet_store.get_packets(),
        h3_index=h3_index,
    )
    if request_payload is None:
        raise HTTPException(status_code=404, detail=f"Unknown h3_index: {h3_index}")
    return AgentPlanningRequestResponse(**request_payload)


@app.post("/agents/orchestrate/internal", response_model=AgentWorkflowResponse)
def orchestrate_agent_flow_internal(
    payload: AgentWorkflowRequest,
    _auth: dict = Depends(require_write_access),
) -> AgentWorkflowResponse:
    flow = build_agent_orchestration_flow(
        edge_packet_store.get_packets(),
        h3_index=payload.h3_index,
    )
    if flow is None:
        detail = (
            f"Unknown h3_index: {payload.h3_index}"
            if payload.h3_index
            else "No hotspots available to orchestrate."
        )
        raise HTTPException(status_code=404, detail=detail)
    return AgentWorkflowResponse(**flow)


@app.post("/agents/orchestrate", response_model=AgentWorkflowResponse)
def orchestrate_agent_flow(
    payload: AgentWorkflowRequest,
    _auth: dict = Depends(require_write_access),
) -> AgentWorkflowResponse:
    flow = build_agent_orchestration_flow(
        edge_packet_store.get_packets(),
        h3_index=payload.h3_index,
    )
    if flow is None:
        detail = (
            f"Unknown h3_index: {payload.h3_index}"
            if payload.h3_index
            else "No hotspots available to orchestrate."
        )
        raise HTTPException(status_code=404, detail=detail)
    return AgentWorkflowResponse(**flow)


@app.post("/agents/orchestrate/live", response_model=AgentLiveWorkflowResponse)
def orchestrate_live_agent_flow(
    payload: AgentWorkflowRequest,
    _auth: dict = Depends(require_write_access),
) -> AgentLiveWorkflowResponse:
    flow = run_live_agent_workflow(
        edge_packet_store.get_packets(),
        h3_index=payload.h3_index,
    )
    if flow is None:
        detail = (
            f"Unknown h3_index: {payload.h3_index}"
            if payload.h3_index
            else "No hotspots available to orchestrate."
        )
        raise HTTPException(status_code=404, detail=detail)
    return AgentLiveWorkflowResponse(**flow)


@app.post("/simulate/intervention", response_model=SimulationResponse)
def simulate_intervention_endpoint(
    payload: SimulationRequest,
    _auth: dict = Depends(require_write_access),
) -> SimulationResponse:
    result = simulate_intervention(
        edge_packet_store.get_packets(),
        h3_index=payload.h3_index,
        intervention_type=payload.intervention_type,
        intensity=payload.intensity,
        budget_usd=payload.budget_usd,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Unknown h3_index: {payload.h3_index}")
    return SimulationResponse(**result)


@app.websocket("/ws/map/tiles")
async def map_tiles_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    last_seen_version = -1

    try:
        expires_at = await authorize_websocket(websocket)
        if expires_at is None:
            await websocket.close(code=1008, reason="Login required")
            return
        while True:
            if time.time() >= expires_at:
                await websocket.close(code=1008, reason="Login expired")
                return
            current_version = edge_packet_store.get_version()
            if current_version != last_seen_version:
                tiles = aggregate_packets_to_tiles(edge_packet_store.get_packets())
                await websocket.send_json(
                    MapTilesResponse(
                        tiles=tiles,
                        tile_count=len(tiles),
                    ).model_dump(mode="json")
                )
                last_seen_version = current_version
            # Waiting on receive() instead of sleeping is what notices a closed tab.
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if message["type"] == "websocket.disconnect":
                return
    except WebSocketDisconnect:
        return


@app.post("/predict/context", response_model=ContextPredictionResponse)
def predict_context(
    payload: ContextPredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> ContextPredictionResponse:
    try:
        probabilities = predict_probabilities([payload.features])[0]
        context = predict_classes([payload.features])[0]
        loaded = get_loaded_model()
    except MissingArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    smoothed_context = None
    smoothed_probabilities = None
    if payload.session_id:
        history = session_smoother_store.append(
            payload.session_id,
            probabilities,
            payload.smoothing_window,
        )
        smoothed_probabilities = smooth_probabilities(
            history,
            loaded.classes,
            payload.smoothing_window,
        )[-1]
        smoothed_context = probabilities_to_classes(
            [smoothed_probabilities],
            loaded.classes,
        )[0]

    return ContextPredictionResponse(
        window_id=payload.window_id,
        session_id=payload.session_id,
        context=context,
        smoothed_context=smoothed_context,
        probabilities=probabilities,
        smoothed_probabilities=smoothed_probabilities,
        model_version=loaded.model_version,
    )


@app.post("/predict/als", response_model=ALSPredictionResponse)
def predict_als(
    payload: ALSPredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> ALSPredictionResponse:
    try:
        score = predict_als_scores([payload.features])[0]
        loaded = get_loaded_als_model()
    except MissingAlsArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    smoothed_score = None
    smoothed_band = None
    if payload.session_id:
        history = als_scalar_store.append(payload.session_id, score, payload.smoothing_window)
        smoothed_score = float(sum(history) / len(history))
        smoothed_band = score_to_band(smoothed_score)

    return ALSPredictionResponse(
        window_id=payload.window_id,
        session_id=payload.session_id,
        als_score=score,
        smoothed_als_score=smoothed_score,
        stress_band=score_to_band(score),
        smoothed_stress_band=smoothed_band,
        model_version=loaded.model_version,
    )


@app.post("/predict/context/batch", response_model=BatchContextPredictionResponse)
def predict_context_batch(
    payload: BatchContextPredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> BatchContextPredictionResponse:
    try:
        features_list = [item.features for item in payload.items]
        probabilities = predict_probabilities(features_list)
        contexts = predict_classes(features_list)
        loaded = get_loaded_model()
    except MissingArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    predictions = [
        ContextPredictionResponse(
            window_id=item.window_id,
            context=context,
            probabilities=probability,
            model_version=loaded.model_version,
        )
        for item, context, probability in zip(
            payload.items, contexts, probabilities, strict=True
        )
    ]

    return BatchContextPredictionResponse(
        predictions=predictions,
        model_version=loaded.model_version,
    )


@app.post(
    "/predict/context/sequence",
    response_model=SequenceBatchContextPredictionResponse,
)
def predict_context_sequence(
    payload: SequenceContextPredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> SequenceBatchContextPredictionResponse:
    try:
        features_list = [item.features for item in payload.items]
        raw_probabilities = predict_probabilities(features_list)
        loaded = get_loaded_model()
        smoothed = smooth_probabilities(
            raw_probabilities,
            loaded.classes,
            payload.smoothing_window,
        )
    except MissingArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    raw_contexts = probabilities_to_classes(raw_probabilities, loaded.classes)
    smoothed_contexts = probabilities_to_classes(smoothed, loaded.classes)
    predictions = [
        SequenceContextPredictionResponse(
            window_id=item.window_id,
            context=raw_context,
            smoothed_context=smoothed_context,
            probabilities=raw_probability,
            smoothed_probabilities=smoothed_probability,
            model_version=loaded.model_version,
        )
        for item, raw_context, smoothed_context, raw_probability, smoothed_probability in zip(
            payload.items,
            raw_contexts,
            smoothed_contexts,
            raw_probabilities,
            smoothed,
            strict=True,
        )
    ]

    return SequenceBatchContextPredictionResponse(
        predictions=predictions,
        model_version=loaded.model_version,
        smoothing_window=payload.smoothing_window,
    )


@app.post("/predict/als/sequence", response_model=ALSSequencePredictionResponse)
def predict_als_sequence(
    payload: ALSSequencePredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> ALSSequencePredictionResponse:
    try:
        scores = predict_als_scores([item.features for item in payload.items])
        loaded = get_loaded_als_model()
    except MissingAlsArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    smoothed_scores: list[float] = []
    for index in range(len(scores)):
        start_index = max(0, index - payload.smoothing_window + 1)
        window = scores[start_index : index + 1]
        smoothed_scores.append(float(sum(window) / len(window)))

    predictions = [
        ALSSequencePredictionItemResponse(
            window_id=item.window_id,
            als_score=score,
            smoothed_als_score=smoothed_score,
            stress_band=score_to_band(score),
            smoothed_stress_band=score_to_band(smoothed_score),
            model_version=loaded.model_version,
        )
        for item, score, smoothed_score in zip(
            payload.items,
            scores,
            smoothed_scores,
            strict=True,
        )
    ]

    return ALSSequencePredictionResponse(
        predictions=predictions,
        model_version=loaded.model_version,
        smoothing_window=payload.smoothing_window,
    )


@app.post("/predict/als/watch/sequence", response_model=WatchALSSequencePredictionResponse)
def predict_als_from_watch_sequence(
    payload: WatchALSSequencePredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> WatchALSSequencePredictionResponse:
    try:
        derived_features = derive_als_features_from_watch_sequence(
            [item.metrics.model_dump() for item in payload.items]
        )
        scores = predict_als_scores(derived_features)
        loaded = get_loaded_als_model()
    except MissingAlsArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    smoothed_scores: list[float] = []
    for index in range(len(scores)):
        start_index = max(0, index - payload.smoothing_window + 1)
        window = scores[start_index : index + 1]
        smoothed_scores.append(float(sum(window) / len(window)))

    predictions = [
        WatchALSSequencePredictionItemResponse(
            timestamp=item.timestamp,
            als_score=score,
            smoothed_als_score=smoothed_score,
            stress_band=score_to_band(score),
            smoothed_stress_band=score_to_band(smoothed_score),
            derived_features=feature_row,
        )
        for item, score, smoothed_score, feature_row in zip(
            payload.items,
            scores,
            smoothed_scores,
            derived_features,
            strict=True,
        )
    ]

    return WatchALSSequencePredictionResponse(
        user_id=payload.user_id,
        predictions=predictions,
        model_version=loaded.model_version,
        smoothing_window=payload.smoothing_window,
        derivation_mode="heuristic_watch_metrics_v1",
    )


@app.post(
    "/predict/als/watch/privacy-packets",
    response_model=WatchPrivacyPacketSequenceResponse,
)
def predict_privacy_packets_from_watch_sequence(
    payload: WatchALSSequencePredictionRequest,
    _auth: dict = Depends(require_write_access),
) -> WatchPrivacyPacketSequenceResponse:
    try:
        derived_features = derive_als_features_from_watch_sequence(
            [item.metrics.model_dump() for item in payload.items]
        )
        scores = predict_als_scores(derived_features)
        loaded = get_loaded_als_model()
    except MissingAlsArtifactsError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    packets = [
        WatchPrivacyPacketItemResponse.model_validate(
            build_privacy_packet(
                user_id=payload.user_id,
                timestamp=item.timestamp.isoformat().replace("+00:00", "Z"),
                lat=item.location.lat,
                lng=item.location.lng,
                als_score=score,
                metrics=item.metrics.model_dump(),
            )
        )
        for item, score in zip(payload.items, scores, strict=True)
    ]

    return WatchPrivacyPacketSequenceResponse(
        user_id=payload.user_id,
        packets=packets,
        model_version=loaded.model_version,
        h3_resolution=9,
        derivation_mode="privacy_packet_v1",
    )
