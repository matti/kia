FROM ghcr.io/astral-sh/uv:latest AS uv
FROM docker.io/library/python:3.13-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src

FROM docker.io/library/python:3.13-slim AS dependencies
WORKDIR /app
COPY requirements.txt .
RUN pip install --disable-pip-version-check --require-hashes --only-binary=:all: -r requirements.txt
ENV PYTHONDONTWRITEBYTECODE=1
USER 65534:65534

FROM dependencies
COPY kia.py commands.py server.py dashboard.py remote.py streetmap.py mapdata.py parking.py spot.py autocharge.py chargerate.py .
ENTRYPOINT ["python", "server.py"]
