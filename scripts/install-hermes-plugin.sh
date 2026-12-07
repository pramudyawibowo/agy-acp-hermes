#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HERMES_HOME_DIR="${HERMES_HOME:-$HOME/.hermes}"
PLUGIN_SRC="${ROOT_DIR}/hermes-plugin/antigravity-acp-subagent"
PLUGIN_DST="${HERMES_HOME_DIR}/plugins/antigravity-acp-subagent"

mkdir -p "${HERMES_HOME_DIR}/plugins"
rm -rf "${PLUGIN_DST}"
cp -R "${PLUGIN_SRC}" "${PLUGIN_DST}"

# Bundle pure-stdlib core package so the installed plugin directory is self-contained.
mkdir -p "${PLUGIN_DST}/_vendor"
cp -R "${ROOT_DIR}/src/acp_agy_hermes" "${PLUGIN_DST}/_vendor/acp_agy_hermes"
find "${PLUGIN_DST}" -name "__pycache__" -type d -exec rm -rf {} +

echo "Installed plugin to ${PLUGIN_DST}"
echo "Enable with: hermes plugins enable antigravity-acp-subagent"
echo "Validate with: hermes plugins doctor antigravity-acp-subagent --ci"
