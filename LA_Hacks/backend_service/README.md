# SuperBlock: A Decentralized Urban Nervous System

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

> **"Sustain the Spark" Winner Pitch**: SuperBlock transforms human physiological stress into a real-time diagnostic engine for **Urban Heat Island (UHI) mitigation**, energy grid optimization, and planetary cooling.

---

## 🌍 The Vision: Sentient Cities for a Cooling Planet

Our planet's future hangs in the balance, and one bold idea can tip the scales. SuperBlock treats human stress as a "Ground Truth" sensor for climate failure. By using decentralized, NPU-accelerated biometrics, we identify "Red Zones"—areas where the Urban Heat Island effect is causing biological damage—and automate the deployment of cooling infrastructure to save energy and lives.

---

## 🏆 Prize Track Optimizations

### 1. Sustain the Spark (Climate Resilience)
*   **The Problem**: Satellites measure air temperature; SuperBlock measures **Human Thermal Stress**.
*   **The Solution**: We identify hotspots where climate-driven heat is most intense and simulate nature-based interventions (Vertical Gardens, Shade Canopies).
*   **The Impact**: Every 1°C reduction in a "Red Zone" results in a massive decrease in building HVAC energy demand, optimizing the city's energy grid and cutting carbon emissions.

### 2. ZETIC (On-Device AI) — 1st Place Contender
*   **Model**: Our **ALS (Adjusted Life Stress)** model is exported for **ZETIC Melange**, whose dashboard reported **0.00ms latency** on iPhone 16 Pro / Galaxy S25. This repository has no phone app; `scripts/zetic_mac_edge_node.py` stands in for the device and runs the model on the CPU.
*   **Privacy**: By default the script scores locally and sends a stress score, movement type, noise level, time, map cell and user id. Raw heart rate and temperature stay on the machine. With `--cloud-inference` they are sent to the ZETIC REST API.
*   **Packet label**: `inference_engine` says where the score was computed (`onnxruntime_cpu` or `ZETIC_Melange_REST`). It is set by the sender and proves nothing by itself.

### 3. Fetch.ai (Agentverse & ASI:One)
*   **6-Agent Orchestration**: A sophisticated workflow discoverable via the **Fetch.ai Almanac**:
    1.  **Ingestion Agent**: Validates Proof-of-Human packets.
    2.  **Mapping Agent**: Aggregates 3D urban twins.
    3.  **Diagnosis Agent**: Infers climate failure modes (Heat vs. Acoustic).
    4.  **Simulation Agent**: Runs "What-If" scenarios for cooling.
    5.  **Planner Agent**: Ranks interventions by **Biological Relief Coefficient**.
    6.  **Narrator Agent**: Translates complex data into human narratives for city planners.
*   **ASI:One Compatibility**: Fully compatible with the ASI:One Chat Protocol. Ask: *"What's the best $10k fix for the red zone in DTLA?"*

### 4. World ID (Proof of Human)
*   **Sybil Resistance**: In a decentralized sensor network, "Bots" could fake stress data to manipulate city budgets.
*   **Humanity Verification**: Outside demo mode every packet needs a **World ID** proof. Uniqueness is not enforced yet: the backend uses a staging app and does not remember used proofs.
*   **Narrative**: "One Person, One Vote, One Signal."

### 5. Auth0 (AI Agent Security)
*   **Secure Orchestration**: Outside demo mode, every route that returns health or location data and every write route needs an **Auth0** access token. The dashboard logs in with Auth0 when its `VITE_AUTH0_*` settings are filled in. See [SECURITY.md](../../SECURITY.md).

---

## 🛠️ Technical Workflow

This is the intended product flow. In this repository steps 1 to 3 are simulated with synthetic watch data.

1.  **Edge Sensing**: Apple Watch collects signals (HRV, Temp, Noise, Motion).
2.  **NPU Inference**: **ZETIC Melange** converts signals into a privacy-safe **ALS Score** locally.
3.  **Verification**: **World ID** attaches a Proof-of-Humanity signature.
4.  **Ingestion**: Anonymized packets are sent to the **Agentverse** via protected endpoints.
5.  **Diagnosis**: The **Diagnosis Agent** identifies the UHI (Urban Heat Island) signature.
6.  **Simulation**: The **Simulation Agent** tests interventions (e.g., Cool Pavement).
7.  **3D Dashboard**: Real-time rendering of the city's "Biological Health" using Deck.gl and Mapbox.

---

## 🚀 Getting Started

### Backend & Agents
```bash
cd LA_Hacks/backend_service
pip install -r requirements.txt
cp .env.local.example .env.local         # Set DEMO_MODE=true for a local demo; keys are optional there
uvicorn app.main:app --reload            # Start the Climate Intelligence Engine
```

The ASI:One chat agent is optional. It needs the backend running, `AGENT_SEED` (your own random phrase)
and `AGENT_ENDPOINT` (a public HTTPS `/submit` URL):
```bash
python3 scripts/asi1_superblock_skill.py
```

Run the tests with `pip install pytest && DEMO_MODE=true python -m pytest tests living_city_mock_data`.

### Edge Simulator (ZETIC Proof)
```bash
# Scores synthetic watch data locally and sends the results to the backend
python3 scripts/zetic_mac_edge_node.py
```

### UI Dashboard
```bash
cd superblock-ui
npm install
npm run dev
```

---

## 📈 Performance Benchmarks

Figures from the hackathon; this repository has no script that reproduces the NPU numbers.

*   **NPU Latency**: 0.02ms (via Zetic Melange)
*   **CPU Latency**: 2.74ms
*   **Efficiency Gain**: **137x** performance boost on the edge.
*   **Privacy**: No raw heart rate or temperature in the packets; see the ZETIC section for what is sent.

---

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)
