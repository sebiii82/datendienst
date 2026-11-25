FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd --system --uid 10001 dienst
USER dienst

# Standard: MCP-Server. Der Sammler startet mit "python -m app.sync scheduler" (siehe docker-compose.yml).
CMD ["python", "-m", "app.server"]
