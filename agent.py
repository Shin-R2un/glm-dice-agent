"""
GLM-powered Dice Agent - A2A compatible with manual Task management
For testing pfscan task commands!
"""
import os
import json
import random
import asyncio
import uuid
from datetime import datetime
from starlette.responses import JSONResponse, StreamingResponse
from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types import (
    AgentCapabilities, AgentCard, AgentSkill, Task, TaskState, TaskStatus,
    Message, Part, TextPart, Role
)
from a2a.utils import new_agent_text_message
import uvicorn

# Global state
_task_store: InMemoryTaskStore | None = None
_active_tasks: dict[str, asyncio.Task] = {}  # task_id -> asyncio.Task


def roll_dice(sides: int = 6, count: int = 1) -> list[int]:
    return [random.randint(1, sides) for _ in range(count)]


def parse_dice_request(text: str) -> tuple | None:
    """Parse dice notation: 'd20', '3d6', 'd20 c5', 'd20 c5 i3'
    
    Returns:
        (count, sides) for immediate rolls
        (count, sides, times, interval) for task-based rolls
    """
    import re
    text_lower = text.lower()
    
    # Parse dice notation: (count)d(sides)
    dice_match = re.search(r'(\d+)?d\s*(\d+)', text_lower)
    if not dice_match:
        return None
    
    count = int(dice_match.group(1)) if dice_match.group(1) else 1
    sides = int(dice_match.group(2))
    
    # Parse count (c): 'c5' = 5 times
    count_match = re.search(r'c(\d+)', text_lower)
    times = int(count_match.group(1)) if count_match else 1
    
    # Parse interval (i): 'i3' = 3 seconds
    interval_match = re.search(r'i(\d+)', text_lower)
    interval = int(interval_match.group(1)) if interval_match else None
    
    # If interval specified, return task parameters
    if interval:
        return (count, sides, times, interval)
    
    # If times > 1 but no interval, do all rolls immediately
    if times > 1:
        results = []
        for _ in range(times):
            results.extend(roll_dice(sides, count))
        # Return as immediate roll with all results
        return (count * times, sides)
    
    # Single roll
    return (count, sides)


async def continuous_roll_worker(task_id: str, count: int, sides: int, times: int, interval: int):
    """Background worker for continuous dice rolling"""
    global _task_store
    
    task = await _task_store.get(task_id)
    if not task:
        return
    
    results_log = []
    
    for i in range(times):
        # Check if task was canceled
        current_task = await _task_store.get(task_id)
        if current_task and current_task.status.state == TaskState.canceled:
            current_task.history.append(
                Message(
                    role=Role.agent,
                    parts=[TextPart(text=f"❌ Cancelled after {i} rolls. Results: {results_log}")],
                    messageId=str(uuid.uuid4()),
                )
            )
            await _task_store.save(current_task)
            return
        
        # Wait (except for first roll)
        if i > 0:
            await asyncio.sleep(interval)
        
        # Roll!
        results = roll_dice(sides, count)
        total = sum(results) if count > 1 else results[0]
        results_log.append(total)
        
        timestamp = datetime.now().strftime("%H:%M:%S")
        msg = f"[{timestamp}] Roll #{i+1}/{times}: 🎲 {count}d{sides} → **{total}**"
        
        # Update task
        current_task = await _task_store.get(task_id)
        if current_task:
            current_task.history.append(
                Message(
                    role=Role.agent,
                    parts=[TextPart(text=msg)],
                    messageId=str(uuid.uuid4()),
                )
            )
            await _task_store.save(current_task)
    
    # Complete
    current_task = await _task_store.get(task_id)
    if current_task:
        avg = sum(results_log) / len(results_log)
        summary = f"📊 Done! {times} rolls. Results: {results_log}, Avg: {avg:.1f}"
        current_task.status = TaskStatus(state=TaskState.completed)
        current_task.history.append(
            Message(
                role=Role.agent,
                parts=[TextPart(text=summary)],
                messageId=str(uuid.uuid4()),
            )
        )
        await _task_store.save(current_task)
    
    # Cleanup
    if task_id in _active_tasks:
        del _active_tasks[task_id]


class DiceAgentExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        user_input = context.get_user_input()

        # Parse dice request
        dice = parse_dice_request(user_input)
        
        # Get context_id for response (ensures request/response share same session)
        ctx_id = context.context_id
        
        # Task-based roll: has interval (4-tuple)
        if dice and len(dice) == 4:
            count, sides, times, interval = dice
            task_id = f"dice-{uuid.uuid4().hex[:8]}"
            
            # Create and store task
            task = Task(
                id=task_id,
                contextId=ctx_id,  # Use the request's context_id
                status=TaskStatus(state=TaskState.working),
                history=[
                    Message(
                        role=Role.user,
                        parts=[TextPart(text=user_input)],
                        messageId=str(uuid.uuid4()),
                    )
                ],
            )
            await _task_store.save(task)
            
            # Start background worker
            worker = asyncio.create_task(continuous_roll_worker(task_id, count, sides, times, interval))
            _active_tasks[task_id] = worker
            
            response = f"🎲 Started {count}d{sides} roll ({times} times, {interval}s interval)\n📋 Task ID: `{task_id}`\n\nUse `pfs task show glm-dice {task_id}` to check progress!"
            await event_queue.enqueue_event(new_agent_text_message(response, context_id=ctx_id))
            return

        # Immediate roll (single or multiple at once)
        if dice and len(dice) == 2:
            count, sides = dice
            results = roll_dice(sides, count)
            total = sum(results)
            if count == 1:
                response = f"🎲 d{sides} → **{results[0]}**"
            else:
                response = f"🎲 {count}d{sides} → {results} (total: **{total}**)"
            await event_queue.enqueue_event(new_agent_text_message(response, context_id=ctx_id))
            return

        # No dice request
        response = "🎲 Tell me what to roll! Examples: 'roll d20', 'roll d20 c5', 'roll d20 c5 i3'"
        await event_queue.enqueue_event(new_agent_text_message(response, context_id=ctx_id))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        pass


def _sse_event(request_id, data: dict) -> str:
    """Wrap SSE data in JSON-RPC result envelope"""
    envelope = {"jsonrpc": "2.0", "id": request_id, "result": data}
    return f"data: {json.dumps(envelope)}\n\n"


async def sse_generator(user_input: str, request_id=1) -> str:
    """Generate SSE events for dice rolling (JSON-RPC wrapped)"""
    task_id = f"dice-{uuid.uuid4().hex[:8]}"
    
    # Send initial working status
    yield _sse_event(request_id, {'type':'status','taskId':task_id,'status':'working'})
    
    # Parse dice request
    dice = parse_dice_request(user_input)
    
    # Task-based roll: has interval (4-tuple)
    if dice and len(dice) == 4:
        count, sides, times, interval = dice
        
        for i in range(times):
            # Wait (except for first roll)
            if i > 0:
                await asyncio.sleep(interval)
            
            # Roll!
            results = roll_dice(sides, count)
            total = sum(results) if count > 1 else results[0]
            
            timestamp = datetime.now().strftime("%H:%M:%S")
            msg = f"[{timestamp}] Roll #{i+1}/{times}: 🎲 {'%dd%d' % (count, sides)} → {total}"
            
            # Send status update with message
            yield _sse_event(request_id, {
                'type': 'status',
                'taskId': task_id,
                'status': 'working',
                'message': {'role': 'assistant', 'parts': [{'text': msg}]}
            })
        
        # Send completed status
        yield _sse_event(request_id, {'type':'status','taskId':task_id,'status':'completed','final':True})
        return
    
    # Immediate roll (single or multiple at once)
    if dice and len(dice) == 2:
        count, sides = dice
        results = roll_dice(sides, count)
        total = sum(results)
        if count == 1:
            msg = f"🎲 d{sides} → {results[0]}"
        else:
            msg = f"🎲 {count}d{sides} → {results} (total: {total})"
        
        # Send status with message
        yield _sse_event(request_id, {
            'type': 'status',
            'taskId': task_id,
            'status': 'completed',
            'message': {'role': 'assistant', 'parts': [{'text': msg}]},
            'final': True
        })
        return
    
    # No dice request
    msg = "🎲 Tell me what to roll! Examples: 'roll d20', 'roll d20 c5', 'roll d20 c5 i3'"
    
    # Send status with message
    yield _sse_event(request_id, {
        'type': 'status',
        'taskId': task_id,
        'status': 'completed',
        'message': {'role': 'assistant', 'parts': [{'text': msg}]},
        'final': True
    })


async def handle_jsonrpc(body: dict) -> dict | None:
    """Handle custom JSON-RPC methods"""
    method = body.get("method", "")
    request_id = body.get("id", 1)
    params = body.get("params", {})
    
    if method == "tasks/list":
        return await handle_tasks_list(request_id, params)
    elif method == "tasks/get":
        return await handle_tasks_get(request_id, params)
    elif method == "tasks/cancel":
        return await handle_tasks_cancel(request_id, params)
    
    return None  # Let SDK handle it


async def handle_tasks_list(request_id, params) -> dict:
    """Handle tasks/list"""
    if _task_store is None:
        return {"jsonrpc": "2.0", "id": request_id, 
                "error": {"code": -32603, "message": "Task store not initialized"}}
    
    all_tasks = list(_task_store.tasks.values())
    
    task_dicts = []
    for task in all_tasks:
        task_dict = {
            "id": task.id,
            "status": task.status.state.value if hasattr(task.status.state, 'value') else str(task.status.state),
        }
        task_dicts.append(task_dict)
    
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "tasks": task_dicts,
            "nextPageToken": "",
            "pageSize": len(task_dicts),
            "totalSize": len(task_dicts),
        }
    }


