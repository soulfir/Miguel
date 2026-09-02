"""Miguel CLI entry point. PROTECTED — the agent cannot modify this file."""

import json
import uuid

from dotenv import load_dotenv

load_dotenv()

import typer
from rich.console import Console

from miguel.client import reload_agent, stream_from_container
from miguel.container import ensure_container
from miguel.display import print_banner, print_error, print_success, render_stream
from miguel.runner import run_improvement_loop

app = typer.Typer(
    name="miguel",
    help="Miguel — a self-improving AI agent.",
    invoke_without_command=True,
    no_args_is_help=False,
)
console = Console()


def _show_capabilities() -> None:
    """Display the capabilities checklist."""
    from pathlib import Path

    caps_path = Path(__file__).parent / "agent" / "capabilities.json"
    data = json.loads(caps_path.read_text())

    checked = sum(1 for c in data["capabilities"] if c["status"] == "checked")
    total = len(data["capabilities"])
    console.print(f"\n[bold]Capabilities ({checked}/{total}):[/bold]")

    for cap in sorted(data["capabilities"], key=lambda c: c["priority"]):
        mark = "[green][x][/green]" if cap["status"] == "checked" else "[ ]"
        console.print(f"  {mark} {cap['id']}: {cap['title']}")
    console.print()


def _show_history() -> None:
    """Display the improvement log."""
    from pathlib import Path

    log_path = Path(__file__).parent / "agent" / "improvements.md"
    content = log_path.read_text()
    console.print(content)


def _show_sessions() -> None:
    """Display saved sessions."""
    from miguel.agent.tools.session_tools import SESSIONS_DIR
    import json as _json

    sessions = []
    for path in SESSIONS_DIR.glob("*.jsonl"):
        turns = 0
        with open(path) as f:
            for line in f:
                if line.strip():
                    turns += 1
        sessions.append((path.stem, turns, path.stat().st_size / 1024))

    if not sessions:
        console.print("[dim]No saved sessions.[/dim]")
        return

    console.print(f"\n[bold]Saved Sessions ({len(sessions)}):[/bold]")
    for sid, turns, size_kb in sorted(sessions, key=lambda s: s[2], reverse=True):
        console.print(f"  {sid} — {turns} turns, {size_kb:.1f}KB")
    console.print()


def _show_skills() -> None:
    """Display available skills."""
    from miguel.agent.tools.skill_tools import _load_all_skills

    skills = _load_all_skills()
    if not skills:
        console.print("[dim]No skills available.[/dim]")
        return

    console.print(f"\n[bold]Skills ({len(skills)}):[/bold]")
    for name, skill in sorted(skills.items()):
        desc = skill.get("description", "No description")
        console.print(f"  {name} — {desc}")
    console.print()


def _show_tasks() -> None:
    """Display background tasks."""
    from miguel.agent.tools.task_tools import _tasks, _lock

    with _lock:
        tasks = list(_tasks.values())

    if not tasks:
        console.print("[dim]No background tasks.[/dim]")
        return

    console.print(f"\n[bold]Background Tasks ({len(tasks)}):[/bold]")
    for task in tasks:
        icon = {"running": "[yellow]RUN[/yellow]", "completed": "[green]DONE[/green]",
                "failed": "[red]FAIL[/red]"}.get(task.status, task.status)
        console.print(f"  {icon} {task.task_id}: {task.prompt[:80]}...")
    console.print()


def _show_cost() -> None:
    """Display cost summary."""
    from miguel.agent.tools.cost_tools import _get_cost_conn

    conn = _get_cost_conn()
    try:
        row = conn.execute(
            "SELECT SUM(input_tokens) as inp, SUM(output_tokens) as outp, "
            "SUM(cost_usd) as cost, COUNT(*) as turns FROM usage_log"
        ).fetchone()

        if not row or not row["turns"]:
            console.print("[dim]No usage data yet.[/dim]")
            return

        console.print(f"\n[bold]Cost Summary:[/bold]")
        console.print(f"  Total cost: ${row['cost']:.4f}")
        console.print(f"  Turns: {row['turns']}")
        console.print(f"  Tokens: {row['inp']:,} in / {row['outp']:,} out")
        console.print()
    finally:
        conn.close()


def _run_skill(skill_name: str, session_id: str, args: str = "") -> bool:
    """Try to run a skill by name. Returns True if skill was found and executed."""
    from miguel.agent.tools.skill_tools import _load_all_skills, _parse_skill
    from pathlib import Path

    skills = _load_all_skills()
    if skill_name not in skills:
        return False

    skill = skills[skill_name]
    steps = skill.get("steps", "")
    description = skill.get("description", skill_name)

    # Build a prompt that tells the agent to execute this skill
    prompt = (
        f"The user invoked the /{skill_name} skill. "
        f"Description: {description}\n\n"
        f"Execute these steps:\n{steps}"
    )
    if args:
        prompt += f"\n\nUser provided arguments: {args}"

    console.print(f"[dim]Running skill: {skill_name}...[/dim]")
    try:
        stream = stream_from_container(prompt, session_id=session_id, interactive=True)
        render_stream(stream)
    except Exception as e:
        print_error(f"Skill error: {e}")
    console.print()
    return True


