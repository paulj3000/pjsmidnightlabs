# Optional container deployment of the Orchestrator. Docker is NOT required for ordinary host operation.
# The image contains the Orchestrator and git only; install the AI CLIs you enable in a derived image.
# It runs as the unprivileged user "pml": the Orchestrator never executes jobs as root and has no override, so do
# not add `--user root`/`USER root` for the runtime. Containers have no systemd user manager, so per-job limits use
# rlimits ([resources]); give the container itself limits too, e.g.
#   --memory 8g --cpus 2 --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges
#
#   docker build -t pml-orchestrator orchestrator/
#   docker run -d --name pml-orchestrator \
#     -v ~/.config/pml-orchestrator:/home/pml/.config/pml-orchestrator:ro \
#     -v pml-data:/home/pml/.local/share/pml-orchestrator \
#     -v pml-state:/home/pml/.local/state/pml-orchestrator \
#     -v /srv/repos:/srv/repos \
#     pml-orchestrator
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates procps \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin pml

COPY . /opt/pml-orchestrator-src
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir /opt/pml-orchestrator-src \
    && rm -rf /opt/pml-orchestrator-src

ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
USER pml
WORKDIR /home/pml
STOPSIGNAL SIGTERM
ENTRYPOINT ["pml-orchestrator"]
CMD ["start"]
