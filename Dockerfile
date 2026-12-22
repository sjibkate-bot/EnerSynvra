# Enervelo API (FastAPI). Also used by the one-off "setup" service for migrations and demo data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY migrations ./migrations
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 enersynvra \
    && mkdir -p /data/files && chown enersynvra:enersynvra /data/files
ENV ENERSYNVRA_FILES_DIR=/data/files
USER enersynvra

EXPOSE 8000
CMD ["uvicorn", "enersynvra.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
