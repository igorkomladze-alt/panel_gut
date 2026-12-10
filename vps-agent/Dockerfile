FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VPSAGENT_DATA_DIR=/data \
    VPSAGENT_HOST_DATA_DIR=/opt/vpspanel/data

RUN apk add --no-cache curl docker-cli docker-cli-compose iptables openssl tzdata

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY app ./app

EXPOSE 7777

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD curl -fsS http://127.0.0.1:7777/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "7777"]
