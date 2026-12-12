import os
from pathlib import Path

import pytest

from app import environment


def test_project_env_is_independent_of_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "project"
    module_directory = project / "backend" / "app"
    module_directory.mkdir(parents=True)
    (project / "pyproject.toml").touch()
    (project / ".env").write_text(
        "VAULTBI_ENV_TEST_LOADED=from-workspace\nVAULTBI_ENV_TEST_OVERRIDE=from-workspace\n",
        encoding="utf-8",
    )
    (module_directory.parent / ".env").write_text("VAULTBI_ENV_TEST_LOADED=from-backend\n", encoding="utf-8")
    monkeypatch.setattr(environment, "__file__", str(module_directory / "environment.py"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    monkeypatch.setenv("VAULTBI_ENV_TEST_LOADED", "")
    monkeypatch.delenv("VAULTBI_ENV_TEST_LOADED")
    monkeypatch.setenv("VAULTBI_ENV_TEST_OVERRIDE", "from-process")

    environment.load_project_environment()

    assert os.environ["VAULTBI_ENV_TEST_LOADED"] == "from-workspace"
    assert os.environ["VAULTBI_ENV_TEST_OVERRIDE"] == "from-process"
