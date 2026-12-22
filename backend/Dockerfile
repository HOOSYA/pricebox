FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
RUN useradd -r -u 1000 app && mkdir -p /data/uploads /data/media && chown -R app /srv /data
USER app
EXPOSE 8000
# exec — uvicorn становится PID 1 и получает SIGTERM от docker stop (иначе sh его не передаёт и через 10 с — SIGKILL).
# --timeout-graceful-shutdown: дождаться текущих запросов, а долгие (SSE-события) закрыть, не держа перезапуск
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 10"]
