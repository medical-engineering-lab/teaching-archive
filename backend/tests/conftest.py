"""测试环境配置。

必须在导入 app 之前设置环境变量，配置校验在应用创建时执行。
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_STORAGE = Path(tempfile.gettempdir()) / "tams-test-storage"

os.environ["ENVIRONMENT"] = "test"
os.environ["LOG_JSON"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["STORAGE_ROOT"] = str(_STORAGE)
# 测试不依赖真实数据库，健康检查允许返回 degraded
os.environ["DATABASE_URL"] = "postgresql+asyncpg://tams:tams@127.0.0.1:1/tams_test"
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"

from app.core.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def settings():
    return get_settings()