def _run_setup() -> None:
    """Interactive setup wizard for channels and heartbeat.

    Walks the user through configuring Telegram, Discord, and Slack
    connections, plus heartbeat settings. Modeled on OpenClaw's
    onboard command.
    """
    from pathlib import Path

    env_path = Path(__file__).parent.parent / ".env"
    agent_dir = Path(__file__).parent / "agent"
    heartbeat_path = agent_dir / "heartbeat.json"
    channels_path = agent_dir / "channels.json"

    console.print("\n[bold cyan]Miguel Setup Wizard[/bold cyan]\n")
    console.print("This wizard will help you configure messaging channels")
    console.print("and proactive heartbeat notifications.\n")

    # --- Step 1: Check API key ---
    console.print("[bold]Step 1: API Key[/bold]")
    import os
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if api_key:
        console.print(f"  [green]Anthropic API key detected[/green] ({api_key[:8]}...)")
    else:
        console.print("  [yellow]No ANTHROPIC_API_KEY found.[/yellow]")
        key = input("  Enter your Anthropic API key (or press Enter to skip): ").strip()
        if key:
            # Append to .env file
            with open(env_path, "a") as f:
                f.write(f"\nANTHROPIC_API_KEY={key}\n")
            os.environ["ANTHROPIC_API_KEY"] = key
            console.print("  [green]API key saved to .env[/green]")
    console.print()

    # --- Step 2: Channel setup ---
    console.print("[bold]Step 2: Messaging Channels[/bold]")
    console.print("  Configure channels for two-way messaging with Miguel.")
    console.print("  Miguel can receive messages AND proactively send updates.\n")

    channels_config = {}

    # Telegram
    console.print("  [bold]Telegram[/bold]")
    console.print("    To set up: Chat with @BotFather on Telegram, run /newbot,")
    console.print("    copy the bot token (looks like 123456:ABC-DEF...).")
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if tg_token:
        console.print(f"    [green]TELEGRAM_BOT_TOKEN detected[/green] ({tg_token[:10]}...)")
        channels_config["telegram"] = {"enabled": True}
    else:
        tg_input = input("    Enter Telegram bot token (or press Enter to skip): ").strip()
        if tg_input:
            with open(env_path, "a") as f:
                f.write(f"TELEGRAM_BOT_TOKEN={tg_input}\n")
            os.environ["TELEGRAM_BOT_TOKEN"] = tg_input
            channels_config["telegram"] = {"enabled": True}
            console.print("    [green]Telegram configured![/green]")
            console.print("    [dim]Next: Set the webhook URL in Telegram.[/dim]")
            console.print(f"    [dim]Run: curl https://api.telegram.org/bot{tg_input}/setWebhook?url=YOUR_SERVER_URL/webhook/telegram[/dim]")
        else:
            console.print("    [dim]Skipped.[/dim]")
    console.print()

    # Discord
    console.print("  [bold]Discord[/bold]")
    console.print("    To set up: Go to discord.com/developers, create an app,")
    console.print("    add a bot, copy the bot token.")
    dc_token = os.environ.get("DISCORD_BOT_TOKEN", "")
    if dc_token:
        console.print(f"    [green]DISCORD_BOT_TOKEN detected[/green] ({dc_token[:10]}...)")
        channels_config["discord"] = {"enabled": True}
    else:
        dc_input = input("    Enter Discord bot token (or press Enter to skip): ").strip()
        if dc_input:
            with open(env_path, "a") as f:
                f.write(f"DISCORD_BOT_TOKEN={dc_input}\n")
            os.environ["DISCORD_BOT_TOKEN"] = dc_input
            channels_config["discord"] = {"enabled": True}
            console.print("    [green]Discord configured![/green]")
        else:
            console.print("    [dim]Skipped.[/dim]")
    console.print()

    # Slack
    console.print("  [bold]Slack[/bold]")
    console.print("    To set up: Create a Slack app at api.slack.com/apps,")
    console.print("    add Bot Token Scopes (chat:write), install to workspace.")
    sk_token = os.environ.get("SLACK_BOT_TOKEN", "")
    if sk_token:
        console.print(f"    [green]SLACK_BOT_TOKEN detected[/green] ({sk_token[:10]}...)")
        channels_config["slack"] = {"enabled": True}
    else:
        sk_input = input("    Enter Slack bot token (or press Enter to skip): ").strip()
        if sk_input:
            with open(env_path, "a") as f:
                f.write(f"SLACK_BOT_TOKEN={sk_input}\n")
            os.environ["SLACK_BOT_TOKEN"] = sk_input
            channels_config["slack"] = {"enabled": True}
            console.print("    [green]Slack configured![/green]")
        else:
            console.print("    [dim]Skipped.[/dim]")
    console.print()

    # Save channels config
    channels_path.write_text(json.dumps({"channels": channels_config}, indent=2))

    # --- Step 3: Heartbeat ---
    console.print("[bold]Step 3: Proactive Heartbeat[/bold]")
    has_channels = any(ch.get("enabled") for ch in channels_config.values())

    if has_channels:
        console.print("  When enabled, Miguel periodically checks for pending tasks")
        console.print("  and proactively messages you through your configured channels.")
        console.print("  Uses HEARTBEAT_OK suppression — only messages when there's something to report.\n")
        enable_hb = input("  Enable heartbeat? (y/N): ").strip().lower()

        if enable_hb in ("y", "yes"):
            interval = input("  Check interval in minutes (default 30): ").strip()
            interval_min = int(interval) if interval.isdigit() else 30

            start_hour = input("  Active hours start (default 9): ").strip()
            end_hour = input("  Active hours end (default 22): ").strip()
            start_h = int(start_hour) if start_hour.isdigit() else 9
            end_h = int(end_hour) if end_hour.isdigit() else 22

            hb_config = {
                "enabled": True,
                "every_seconds": interval_min * 60,
                "active_hours": {"start": start_h, "end": end_h},
                "ack_max_chars": 300,
                "target": "last",
                "max_reminders_per_session": 3,
                "duplicate_window_seconds": 86400,
            }
            heartbeat_path.write_text(json.dumps(hb_config, indent=2))
            console.print(f"  [green]Heartbeat enabled![/green] Checking every {interval_min} minutes, {start_h}:00-{end_h}:00.")
        else:
            hb_config = {"enabled": False}
            heartbeat_path.write_text(json.dumps(hb_config, indent=2))
            console.print("  [dim]Heartbeat disabled.[/dim]")
    else:
        console.print("  [dim]No channels configured — heartbeat requires at least one channel.[/dim]")
        hb_config = {"enabled": False}
        heartbeat_path.write_text(json.dumps(hb_config, indent=2))

    console.print()

    # --- Step 4: Webhook info ---
    if has_channels:
        console.print("[bold]Step 4: Webhook Setup[/bold]")
        console.print("  Miguel listens for incoming messages on port 8420.")
        console.print("  You need to expose this port and register webhooks:\n")
        if channels_config.get("telegram", {}).get("enabled"):
            console.print("  [bold]Telegram:[/bold]")
            console.print("    curl -X POST https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook \\")
            console.print("      -d 'url=https://YOUR_SERVER/webhook/telegram'")
            console.print()
        if channels_config.get("discord", {}).get("enabled"):
            console.print("  [bold]Discord:[/bold]")
            console.print("    Set Interactions Endpoint URL in Discord Developer Portal:")
            console.print("    https://YOUR_SERVER/webhook/discord")
            console.print()
        if channels_config.get("slack", {}).get("enabled"):
            console.print("  [bold]Slack:[/bold]")
            console.print("    Set Event Subscriptions Request URL in Slack App Settings:")
            console.print("    https://YOUR_SERVER/webhook/slack")
            console.print()
        console.print("  [dim]Replace YOUR_SERVER with your public URL (use ngrok for testing).[/dim]")
        console.print()

    # --- Done ---
    console.print("[bold green]Setup complete![/bold green]")
    console.print("  Restart Miguel to apply changes: [bold]docker compose restart[/bold]")
    console.print()


