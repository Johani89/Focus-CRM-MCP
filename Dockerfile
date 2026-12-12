FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m appuser
COPY main.py crm.py crm_app.py mcp_oauth.py dashboard.html ./
USER appuser
CMD ["sh", "-c", "exec uvicorn crm_app:app --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
