# Stage 1: Build dependencies
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir --user -r requirements.txt


# Stage 2: Runtime
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/home/appuser/.local/bin:$PATH

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin appuser

COPY --from=builder /root/.local /home/appuser/.local

# Copy application files
COPY api/ ./api/
COPY security/ ./security/
COPY . .

# Set permissions for the non-root user
# Prepare persistent storage directories
RUN mkdir -p \
    /app/datasets \
    /app/reports \
    /app/registry_store \
    /app/knowledge_object_store \
    /app/retrieval_evidence_store \
    /app/shared_store \
    && chown -R appuser:appuser \
       /app /home/appuser/.local \
    && chmod 750 \
       /app/datasets \
       /app/reports \
       /app/registry_store \
       /app/knowledge_object_store \
       /app/retrieval_evidence_store \
       /app/shared_store

USER appuser

EXPOSE 8000

# Health check using curl
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -f http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
