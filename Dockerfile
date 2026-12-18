FROM node:22-alpine AS adaptive
WORKDIR /vendor
RUN npm install --ignore-scripts --no-fund --no-audit shaka-player@4 && \
    mkdir -p /vendor/licenses && \
    cp node_modules/shaka-player/dist/shaka-player.compiled.js /vendor/shaka.js && \
    find node_modules/shaka-player -maxdepth 1 -iname 'license*' -exec cp {} /vendor/licenses/ \;

FROM python:3.13-slim
# JavaScript runtime for yt-dlp
COPY --from=denoland/deno:bin-2.9.6 /deno /usr/local/bin/deno

RUN deno --version

LABEL maintainer="torrent-downloader"
LABEL description="TorrentFlow x365 — High-Speed Torrent Downloader"

# Install system dependencies including libtorrent
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-libtorrent \
    curl \
    ffmpeg \
    aria2 \
    && rm -rf /var/lib/apt/lists/*

# Make system-installed libtorrent visible to the container's Python
ENV PYTHONPATH="/usr/lib/python3/dist-packages"

# Create app directory
WORKDIR /app

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Create yt-dlp plugin directory for community plugins
RUN mkdir -p /root/.yt-dlp/plugins

# Copy application code
COPY main.py .
COPY cleanup.py .
COPY media_routes.py .
COPY media_engine/ ./media_engine/
COPY web/ ./web/
COPY studio/ ./studio/
COPY --from=adaptive /vendor/shaka.js ./web/shaka.js
COPY --from=adaptive /vendor/licenses/ ./web/licenses/

# Create necessary directories
RUN mkdir -p /downloads /torrents /temp /state

# Use PORT env var (Heroku assigns dynamically), default to 8080
ENV PORT=8080

# Expose ports
EXPOSE ${PORT} 6881-6889

# Health check using curl
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:${PORT}/health || exit 1

# Media dependencies are installed during image build
CMD python -c "import yt_dlp; print(f'yt-dlp version: {yt_dlp.version.__version__}')"; \
    uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*'