def _show_help() -> None:
    """Display available REPL commands."""
    # Show available skills dynamically
    from miguel.agent.tools.skill_tools import _load_all_skills
    skills = _load_all_skills()
    skill_lines = ""
    if skills:
        skill_lines = "\n[bold]Skills (invoke with /name):[/bold]\n"
        for name, skill in sorted(skills.items()):
            desc = skill.get("description", "")[:50]
            skill_lines += f"  /{name:<14} {desc}\n"

    console.print(
        f"""
[bold]Commands:[/bold]
  /help          Show this help message
  /capabilities  Show the capabilities checklist
  /improve N     Run N improvement batches
  /history       Show the improvement log
  /sessions      List saved conversation sessions
  /resume ID     Resume a previous session
  /skills        List available skills
  /tasks         Show background tasks
  /cost          Show cost/usage summary
  /setup         Configure channels & heartbeat
  /doctor        Run system diagnostics
  /quit          Exit Miguel
{skill_lines}"""
    )


def interactive_mode() -> None:
    """Run Miguel in interactive REPL mode."""
    print_banner()

    console.print("[dim]Starting Docker container...[/dim]")
    if not ensure_container():
        print_error("Failed to start Docker container.")
        print_error("Is Docker running? Run: docker compose up -d")
        raise typer.Exit(1)
    print_success("Connected to Docker container. Ready.\n")

    session_id = f"interactive-{uuid.uuid4().hex[:8]}"

    while True:
        try:
            user_input = input("miguel> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nGoodbye!")
            break

        if not user_input:
            continue

        # Handle slash commands
        if user_input == "/quit":
            console.print("Goodbye!")
            break
        elif user_input == "/help":
            _show_help()
            continue
        elif user_input == "/capabilities":
            _show_capabilities()
            continue
        elif user_input == "/history":
            _show_history()
            continue
        elif user_input == "/sessions":
            _show_sessions()
            continue
        elif user_input.startswith("/resume"):
            parts = user_input.split()
            if len(parts) < 2:
                console.print("[yellow]Usage: /resume <session_id>[/yellow]")
                continue
            old_session = parts[1]
            session_id = f"resume-{old_session}-{uuid.uuid4().hex[:4]}"
            # Send a resume request to the agent
            resume_prompt = f"Resume the previous conversation session '{old_session}'. Use resume_session_context('{old_session}') to load the context, then continue where we left off."
            try:
                stream = stream_from_container(resume_prompt, session_id=session_id, interactive=True)
                render_stream(stream)
            except Exception as e:
                print_error(f"Error: {e}")
            console.print()
            continue
        elif user_input == "/skills":
            _show_skills()
            continue
        elif user_input == "/tasks":
            _show_tasks()
            continue
        elif user_input == "/cost":
            _show_cost()
            continue
        elif user_input == "/setup":
            _run_setup()
            continue
        elif user_input == "/doctor":
            # Run diagnostics
            console.print("[dim]Running diagnostics...[/dim]")
            try:
                stream = stream_from_container(
                    "Run a full system diagnostic. Use health_check() and validate_tool_registration() to check system health. Report any issues found.",
                    session_id=session_id, interactive=True,
                )
                render_stream(stream)
            except Exception as e:
                print_error(f"Error: {e}")
            console.print()
            continue
        elif user_input.startswith("/improve"):
            parts = user_input.split()
            n = int(parts[1]) if len(parts) > 1 else 1
            run_improvement_loop(n)
            try:
                reload_agent()
                print_success("Agent reloaded after improvements.")
            except Exception as e:
                print_error(f"Failed to reload agent: {e}")
            continue
        elif user_input.startswith("/"):
            # Dynamic skill invocation: /skillname [args]
            parts = user_input[1:].split(None, 1)
            skill_name = parts[0]
            skill_args = parts[1] if len(parts) > 1 else ""
            if _run_skill(skill_name, session_id, skill_args):
                continue
            else:
                print_error(f"Unknown command or skill: /{skill_name}")
                console.print("[dim]Type /help to see available commands and skills.[/dim]")
                continue

        # Send to agent
        try:
            stream = stream_from_container(user_input, session_id=session_id, interactive=True)
            render_stream(stream)
        except Exception as e:
            print_error(f"Error: {e}")

        console.print()


