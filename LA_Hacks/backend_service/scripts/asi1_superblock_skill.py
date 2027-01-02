from datetime import datetime
from uuid import uuid4
import os
import requests

from api_auth import auth_headers

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
   ChatAcknowledgement,
   ChatMessage,
   EndSessionContent,
   StartSessionContent,
   TextContent,
   chat_protocol_spec,
)

# Prefer AGENT_SEED from the environment. Using a fixed default makes the
# agent private key reproducible — override before any public Agentverse deploy.
SEED = os.getenv("AGENT_SEED")
if not SEED:
    raise SystemExit("Set AGENT_SEED in the environment before starting the skill agent")
PORT = int(os.getenv("AGENT_PORT", "8003"))
AGENT_ENDPOINT = os.getenv("AGENT_ENDPOINT", "").strip()
if not AGENT_ENDPOINT:
    raise SystemExit("Set AGENT_ENDPOINT (public HTTPS /submit URL) before starting the skill agent")

agent = Agent(
    name="superblock-city-planner",
    seed=SEED,
    port=PORT,
    endpoint=[AGENT_ENDPOINT],
)

# Initialize the chat protocol with the standard chat spec
chat_proto = Protocol(spec=chat_protocol_spec)

# Utility function to wrap plain text into a ChatMessage
def create_text_chat(text: str) -> ChatMessage:
    content = [TextContent(type="text", text=text)]
    return ChatMessage(
        timestamp=datetime.utcnow(),
        msg_id=uuid4(),
        content=content,
    )

BACKEND_UNAVAILABLE = (
    "I can't reach the Superblock backend right now, so I have no current heat or stress "
    "data to report. Please try again later."
)

def query_backend_orchestration() -> str:
    """Queries the FastAPI backend to get the latest city intervention plan."""
    try:
        # Calls the backend to orchestrate the AI agents (diagnosis -> simulation -> planning)
        response = requests.post(
            "http://127.0.0.1:8000/agents/orchestrate/internal",
            json={},
            headers=auth_headers(),
            timeout=30,
        )
        if response.status_code == 404:
            return "There are no stress hotspots to report: the backend holds no sensor data yet."
        response.raise_for_status()
        data = response.json()
        summary = data["narrative_summary"]
        ranked = data["ranked_plan"]["ranked_interventions"]
    except (requests.RequestException, ValueError, KeyError) as e:
        print(f"Backend orchestration failed: {e}")
        return BACKEND_UNAVAILABLE

    lines = [summary["executive_summary"], summary["next_steps"]]
    if ranked:
        top = ranked[0]
        lines.insert(1, f"Estimated cost: ${top['implementation_cost']:,.0f}. {top['description']}")
    return "\n\n".join(lines)

# Handle incoming chat messages
@chat_proto.on_message(ChatMessage)
async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
   ctx.logger.info(f"Received message from {sender}")
   
   # Always send back an acknowledgement when a message is received
   await ctx.send(sender, ChatAcknowledgement(timestamp=datetime.utcnow(), acknowledged_msg_id=msg.msg_id))

   # Process each content item inside the chat message
   for item in msg.content:
       if isinstance(item, StartSessionContent):
           ctx.logger.info(f"Session started with {sender}")
           welcome_msg = create_text_chat("Hello! I am the Superblock Climate Resilience Agent. I analyze Urban Heat Islands and energy grid hotspots. How can I help you cooling the city today?")
           await ctx.send(sender, welcome_msg)
      
       elif isinstance(item, TextContent):
           ctx.logger.info(f"Text message from {sender}: {item.text}")
           
           # Triggers for Climate narrative
           triggers = ["analyze", "hotspot", "stress", "city", "heat", "climate", "energy", "grid"]
           if any(t in item.text.lower() for t in triggers):
               ctx.logger.info("Triggering Superblock Climate Engine orchestration...")
               result_narrative = query_backend_orchestration()
               response_message = create_text_chat(result_narrative)
           else:
               response_message = create_text_chat("I am the Superblock Climate Resilience Agent. Ask me to 'analyze current heat islands' to run the diagnostic engine.")
               
           await ctx.send(sender, response_message)

       elif isinstance(item, EndSessionContent):
           ctx.logger.info(f"Session ended with {sender}")
       else:
           ctx.logger.info(f"Received unexpected content type from {sender}")

# Handle acknowledgements for messages this agent has sent out
@chat_proto.on_message(ChatAcknowledgement)
async def handle_acknowledgement(ctx: Context, sender: str, msg: ChatAcknowledgement):
   ctx.logger.info(f"Received acknowledgement from {sender} for message {msg.acknowledged_msg_id}")

# Include the chat protocol and publish the manifest to Agentverse
agent.include(chat_proto, publish_manifest=True)

if __name__ == "__main__": 
    print("="*60)
    print("Starting Superblock ASI:One Skill Agent")
    print(f"Agent Address: {agent.address}")
    print("="*60)
    print("Register this address on Agentverse: https://agentverse.ai/")
    agent.run()
