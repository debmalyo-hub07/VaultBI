"""CLI dev runner so backend works cleanly from repo root or backend/ subdirectory."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn


def run_dev_server() -> None:
    backend_dir = str(Path(__file__).resolve().parents[1])
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        reload_dirs=[backend_dir],
        app_dir=backend_dir,
    )


if __name__ == "__main__":
    run_dev_server()
