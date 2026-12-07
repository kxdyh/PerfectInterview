FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

RUN useradd --create-home --uid 10001 --user-group interview \
    && install -d -o interview -g interview /app/data

COPY apps/server/requirements.txt apps/server/requirements.txt
RUN python -m pip install --no-cache-dir -r apps/server/requirements.txt

COPY apps/server/app/ apps/server/app/
COPY apps/server/sync_interview_bank.py apps/server/
COPY apps/web/ apps/web/

USER interview
EXPOSE 3001

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=8 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:3001/healthz', timeout=2).close()"]

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "/app/apps/server", "--host", "0.0.0.0", "--port", "3001", "--timeout-graceful-shutdown", "5"]
