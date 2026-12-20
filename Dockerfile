# Build pinned application dependencies separately from the runtime.
FROM python:3.12-slim AS builder
WORKDIR /build
COPY requirements-wire.txt .
RUN python -m pip install --disable-pip-version-check --no-cache-dir --prefix=/install -r requirements-wire.txt

FROM python:3.12-slim AS runtime
LABEL org.opencontainers.image.source="https://github.com/Mahad-afk/TransitFeedWatch"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home app
WORKDIR /app
COPY --from=builder /install /usr/local
COPY capture_contract.py transitfeedwatch.py wire_capture.py history.py ./
USER 10001:10001
ENTRYPOINT ["python", "/app/transitfeedwatch.py"]
CMD ["--help"]
