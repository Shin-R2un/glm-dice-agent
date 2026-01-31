# GLM Dice Agent 🎲

A2A-compatible dice rolling agent with async task support. Built for testing [proofscan](https://github.com/proofofprotocol/proofscan)'s A2A task commands.

## Features

- **Instant Roll**: `roll d20`, `roll 2d6` — immediate response
- **Continuous Roll (Task)**: `continuous d20 x5` — background task with 5s intervals
- **Task Management**: Full support for `tasks/list`, `tasks/get`, `tasks/cancel`

## Quick Start

```bash
# Install dependencies
uv venv && uv pip install a2a-sdk httpx uvicorn

# Set API key (optional, for LLM chat)
export ZAI_API_KEY=your-key

# Run
./start.sh
# or: python agent.py
```

Agent runs at `http://localhost:9998`

## Usage with pfscan

```bash
# Register the agent
pfs agent add glm-dice http://localhost:9998 --allow-local

# Roll dice (in psh shell)
pfs shell
> cd glm-dice
> send roll a d20
🎲 d20 → **15**

# Start async task
> send continuous d6 x3
🎲 Started continuous 1d6 roll (3 times, 5s interval)
📋 Task ID: `dice-abc123`

# Monitor task
> task ls
ID        Status   Messages
---------------------------
dice-abc  working  2

> task get dice-abc123
# Shows rolling progress...

> task cancel dice-abc123
# Stops the continuous roll
```

## API

### Agent Card
```
GET /.well-known/agent-card.json
```

### Message Send
```json
POST /
{
  "jsonrpc": "2.0",
  "method": "message/send",
  "params": {
    "message": {
      "role": "user",
      "messageId": "msg-001",
      "parts": [{"type": "text", "text": "roll d20"}]
    }
  }
}
```

### Task Methods
- `tasks/list` — List all tasks
- `tasks/get` — Get task details with message history
- `tasks/cancel` — Cancel a running task

## License

MIT
