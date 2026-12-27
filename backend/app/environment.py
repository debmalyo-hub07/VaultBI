"""Load local workspace settings without replacing process-level configuration."""

import os
from pathlib import Path

from dotenv import load_dotenv


def load_project_environment() -> None:
    if os.getenv("APP_ENV", "development").strip().lower() not in {"development", "test"}:
        return
    project_root = Path(__file__).resolve().parents[2]
    if (project_root / "pyproject.toml").is_file():
        load_dotenv(dotenv_path=project_root / ".env", override=False)
