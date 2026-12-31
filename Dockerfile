FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY data/persona.txt ./data/persona.txt
RUN useradd --system --uid 10001 --home-dir /app appuser \
    && mkdir -p /app/data && chown -R appuser /app/data

USER appuser
CMD ["python", "app.py"]