@app.callback()
def main(ctx: typer.Context) -> None:
    """Miguel — a self-improving AI agent."""
    if ctx.invoked_subcommand is None:
        interactive_mode()


@app.command()
def improve(
    cycles: int = typer.Argument(1, help="Number of improvement cycles to run"),
) -> None:
    """Run improvement batches to make Miguel better."""
    console.print(f"[bold cyan]Starting {cycles} improvement batch(es)...[/bold cyan]\n")
    run_improvement_loop(cycles)


@app.command()
def setup() -> None:
    """Configure messaging channels and heartbeat."""
    _run_setup()


@app.command()
def daemon(
    action: str = typer.Argument("status", help="start, stop, or status"),
) -> None:
    """Manage the Miguel Docker daemon."""
    from miguel.container import ensure_container, stop_container
    from miguel.client import container_healthy

    if action == "start":
        console.print("[dim]Starting Docker container...[/dim]")
        if ensure_container():
            print_success("Miguel daemon is running.")
        else:
            print_error("Failed to start daemon.")
    elif action == "stop":
        stop_container()
        print_success("Miguel daemon stopped.")
    elif action == "status":
        if container_healthy():
            print_success("Miguel daemon is running (healthy).")
        else:
            print_error("Miguel daemon is not running.")
    else:
        print_error(f"Unknown action: {action}. Use start, stop, or status.")
