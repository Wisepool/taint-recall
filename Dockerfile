# Taint Recall: one container serving the API and the built web page.

FROM node:24-slim AS page
WORKDIR /page
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    LLM_PROVIDER=replay REPLAY_MODEL=qwen3.5-4b-16k \
    REPLAY_EXTRA='{"reasoning_effort": "none"}' PORT=7860
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ backend/
COPY replays/ replays/
COPY eval/results/ eval/results/
COPY --from=page /page/dist frontend/dist
RUN useradd --create-home recall && mkdir -p eval .cache && chown -R recall /app
USER recall
EXPOSE 7860
HEALTHCHECK CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz')"
CMD ["sh", "-c", "uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT}"]
