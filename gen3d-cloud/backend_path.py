"""Shared sys.path setup for gen3d-cloud.

The cloud service reuses the proven backend modules (glb.py, ue.py,
llm_client.py, deepseek_client.py, nim_client.py) instead of duplicating
them. In the local repo they live in ../backend/; in the Docker image
they are copied to /app/backend/ next to /app/gen3d-cloud/, so the same
relative layout works in both places.
"""
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if BACKEND_DIR.is_dir() and str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Docker layout fallback: /app/backend when this package is /app/gen3d-cloud.
DOCKER_BACKEND = Path("/app/backend")
if not BACKEND_DIR.is_dir() and DOCKER_BACKEND.is_dir() and str(DOCKER_BACKEND) not in sys.path:
    sys.path.insert(0, str(DOCKER_BACKEND))

GEN3D_DATA_DIR = Path(os.environ.get("GEN3D_DATA_DIR", Path(__file__).resolve().parent / "data"))
