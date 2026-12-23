# One container: build the React app, then run the Python app that serves it.

# ---------- 1. Build the React app ----------
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 2. Run the Python app ----------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY --from=frontend /frontend/dist frontend/dist

# Run as a normal user, not root.
RUN useradd --create-home appuser
USER appuser

# Railway sets PORT. sh -c expands it; exec makes uvicorn PID 1 so it gets the stop signal.
# One worker, because the background loop (Phase 5) must run only once.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
