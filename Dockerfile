# Torque: one container serving the API and the built dashboard. Listens on $PORT (8000 if unset).
#   docker build -t torque .                          (--build-arg WITH_VOICE=0 leaves out server-side Whisper)
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npx vite build

FROM python:3.12-slim
ARG WITH_VOICE=1
ARG WHISPER_MODEL=tiny
WORKDIR /app
COPY backend/requirements.txt backend/requirements-voice.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt \
 && if [ "$WITH_VOICE" = "1" ]; then pip install --no-cache-dir -r backend/requirements-voice.txt; fi
# the Whisper model is downloaded while building, so the first voice message isn't slow
ENV HF_HOME=/app/models WHISPER_MODEL=$WHISPER_MODEL
RUN if [ "$WITH_VOICE" = "1" ]; then python -c "from faster_whisper import WhisperModel; WhisperModel('$WHISPER_MODEL', compute_type='int8')"; fi
COPY backend/ backend/
COPY --from=web /web/dist frontend/dist
RUN useradd --create-home --uid 10001 torque && chown -R torque /app
USER torque
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend PYTHONUNBUFFERED=1 TORQUE_CONTAINER=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os, urllib.request as u; u.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)"
# Exactly one worker: the workshop day (plan, clock, agents) lives in this process's memory.
# --proxy-headers: behind Render's HTTPS proxy the app sees https/wss correctly.
CMD ["sh", "-c", "exec uvicorn torque.api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
