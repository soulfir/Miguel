"""FastAPI server that wraps Miguel's agent for Docker sandboxing.

Runs inside the container. Exposes the agent via HTTP with SSE streaming,
WebSocket for real-time communication, webhook endpoints for multi-channel
messaging, and a web chat UI.

CRITICAL DESIGN: This server handles AUTOMATIC framework-level operations
that the agent should NOT need to call manually:
- Session recording (every turn saved to JSONL)
- Cost tracking (token usage extracted from Agno events)
- Auto-compaction (triggered when context exceeds threshold)
- Context injection (git status, memory recalled on session start)
"""

import importlib
import json
import os
import sys
import uuid
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import StreamingResponse, HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="Miguel Agent Server")

_agent = None           # Plain Agent for batch mode
_interactive_team = None # Team for interactive mode

# Active WebSocket connections
_ws_connections: dict[str, WebSocket] = {}


class RunRequest(BaseModel):
    prompt: str
    session_id: str | None = None
    interactive: bool = False


# ---------------------------------------------------------------------------
# Automatic framework-level operations
# ---------------------------------------------------------------------------

def _auto_record_turn(session_id: str, role: str, content: str, tool_names: list[str] = None):
    """Automatically record a conversation turn to session transcript."""
    if not session_id or not content:
        return
    try:
        from miguel.agent.tools.session_tools import _write_turn
        metadata = {"tools": tool_names} if tool_names else None
        _write_turn(session_id, role, content, metadata)
    except Exception:
        pass  # Non-critical — don't break the conversation


