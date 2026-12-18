FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl && rm -rf /var/lib/apt/lists/*   # ffprobe: audio duration checks
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY scripts ./scripts
RUN useradd -m appuser && mkdir -p /data && chown -R appuser:appuser /srv /data
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD sh -c 'curl -fs http://localhost:${PORT:-8000}/health || exit 1'
# One worker: the rate limiter is in-process. Scale with replicas behind a gateway/Redis limiter instead.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
