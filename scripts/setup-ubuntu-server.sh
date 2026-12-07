#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "==> Preparing acp-agy-hermes on Ubuntu Docker host..."

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker is not installed on this server." >&2
    exit 1
fi

if [ ! -f .env ]; then
    cp .env.example .env
    uid="$(id -u)"
    gid="$(id -g)"
    sed -i "s/^HERMES_UID=.*/HERMES_UID=${uid}/" .env
    sed -i "s/^HERMES_GID=.*/HERMES_GID=${gid}/" .env
    echo "Created .env with HERMES_UID=${uid} HERMES_GID=${gid}"
fi

mkdir -p data/hermes data/hermes/.gemini data/hermes/plugins workspace

if [ "${BUILD_LOCAL:-0}" = "1" ]; then
    echo "==> Building Docker image locally (Hermes Agent + official Google agy CLI)..."
    docker compose build
else
    echo "==> Pulling prebuilt GHCR image (set BUILD_LOCAL=1 to build locally instead)..."
    if ! docker compose pull hermes; then
        echo "GHCR pull unavailable (image may be private or not yet built); falling back to local build..."
        docker compose build
    fi
fi

echo ""
echo "==> Setup complete! Next steps on your Ubuntu server:"
echo "1. Sign in to Google Antigravity (interactive terminal code-paste over SSH):"
echo "     docker compose run --rm hermes agy acp --login"
echo "   (Or configure GEMINI_API_KEY in .env)"
echo ""
echo "2. Verify official ACP connection & live models:"
echo "     docker compose run --rm hermes acp-agy-hermes doctor"
echo ""
echo "3. Enable the native Hermes plugin:"
echo "     docker compose run --rm hermes hermes plugins enable antigravity-acp-subagent"
echo "     docker compose run --rm hermes hermes plugins doctor antigravity-acp-subagent --ci"
echo ""
echo "4. Start Hermes gateway:"
echo "     docker compose up -d hermes"
