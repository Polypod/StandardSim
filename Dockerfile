FROM python:3.11

# Install Node.js (Vite runs on it) and necessary tools
RUN apt-get update \
  && apt-get install -y --no-install-recommends nodejs \
  && rm -rf /var/lib/apt/lists/*

# Copy uv and bun from their official images
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /uvx /bin/
COPY --from=oven/bun:1.4.5 /usr/local/bin/bun /bin/

WORKDIR /app

# Copy dependency files first to leverage build cache
COPY package.json bun.lock ./
COPY frontend/package.json frontend/bun.lock ./frontend/
COPY backend/pyproject.toml backend/uv.lock ./backend/

# Install dependencies (Node + Python)
RUN bun install --frozen-lockfile \
  && cd frontend && bun install --frozen-lockfile && cd .. \
  && cd backend && uv sync --frozen

# Copy project source code
COPY . .

EXPOSE 3000 5001

# Start frontend and backend simultaneously (development mode)
CMD ["bun", "run", "dev"]