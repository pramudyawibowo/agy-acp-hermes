#!/command/with-contenv sh
set -eu

DATA_DIR="${HERMES_HOME:-/opt/data}"
PLUGIN_DST="${DATA_DIR}/plugins/antigravity-acp-subagent"
PLUGIN_SRC="/opt/acp-agy-hermes/hermes-plugin/antigravity-acp-subagent"

mkdir -p "${DATA_DIR}/plugins" "${DATA_DIR}/plugin-data/antigravity-acp-subagent" "${DATA_DIR}/.gemini" /workspace

if [ ! -e "${PLUGIN_DST}" ]; then
    ln -s "${PLUGIN_SRC}" "${PLUGIN_DST}"
fi

# Match ownership of the data directory user (remapped hermes UID/GID in stage2-hook.sh)
if id hermes >/dev/null 2>&1; then
    chown -h hermes:hermes "${PLUGIN_DST}" 2>/dev/null || true
    chown -R hermes:hermes "${DATA_DIR}/plugin-data/antigravity-acp-subagent" "${DATA_DIR}/.gemini" 2>/dev/null || true
fi
