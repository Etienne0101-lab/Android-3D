# Gen3D Cloud — Dockerfile
# Build from the repo root (android-3d/) so ../backend is available:
#   docker build -f gen3d-cloud/Dockerfile -t gen3d-cloud .
FROM python:3.12-slim

WORKDIR /app

# Cloud service code.
COPY gen3d-cloud/ /app/gen3d-cloud/
# Backend modules the cloud service imports (glb/ue/llm_client/
# deepseek_client/nim_client) — copied so the sys.path import in
# backend_path.py works in Docker exactly as it does in the repo.
COPY backend/glb.py backend/ue.py backend/llm_client.py backend/deepseek_client.py backend/nim_client.py /app/backend/

RUN pip install --no-cache-dir -r /app/gen3d-cloud/requirements.txt

ENV PYTHONPATH=/app/gen3d-cloud:/app/backend
ENV STORE_BACKEND=local
ENV GEN3D_DATA_DIR=/app/gen3d-cloud/data

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--app-dir", "/app/gen3d-cloud"]
