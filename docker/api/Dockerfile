# The prediction API as a self-contained image: code + packages frozen together.
# (Unlike Airflow, where the code is mounted live: a SERVING image must run the exact code that
#  was tested, anywhere — laptop, CI, Kubernetes — without the project folder next to it.)
#
# Build:  docker compose build api        Run:  docker compose up -d api
FROM python:3.12.16-slim

# Don't write .pyc files; print logs immediately (see the Airflow PYTHONUNBUFFERED lesson)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Packages first, code second: packages change rarely, code often. Docker reuses (caches) the
# slow pip layer as long as requirements-serving.txt is unchanged, so a code change rebuilds in seconds.
COPY requirements-serving.txt .
RUN pip install --no-cache-dir -r requirements-serving.txt

COPY src/ src/
COPY serving/ serving/

# Run as a normal user, not root: if the API were ever broken into, the attacker gets less.
RUN useradd --create-home --uid 10001 api
USER api

EXPOSE 8000
CMD ["uvicorn", "serving.app:app", "--host", "0.0.0.0", "--port", "8000"]
