FROM python:3.12-slim

# Build with --build-arg LOCAL_WHISPER=true to include faster-whisper for STT_PROVIDER=local.
ARG LOCAL_WHISPER=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    FORWARDED_ALLOW_IPS=127.0.0.1

WORKDIR /app

COPY requirements.txt requirements-local.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$LOCAL_WHISPER" = "true" ]; then pip install --no-cache-dir -r requirements-local.txt; fi

COPY app ./app
COPY static ./static
RUN mkdir -p data /models && useradd --create-home --uid 10001 medscribe && chown -R medscribe /app /models
USER medscribe

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

# --proxy-headers + FORWARDED_ALLOW_IPS: trust X-Forwarded-For/Proto only from the reverse proxy, so
# login throttling and the audit log see the real client address.
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"$FORWARDED_ALLOW_IPS\" --timeout-graceful-shutdown 30"]