async def handle_tasks_get(request_id, params) -> dict:
    """Handle tasks/get"""
    task_id = params.get("id") or params.get("name", "").replace("tasks/", "")
    
    if not task_id:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32602, "message": "Missing task id"}}
    
    task = await _task_store.get(task_id)
    if not task:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32001, "message": f"Task {task_id} not found"}}
    
    # Convert to dict
    history = []
    for msg in task.history:
        parts = []
        for part in msg.parts:
            # Part is a container, actual content is in part.root
            actual_part = part.root if hasattr(part, 'root') else part
            if hasattr(actual_part, 'text'):
                parts.append({"kind": "text", "text": actual_part.text})
        history.append({
            "role": msg.role.value if hasattr(msg.role, 'value') else str(msg.role),
            "parts": parts,
        })
    
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "id": task.id,
            "status": {
                "state": task.status.state.value if hasattr(task.status.state, 'value') else str(task.status.state),
            },
            "history": history,
        }
    }


async def handle_tasks_cancel(request_id, params) -> dict:
    """Handle tasks/cancel"""
    task_id = params.get("id") or params.get("name", "").replace("tasks/", "")
    
    if not task_id:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32602, "message": "Missing task id"}}
    
    task = await _task_store.get(task_id)
    if not task:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32001, "message": f"Task {task_id} not found"}}
    
    # Cancel the task
    task.status = TaskStatus(state=TaskState.canceled)
    await _task_store.save(task)
    
    # Cancel the worker if running
    if task_id in _active_tasks:
        _active_tasks[task_id].cancel()
        del _active_tasks[task_id]
    
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "id": task.id,
            "status": {"state": "canceled"},
        }
    }


class CustomMiddleware:
    """Middleware to intercept custom methods and SSE streaming"""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST":
            # Check for SSE stream endpoint
            if scope["path"] == "/message/stream":
                message = await receive()
                if message["type"] == "http.request":
                    body = message.get("body", b"")
                    try:
                        data = json.loads(body)
                        request_id = data.get("id", 1)
                        params = data.get("params", {})
                        user_message = params.get("message", {})
                        parts = user_message.get("parts", [])
                        if parts:
                            user_input = parts[0].get("text", "")
                        else:
                            user_input = ""
                        
                        response = StreamingResponse(
                            sse_generator(user_input, request_id=request_id),
                            media_type="text/event-stream"
                        )
                        await response(scope, receive, send)
                        return
                    except Exception as e:
                        # Return error response
                        error_response = JSONResponse({
                            "jsonrpc": "2.0",
                            "id": data.get("id", 1) if data else 1,
                            "error": {"code": -32603, "message": str(e)}
                        })
                        await error_response(scope, receive, send)
                        return

            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                
                try:
                    data = json.loads(body)
                    result = await handle_jsonrpc(data)
                    if result:
                        response = JSONResponse(result)
                        await response(scope, receive, send)
                        return
                except:
                    pass
                
                # Pass through to SDK
                body_sent = False
                async def new_receive():
                    nonlocal body_sent
                    if not body_sent:
                        body_sent = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()
                
                await self.app(scope, new_receive, send)
                return
        
        await self.app(scope, receive, send)


def main():
    global _task_store
    
    skills = [
        AgentSkill(
            id="dice_roll",
            name="Roll Dice",
            description="Roll dice instantly (d4, d6, d8, d10, d12, d20, d100)",
            tags=["dice", "random"],
            examples=["roll d20", "roll 2d6"],
        ),
        AgentSkill(
            id="continuous_roll",
            name="Continuous Roll (Task)",
            description="Start a background task that rolls dice at specified intervals",
            tags=["dice", "task", "async"],
            examples=["roll d20 c5 i3", "roll 3d6 c10 i2"],
        ),
    ]

    agent_card = AgentCard(
        name="GLM Dice Agent",
        description="Dice rolling with async task support for testing pfs task commands!",
        url="http://localhost:9998/",
        version="1.3.0",
        default_input_modes=["text"],
        default_output_modes=["text"],
        capabilities=AgentCapabilities(
            streaming=True,
            state_transition_history=True,
        ),
        skills=skills,
    )

    _task_store = InMemoryTaskStore()

    handler = DefaultRequestHandler(
        agent_executor=DiceAgentExecutor(),
        task_store=_task_store,
    )

    a2a_server = A2AStarletteApplication(
        agent_card=agent_card,
        http_handler=handler,
    )
    
    a2a_app = a2a_server.build()
    app = CustomMiddleware(a2a_app)

    print("🎲 GLM Dice Agent v1.3.0")
    print("   http://localhost:9998")
    print("   Skills: dice_roll, continuous_roll")
    print("")
    print("   Test with: 'roll d20 c5 i3'")
    print("   Then: pfs task ls glm-dice")
    uvicorn.run(app, host="0.0.0.0", port=9998)

if __name__ == "__main__":
    main()
