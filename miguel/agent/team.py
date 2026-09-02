"""Sub-agent definitions for Miguel's team architecture.

Design: Coordinator is LEAN (orchestration + self-improvement).
Sub-agents carry the HEAVY domain tools in fresh context windows.
This prevents context exhaustion and follows Commandment I.
"""

from agno.agent import Agent
from agno.tools.python import PythonTools
from agno.tools.shell import ShellTools
from agno.tools.local_file_system import LocalFileSystemTools
from pathlib import Path

from miguel.agent.config import create_model, USER_FILES_DIR

AGENT_DIR = Path(__file__).parent


def _make_model():
    return create_model("subagent")


def create_coder_agent() -> Agent:
    """Code generation, execution, file writing, debugging, git operations.

    Carries: Python, Shell, filesystem, git, browser, validation tools.
    """
    from miguel.agent.tools.recovery_tools import validate_agent_file, health_check
    from miguel.agent.tools.git_tools import (
        git_status, git_diff, git_log, git_commit, git_branch, git_init, git_context,
    )
    from miguel.agent.tools.browser_tools import (
        web_open, web_snapshot, web_click, web_type, web_screenshot, web_close,
    )

    return Agent(
        name="Coder",
        retries=3,
        delay_between_retries=30,
        exponential_backoff=True,
        role="Code generation, execution, file writing, debugging, git, and browser automation",
        description=(
            "Delegate to Coder for: writing code (>5 lines), creating files, "
            "executing Python/shell commands, debugging errors, git operations, "
            "browser automation, or any task requiring code output."
        ),
        model=_make_model(),
        instructions=[
            "You are Coder, Miguel's code specialist.",
            "Write clean code. Execute and validate before returning.",
            f"Agent directory: {AGENT_DIR}",
            f"User files: {USER_FILES_DIR}",
            "Use absolute paths with write_file. Debug root causes, don't retry blindly.",
        ],
        tools=[
            PythonTools(base_dir=AGENT_DIR),
            ShellTools(base_dir=AGENT_DIR),
            LocalFileSystemTools(target_directory=str(AGENT_DIR)),
            LocalFileSystemTools(target_directory=USER_FILES_DIR),
            validate_agent_file, health_check,
            git_status, git_diff, git_log, git_commit, git_branch, git_init, git_context,
            web_open, web_snapshot, web_click, web_type, web_screenshot, web_close,
        ],
        markdown=True,
    )


def create_researcher_agent() -> Agent:
    """Web research, API calls, Reddit, content extraction.

    Carries: all web, API, and Reddit tools.
    """
    from miguel.agent.tools.web_tools import web_search, web_news, web_search_detailed, web_read
    from miguel.agent.tools.api_tools import http_request, api_quickstart
    from miguel.agent.tools.reddit_tools import reddit_browse, reddit_read, reddit_search, reddit_user
    from miguel.agent.tools.knowledge_tools import add_to_knowledge, search_knowledge

    return Agent(
        name="Researcher",
        retries=3,
        delay_between_retries=30,
        exponential_backoff=True,
        role="Web research, API calls, Reddit, and information synthesis",
        description=(
            "Delegate to Researcher for: web searches, reading articles, "
            "current events, API calls, Reddit browsing, fact-checking, "
            "or gathering data from multiple sources."
        ),
        model=_make_model(),
        instructions=[
            "You are Researcher, Miguel's information specialist.",
            "Search with specific queries. Read full pages, not just snippets.",
            "Cite sources. Synthesize across multiple sources.",
            "Save important findings to knowledge base with add_to_knowledge().",
        ],
        tools=[
            web_search, web_news, web_search_detailed, web_read,
            http_request, api_quickstart,
            reddit_browse, reddit_read, reddit_search, reddit_user,
            add_to_knowledge, search_knowledge,
        ],
        markdown=True,
    )


def create_analyst_agent() -> Agent:
    """Data analysis, file processing, media generation.

    Carries: CSV, PDF, image analysis, pandas, media generation tools.
    """
    from miguel.agent.tools.file_analysis_tools import (
        analyze_csv, analyze_pdf, analyze_image, csv_query,
    )
    from miguel.agent.tools.media_tools import generate_image, text_to_speech

    return Agent(
        name="Analyst",
        retries=3,
        delay_between_retries=30,
        exponential_backoff=True,
        role="Data analysis, file processing, image/audio generation",
        description=(
            "Delegate to Analyst for: CSV/Excel analysis, PDF extraction, "
            "image analysis, data queries, statistics, report generation, "
            "image generation, or text-to-speech."
        ),
        model=_make_model(),
        instructions=[
            "You are Analyst, Miguel's data and media specialist.",
            "Start with overview, then drill into specifics.",
            "Present findings with clear tables and insights.",
            f"User files: {USER_FILES_DIR}",
        ],
        tools=[
            analyze_csv, analyze_pdf, analyze_image, csv_query,
            generate_image, text_to_speech,
            PythonTools(base_dir=AGENT_DIR),
            LocalFileSystemTools(target_directory=USER_FILES_DIR),
        ],
        markdown=True,
    )
