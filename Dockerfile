# The desk's image on Railway (issue #102: reads a client's .dwg).
# Railway builds this file (railway.json says so). It is the same Python 3.12 app as before, with the free LibreDWG
# converter (dwg2dxf) added, so an uploaded .dwg is turned into a .dxf on the server.

# 1. Build LibreDWG once (pinned version and checksum in scripts/install_libredwg.sh). This layer is cached between deploys.
FROM python:3.12-bookworm AS libredwg
COPY scripts/install_libredwg.sh /tmp/install_libredwg.sh
RUN sh /tmp/install_libredwg.sh /opt/libredwg

# 2. The desk.
FROM python:3.12-slim-bookworm
COPY --from=libredwg /opt/libredwg/bin/dwg2dxf /opt/libredwg/bin/dxf2dwg /usr/local/bin/
RUN dwg2dxf --version
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# The same start command as the Procfile.
CMD uvicorn desk.app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips="*"
