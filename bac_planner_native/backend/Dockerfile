FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV BAC_SCHEDULER_DB=/data/bac_scheduler.sqlite3
ENV PORT=8000
VOLUME ["/data"]

CMD ["sh", "-c", "gunicorn stage4.app:app --bind 0.0.0.0:${PORT} --workers 1 --timeout 240"]
