# Extend official Hermes Agent container with Google's official Antigravity CLI (`agy acp`)
# and the acp-agy-hermes subagent plugin + MCP bridge.

ARG HERMES_BASE_IMAGE=nousresearch/hermes-agent:latest
FROM ${HERMES_BASE_IMAGE}

USER root

# Install official Google Antigravity CLI (`agy`) using Google's verified Unix bootstrapper.
# Staging files are cleaned up after installation; `agy --version` validates the binary.
RUN curl -fsSL https://antigravity.google/cli/install.sh | bash -s -- --dir /usr/local/bin && \
    chmod 0755 /usr/local/bin/agy && \
    rm -rf /root/.cache/antigravity && \
    agy --version

# Bundle acp-agy-hermes source and Hermes plugin cleanly without modifying Hermes core.
COPY --chmod=a+rX,go-w pyproject.toml README.md /opt/acp-agy-hermes/
COPY --chmod=a+rX,go-w src/ /opt/acp-agy-hermes/src/
COPY --chmod=a+rX,go-w hermes-plugin/ /opt/acp-agy-hermes/hermes-plugin/
COPY --chmod=a+rX,go-w config/ /opt/acp-agy-hermes/config/

# Expose `acp_agy_hermes` inside Hermes's sealed Python venv via .pth (no pip needed)
# and expose the `acp-agy-hermes` CLI wrapper on PATH.
RUN set -eu; \
    site_pkg="$(/opt/hermes/.venv/bin/python -c 'import site; print(site.getsitepackages()[0])')"; \
    printf '/opt/acp-agy-hermes/src\n' > "${site_pkg}/acp_agy_hermes.pth"; \
    printf '#!/bin/sh\nexec /opt/hermes/.venv/bin/python -m acp_agy_hermes "$@"\n' > /usr/local/bin/acp-agy-hermes; \
    chmod 0755 /usr/local/bin/acp-agy-hermes; \
    /opt/hermes/.venv/bin/python -c 'import acp_agy_hermes; print("acp_agy_hermes", acp_agy_hermes.__version__)'

# Ensure plugin symlink and persistent .gemini auth directory exist inside /opt/data
# after Hermes's own s6 stage2-hook runs UID/GID remap.
COPY --chmod=0755 docker/cont-init-agy.sh /etc/cont-init.d/03-acp-agy-hermes

ENV AGY_ACP_COMMAND=/usr/local/bin/agy
ENV AGY_ACP_DEFAULT_CWD=/workspace
ENV AGY_ACP_ALLOWED_ROOTS=/workspace
ENV AGY_ACP_STATE_DIR=/opt/data/plugin-data/antigravity-acp-subagent
