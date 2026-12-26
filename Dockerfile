FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_DISABLE_TELEMETRY=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt && useradd -m appuser
COPY main.py crm.py crm_app.py mcp_oauth.py coaching.py dashboard.html ./
COPY tests ./tests
RUN python -m pytest -q tests/test_main.py tests/test_coaching.py tests/test_coaching_worker.py tests/test_mcp_oauth.py
USER appuser
CMD ["sh", "-c", "exec uvicorn crm_app:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
