# SageMaker-compatible CUDA 12.4 + Python 3.12 container for Andaaz Geometry Worker
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ANDAAZ_GEOM_DEVICE=cuda \
    PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends \
    software-properties-common \
    curl \
    libgl1 \
    libglib2.0-0 \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
    python3.12 \
    python3.12-venv \
    python3-pip \
    && rm -rf /var/lib/apt/lists/*

RUN python3.12 -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /app

COPY services/ml/geometry_container/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cu124 \
    && pip install --no-cache-dir -r /app/requirements.txt

COPY services/ml/metrology /app/metrology
RUN pip install --no-cache-dir --no-deps /app/metrology

COPY services/ml/geometry_container/app.py /app/app.py

EXPOSE 8080

# SageMaker passes "serve" as the default argument; run uvicorn on port 8080 either way.
ENTRYPOINT ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-8080}"]