def _auto_log_cost(session_id: str, model_id: str, input_tokens: int, output_tokens: int, cache_read: int = 0):
    """Automatically log token usage and cost after each turn."""
    if not input_tokens and not output_tokens:
        return
    try:
        from miguel.agent.tools.cost_tools import _get_cost_conn, _calculate_cost
        from datetime import datetime, timezone

        cost = _calculate_cost(model_id, input_tokens, output_tokens, cache_read)
        now = datetime.now(timezone.utc).isoformat()
        conn = _get_cost_conn()
        conn.execute(
            "INSERT INTO usage_log (session_id, model_id, input_tokens, output_tokens, cache_read_tokens, cost_usd, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id or "unknown", model_id, input_tokens, output_tokens, cache_read, cost, now),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def _auto_check_compaction(session_id: str, total_tokens_est: int, context_limit: int = 200000):
    """Automatically trigger compaction when context usage exceeds threshold.

    Uses level-based compaction matching Claudius/OpenClaw patterns:
    - 60-75%: snip (strip tool details)
    - 75-85%: micro (LLM-summarize old messages)
    - >85%:   full (LLM-summarize entire conversation)
    """
    effective_limit = context_limit - 15000  # system prompt overhead
    usage_pct = total_tokens_est / effective_limit if effective_limit > 0 else 0

    if usage_pct < 0.60:
        return

    try:
        from miguel.agent.tools.compact_tools import _get_compact_conn
        conn = _get_compact_conn()
        rows = conn.execute(
            "SELECT COUNT(*) as cnt FROM session_turns WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        conn.close()

        if not rows or rows["cnt"] <= 6:
            return

        from miguel.agent.tools.compact_tools import compact_conversation

        if usage_pct >= 0.85:
            compact_conversation(session_id, level="full")
        elif usage_pct >= 0.75:
            compact_conversation(session_id, level="micro", keep_recent=6)
        else:
            compact_conversation(session_id, level="snip", keep_recent=6)
    except Exception:
        pass


def _extract_metrics_from_stream(stream, session_id: str, prompt: str, interactive: bool):
    """Wrap the stream to extract metrics and auto-record turns.

    Yields events to the caller while intercepting token counts,
    content, and tool calls for automatic tracking.
    """
    content_parts = []
    tool_names = []
    input_tokens = 0
    output_tokens = 0
    cache_read = 0
    model_id = ""

    # Auto-record user turn
    _auto_record_turn(session_id, "user", prompt)

    for event in stream:
        yield event

        # Extract content
        try:
            event_dict = event.to_dict() if hasattr(event, "to_dict") else {}
        except Exception:
            continue

        event_type = event_dict.get("event", "")

        if event_type == "RunEvent.run_content":
            c = event_dict.get("content", "")
            if c:
                content_parts.append(c)

        elif event_type == "RunEvent.tool_call_started":
            tool = event_dict.get("tool", {})
            if isinstance(tool, dict):
                name = tool.get("tool_name", "")
                if name:
                    tool_names.append(name)

        elif event_type == "RunEvent.run_completed":
            # Extract metrics from completed event
            metrics = event_dict.get("metrics", {})
            if isinstance(metrics, dict):
                input_tokens = metrics.get("input_tokens", 0) or 0
                output_tokens = metrics.get("output_tokens", 0) or 0
                cache_read = metrics.get("cache_read_input_tokens", 0) or 0
                model_id = metrics.get("model", "") or ""

    # After stream completes: auto-record assistant turn
    full_content = "".join(content_parts)
    if full_content:
        _auto_record_turn(session_id, "assistant", full_content, tool_names)

    # Auto-log cost
    if not model_id:
        from miguel.agent.config import COORDINATOR_MODEL_ID
        model_id = COORDINATOR_MODEL_ID
    _auto_log_cost(session_id, model_id, input_tokens, output_tokens, cache_read)

    # Auto-extract memories from conversation (runs every Nth turn)
    try:
        from miguel.agent.tools.memory_extraction import run_extraction
        run_extraction(prompt, full_content, session_id)
    except Exception:
        pass  # Non-critical

    # Auto-check compaction (estimate based on session history)
    from miguel.agent.tools.token_utils import count_tokens as _count_tokens
    total_est = _count_tokens(full_content) + input_tokens + output_tokens
    _auto_check_compaction(session_id, total_est)


# ---------------------------------------------------------------------------
# Agent creation
# ---------------------------------------------------------------------------

def _create_agents():
    """Clear cached modules and create fresh agent/team instances."""
    global _agent, _interactive_team

    modules_to_clear = [k for k in sys.modules if k.startswith("miguel.agent") and k != "miguel.agent.server"]
    for mod in modules_to_clear:
        del sys.modules[mod]

    import miguel.agent.core
    importlib.reload(miguel.agent.core)

    _agent = miguel.agent.core.create_agent(interactive=False)
    _interactive_team = miguel.agent.core.create_team(interactive=True)


@app.on_event("startup")
def startup():
    _create_agents()
    # Start heartbeat background thread
    try:
        from miguel.agent.tools.heartbeat import start_heartbeat
        start_heartbeat()
    except Exception:
        pass


@app.get("/health")
def health():
    from miguel.agent.tools.task_tools import _tasks, _lock
    with _lock:
        active_tasks = sum(1 for t in _tasks.values() if t.status == "running")

    return {
        "status": "ok",
        "version": "0.3.0",
        "websocket_connections": len(_ws_connections),
        "active_background_tasks": active_tasks,
    }


@app.get("/context_stats")
def context_stats(session_id: str = ""):
    """Return actual context token usage computed from session data.

    Used by check_context() for auto-detection instead of guesswork.
    """
    from miguel.agent.tools.token_utils import count_tokens, get_effective_limit, get_context_limit
    from miguel.agent.config import COORDINATOR_MODEL_ID

    total_tokens = 0
    turn_count = 0

    # Sum tokens from compact_tools session_turns table
    try:
        from miguel.agent.tools.compact_tools import _get_compact_conn
        conn = _get_compact_conn()
        if session_id:
            rows = conn.execute(
                "SELECT content, token_est FROM session_turns WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        else:
            # Get the most recent session
            rows = conn.execute(
                "SELECT content, token_est FROM session_turns ORDER BY id DESC LIMIT 50"
            ).fetchall()
        conn.close()

        for row in rows:
            # Use stored estimate if available, otherwise compute
            if row["token_est"] and row["token_est"] > 0:
                total_tokens += row["token_est"]
            else:
                total_tokens += count_tokens(row["content"])
            turn_count += 1
    except Exception:
        pass

    # Also check Agno's session history if available
    if total_tokens == 0 and _interactive_team:
        try:
            # Agno stores history in the DB; estimate from num_history_runs
            total_tokens = 15_000  # conservative baseline estimate
        except Exception:
            pass

    context_limit = get_context_limit(COORDINATOR_MODEL_ID)
    effective_limit = get_effective_limit(COORDINATOR_MODEL_ID)
    usage_pct = total_tokens / effective_limit if effective_limit > 0 else 0

    return {
        "estimated_tokens": total_tokens,
        "turn_count": turn_count,
        "context_limit": context_limit,
        "effective_limit": effective_limit,
        "usage_pct": round(usage_pct, 3),
        "model_id": COORDINATOR_MODEL_ID,
    }


@app.post("/reload")
def reload_agent():
    _create_agents()
    return {"status": "reloaded"}


@app.post("/run")
def run(req: RunRequest):
    runner = _interactive_team if req.interactive else _agent
    session_id = req.session_id or f"api-{uuid.uuid4().hex[:8]}"

    # Record session activity for heartbeat tracking
    try:
        from miguel.agent.tools.heartbeat import record_activity
        record_activity(session_id)
    except Exception:
        pass

    # Drain pending system events and prepend to prompt
    prompt = req.prompt
    try:
        from miguel.agent.tools.event_queue import drain_events, format_events_for_prompt
        events = drain_events(session_id)
        event_prefix = format_events_for_prompt(events)
        if event_prefix:
            prompt = event_prefix + prompt
    except Exception:
        pass

    kwargs = dict(stream=True, stream_events=True)
    if req.session_id:
        kwargs["session_id"] = req.session_id

    raw_stream = runner.run(prompt, **kwargs)

    # Wrap stream with automatic metrics extraction
    tracked_stream = _extract_metrics_from_stream(raw_stream, session_id, req.prompt, req.interactive)

    def generate():
        for event in tracked_stream:
            try:
                data = json.dumps(event.to_dict(), default=str)
            except Exception:
                continue
            yield f"data: {data}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# WebSocket Control Plane (Phase 4B)
# ---------------------------------------------------------------------------

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time bidirectional communication."""
    await websocket.accept()
    ws_id = str(uuid.uuid4())[:8]
    _ws_connections[ws_id] = websocket

    try:
        while True:
            data = await websocket.receive_json()
            action = data.get("action", "message")

            if action == "message":
                prompt = data.get("prompt", "")
                session_id = data.get("session_id", f"ws-{ws_id}")

                runner = _interactive_team
                raw_stream = runner.run(prompt, stream=True, stream_events=True, session_id=session_id)

                # Wrap with auto-tracking
                tracked_stream = _extract_metrics_from_stream(raw_stream, session_id, prompt, True)

                for event in tracked_stream:
                    try:
                        event_data = event.to_dict()
                        await websocket.send_json({
                            "type": "event",
                            "data": json.loads(json.dumps(event_data, default=str)),
                        })
                    except Exception as e:
                        await websocket.send_json({"type": "error", "message": str(e)})

                await websocket.send_json({"type": "done"})

            elif action == "ping":
                await websocket.send_json({"type": "pong"})

            elif action == "sessions":
                from miguel.agent.tools.session_tools import list_sessions
                result = list_sessions()
                await websocket.send_json({"type": "sessions", "data": result})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass
    finally:
        _ws_connections.pop(ws_id, None)


# ---------------------------------------------------------------------------
# Multi-Channel Webhook Gateway (Phase 4A)
# ---------------------------------------------------------------------------

def _send_telegram_reply(chat_id: str, text: str):
    """Send a reply back to Telegram."""
    import requests
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return
    # Truncate to Telegram's 4096 char limit
    if len(text) > 4096:
        text = text[:4090] + "\n..."
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
            timeout=10,
        )
    except Exception:
        # Retry without markdown if parsing fails
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                timeout=10,
            )
        except Exception:
            pass


def _send_discord_reply(channel_id: str, text: str):
    """Send a reply back to Discord."""
    import requests
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        return
    # Discord limit: 2000 chars
    if len(text) > 2000:
        text = text[:1995] + "\n..."
    try:
        requests.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            headers={"Authorization": f"Bot {token}", "Content-Type": "application/json"},
            json={"content": text},
            timeout=10,
        )
    except Exception:
        pass


def _send_slack_reply(channel_id: str, text: str):
    """Send a reply back to Slack."""
    import requests
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        return
    try:
        requests.post(
            "https://slack.com/api/chat.postMessage",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"channel": channel_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass


@app.post("/webhook/{channel}")
async def channel_webhook(channel: str, request: Request):
    """Webhook endpoint for multi-channel messaging.

    Receives messages from external platforms, routes to agent,
    and sends replies back to the originating channel.
    """
    body = await request.json()

    # Channel-specific message extraction and reply metadata
    reply_info = {}

    if channel == "telegram":
        message_data = body.get("message", {})
        user_id = str(message_data.get("from", {}).get("id", "unknown"))
        text = message_data.get("text", "")
        chat_id = str(message_data.get("chat", {}).get("id", ""))
        # Thread support: Telegram groups use chat_id, reply threads use message_thread_id
        thread_id = str(message_data.get("message_thread_id", ""))
        reply_info = {"type": "telegram", "chat_id": chat_id}
        if not text:
            return {"ok": True}

    elif channel == "discord":
        user_id = body.get("author", {}).get("id", "unknown")
        text = body.get("content", "")
        channel_id = body.get("channel_id", "")
        # Thread support: Discord threads have thread-specific channel IDs
        thread_id = str(body.get("thread_id", body.get("channel_id", "")))
        reply_info = {"type": "discord", "channel_id": channel_id}

    elif channel == "slack":
        if body.get("type") == "url_verification":
            return {"challenge": body.get("challenge")}
        event = body.get("event", {})
        user_id = event.get("user", "unknown")
        text = event.get("text", "")
        channel_id = event.get("channel", "")
        # Thread support: Slack threads use thread_ts
        thread_id = event.get("thread_ts", "")
        reply_info = {"type": "slack", "channel_id": channel_id}
        if reply_info and thread_id:
            reply_info["thread_ts"] = thread_id
        # Ignore bot messages to prevent loops
        if event.get("bot_id"):
            return {"ok": True}

    else:
        user_id = body.get("user_id", "unknown")
        text = body.get("message", body.get("text", ""))
        thread_id = body.get("thread_id", "")
        reply_info = {"type": "generic"}

    if not text:
        return {"status": "no_message"}

    # Thread-aware session key: channel:user:thread for group/thread isolation
    session_id = f"{channel}:{user_id}"
    if thread_id:
        session_id += f":{thread_id}"
    runner = _interactive_team

    # Record activity with channel context for proactive heartbeat delivery
    try:
        from miguel.agent.tools.heartbeat import record_activity as _hb_record
        _hb_record(session_id, reply_info)
    except Exception:
        pass

    try:
        # Auto-record inbound
        _auto_record_turn(session_id, "user", text)

        response = runner.run(text, session_id=session_id)
        content = response.content if hasattr(response, "content") else str(response)

        # Auto-record outbound
        _auto_record_turn(session_id, "assistant", content)

        # Send reply back to the originating channel
        if reply_info.get("type") == "telegram" and reply_info.get("chat_id"):
            _send_telegram_reply(reply_info["chat_id"], content)
        elif reply_info.get("type") == "discord" and reply_info.get("channel_id"):
            _send_discord_reply(reply_info["channel_id"], content)
        elif reply_info.get("type") == "slack" and reply_info.get("channel_id"):
            _send_slack_reply(reply_info["channel_id"], content)

        return {"status": "ok", "response": content}

    except Exception as e:
        return {"status": "error", "error": str(e)}


# ---------------------------------------------------------------------------
# Background Tasks API (Phase 2B)
# ---------------------------------------------------------------------------

@app.get("/tasks")
def get_tasks():
    from miguel.agent.tools.task_tools import _tasks, _lock
    with _lock:
        return {"tasks": [t.to_dict() for t in _tasks.values()]}


@app.get("/tasks/{task_id}")
def get_task(task_id: str):
    from miguel.agent.tools.task_tools import _tasks, _lock
    with _lock:
        task = _tasks.get(task_id)
    if not task:
        return {"error": "not_found"}
    return task.to_dict()


# ---------------------------------------------------------------------------
# Web Chat UI (Phase 4C)
# ---------------------------------------------------------------------------

@app.get("/web")
def web_ui():
    return HTMLResponse(content=_get_web_html())


def _get_web_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Miguel — AI Assistant</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #1a1a2e; color: #e0e0e0; height: 100vh; display: flex; flex-direction: column; }
header { padding: 16px 24px; background: #16213e; border-bottom: 1px solid #0f3460; display: flex; align-items: center; gap: 12px; }
header h1 { font-size: 20px; color: #00d4ff; }
header .status { font-size: 12px; color: #4a9; }
#chat { flex: 1; overflow-y: auto; padding: 16px 24px; display: flex; flex-direction: column; gap: 12px; }
.msg { max-width: 80%; padding: 12px 16px; border-radius: 12px; line-height: 1.5; white-space: pre-wrap; word-wrap: break-word; }
.msg.user { align-self: flex-end; background: #0f3460; color: #e0e0e0; }
.msg.assistant { align-self: flex-start; background: #16213e; border: 1px solid #0f3460; }
#input-area { padding: 16px 24px; background: #16213e; border-top: 1px solid #0f3460; display: flex; gap: 12px; }
#input { flex: 1; padding: 12px 16px; background: #1a1a2e; border: 1px solid #0f3460; border-radius: 8px; color: #e0e0e0; font-size: 15px; outline: none; resize: none; }
#input:focus { border-color: #00d4ff; }
#send { padding: 12px 24px; background: #00d4ff; color: #1a1a2e; border: none; border-radius: 8px; font-weight: 600; cursor: pointer; }
#send:hover { background: #00b8d9; }
#send:disabled { background: #333; cursor: not-allowed; }
</style>
</head>
<body>
<header><h1>Miguel</h1><span class="status" id="status">Connecting...</span></header>
<div id="chat"></div>
<div id="input-area">
    <textarea id="input" rows="1" placeholder="Type a message..." onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();send()}"></textarea>
    <button id="send" onclick="send()">Send</button>
</div>
<script>
const chat=document.getElementById('chat'),input=document.getElementById('input'),status=document.getElementById('status'),sendBtn=document.getElementById('send');
let ws,sessionId='web-'+Math.random().toString(36).substr(2,8),currentMsg=null;
function connect(){
    const proto=location.protocol==='https:'?'wss:':'ws:';
    ws=new WebSocket(proto+'//'+location.host+'/ws');
    ws.onopen=()=>{status.textContent='Connected';status.style.color='#4a9'};
    ws.onclose=()=>{status.textContent='Disconnected';status.style.color='#a44';setTimeout(connect,3000)};
    ws.onmessage=(e)=>{
        const msg=JSON.parse(e.data);
        if(msg.type==='event'){const d=msg.data;if(d.event==='RunEvent.run_content'&&d.content){if(!currentMsg){currentMsg=addMsg('assistant','');}currentMsg.textContent+=d.content;chat.scrollTop=chat.scrollHeight;}}
        else if(msg.type==='done'){currentMsg=null;sendBtn.disabled=false;}
        else if(msg.type==='error'){addMsg('assistant','Error: '+msg.message);sendBtn.disabled=false;}
    };
}
function addMsg(role,text){const div=document.createElement('div');div.className='msg '+role;div.textContent=text;chat.appendChild(div);chat.scrollTop=chat.scrollHeight;return div;}
function send(){const text=input.value.trim();if(!text||!ws||ws.readyState!==1)return;addMsg('user',text);ws.send(JSON.stringify({action:'message',prompt:text,session_id:sessionId}));input.value='';sendBtn.disabled=true;}
connect();
</script>
</body>
</html>"""
