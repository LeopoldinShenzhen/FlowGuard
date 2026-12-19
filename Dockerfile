FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browser
WORKDIR /app
COPY LICENSE NOTICE.md README.md pyproject.toml ./
COPY flowguard ./flowguard
COPY benchmarks ./benchmarks
RUN test -s flowguard/engine.py && test -s benchmarks/run.py \
    && test -s benchmarks/openemr/tasks.csv \
    && test -s benchmarks/effect/scenarios.json \
    && test -s benchmarks/lost_response/tasks.json
# The Playwright driver needs libatomic even to bootstrap browser dependencies.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir ".[mcp]" \
    && python -m playwright install --with-deps chromium \
    && useradd --create-home runner \
    && mkdir /reports /app/.flowguard \
    && chown runner:runner /reports /app/.flowguard \
    && chmod -R a+rX /opt/browser
USER runner
CMD ["python", "-m", "benchmarks.run", "--out", "/reports/expense"]
