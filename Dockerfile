# Multi-stage build: builder installs deps, runtime is slim
# Reduces image size by ~60% compared to single-stage build

# === Stage 1: Builder ===
FROM python:3.11-slim AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends git build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

# Install all Python dependencies into a virtual env
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Pre-install all Python dependencies (must match pyproject.toml + server extras)
RUN pip install --no-cache-dir \
    agno \
    anthropic \
    openai \
    groq \
    google-genai \
    ollama \
    "typer[all]" \
    rich \
    python-dotenv \
    sqlalchemy \
    aiosqlite \
    fastapi \
    uvicorn \
    websockets \
    lancedb \
    tantivy \
    mcp \
    pygls \
    httpx \
    duckduckgo-search \
    pymupdf \
    pandas \
    openpyxl \
    Pillow \
    requests \
    beautifulsoup4 \
    tiktoken \
    html2text \
    pytest \
    ruff

# Install Playwright and download Chromium
RUN pip install --no-cache-dir playwright && playwright install chromium


# === Stage 2: Runtime ===
FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        # Playwright/Chromium system dependencies
        libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 \
        libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 \
        libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2 \
        libatspi2.0-0 libxshmfence1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy virtual env with all installed packages from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy Playwright browsers from builder
COPY --from=builder /root/.cache/ms-playwright /root/.cache/ms-playwright

# PYTHONPATH lets Python find the miguel package from the volume mount
ENV PYTHONPATH=/app
ENV USER_FILES_DIR=/app/user_files

EXPOSE 8420

CMD ["uvicorn", "miguel.agent.server:app", "--host", "0.0.0.0", "--port", "8420"]
