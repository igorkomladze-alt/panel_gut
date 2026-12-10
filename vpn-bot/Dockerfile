FROM python:3.12-alpine

WORKDIR /app

RUN pip install --no-cache-dir \
    "aiogram>=3.17.0" \
    "httpx>=0.28.0" \
    "pydantic-settings>=2.7.0" \
    "segno>=1.6.1"

COPY bot ./bot

RUN adduser -D -u 10001 botuser && chown -R botuser:botuser /app
USER botuser

ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "bot.main"]
