# Python 3.11. All deps (pandas, numpy, rdflib, fsspec, webdav4, fastapi)
# support it.
FROM python:3.11-slim

WORKDIR /app

# System dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Python dependencies: the backend's and the REST API's
COPY  requirements.txt /app/requirements.txt
COPY  apps/api/requirements.txt /app/api-requirements.txt
RUN pip install --upgrade pip && pip install -r requirements.txt -r api-requirements.txt

COPY . /app

# The repository root on the path, so `backend.*` and `apps.*` import.
ENV PYTHONPATH=/app

EXPOSE 8000

HEALTHCHECK CMD curl --fail http://localhost:8000/health || exit 1

# The REST API. A compose file or a Kubernetes manifest may give its own command.
CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
