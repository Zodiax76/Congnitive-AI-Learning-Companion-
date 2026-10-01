# One image for every Cognitive Companion service; docker-compose.yml picks the command per container.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    COMPANION_DATA_DIR=/data COMPANION_LOG_DIR=/logs

# DejaVu gives the PDF report a Unicode font (non-English lecture text prints correctly);
# libgl1 and libglib2.0-0 are what OpenCV (used by the OCR engine) needs on a slim image.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-dejavu-core libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 companion \
 && mkdir -p /data /logs /app/models && chown companion /data /logs /app/models

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY companion ./companion
COPY platform_core ./platform_core
COPY services ./services
COPY static ./static
COPY tools ./tools
COPY launcher.py ./

# Run as an unprivileged user; data, logs and the Whisper model cache are volumes.
USER companion
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"SERVICE_PORT\",\"8100\")}/health', timeout=4)"
# Default: the whole platform in one container (the launcher). Compose runs one service per container.
CMD ["python", "launcher.py"]
