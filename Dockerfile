# Torque: one container serving the API and the built dashboard. Listens on $PORT (8000 if unset).
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npx vite build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=web /web/dist frontend/dist
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend
EXPOSE 8000
# shell form so the hosting platform's PORT is used; exec lets uvicorn receive stop signals
CMD ["sh", "-c", "exec uvicorn torque.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
