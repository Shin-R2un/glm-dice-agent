#!/bin/bash
# Start GLM Dice Agent with ZAI API key from Clawdbot auth

cd "$(dirname "$0")"

# Load ZAI API key from Clawdbot auth-profiles
export ZAI_API_KEY=$(jq -r '.profiles["zai:default"].key' ~/.clawdbot/agents/main/agent/auth-profiles.json)

if [ -z "$ZAI_API_KEY" ] || [ "$ZAI_API_KEY" = "null" ]; then
    echo "Error: ZAI API key not found in Clawdbot auth-profiles"
    exit 1
fi

exec .venv/bin/python agent.py "$@"
