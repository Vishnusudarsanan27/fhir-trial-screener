FROM python:3.12-slim

WORKDIR /app

# Install Python dependencies first (for fast Docker layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy clinical config, screening engine, CQL artifacts, scripts, and FastAPI app
COPY config ./config
COPY engine ./engine
COPY cql ./cql
COPY scripts ./scripts
COPY api ./api

# Run as a non-root user (security best practice for Trivy/CIS benchmarks!)
RUN useradd -m appuser && mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
