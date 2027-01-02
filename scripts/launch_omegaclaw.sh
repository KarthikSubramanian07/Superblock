#!/bin/bash
# OmegaClaw IRC Launch Script for Superblock Demo
# Needs ASI_ONE_API_KEY in the environment (see LA_Hacks/backend_service/.env.local.example).
set -euo pipefail
: "${ASI_ONE_API_KEY:?Set ASI_ONE_API_KEY first (get a key at https://asi1.ai)}"
# Passed by name so the key never shows up in the docker command line.
export APIKEY="$ASI_ONE_API_KEY"

docker rm -f omegaclaw 2>/dev/null || true
docker run -d \
  --name omegaclaw \
  -e commchannel=irc \
  -e IRC_channel="##superblock-demo-2026" \
  -e IRC_server=irc.quakenet.org \
  -e IRC_port=6667 \
  -e IRC_user=superblock-bot \
  -e provider=ASIOne \
  -e LLM=asi1-ultra \
  -e APIKEY \
  -v omegaclaw-memory:/memory \
  singularitynet/omegaclaw:hackathon2604
echo "OmegaClaw launched!"
