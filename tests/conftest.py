"""Isolated test fixtures. Real host loading runs in a separate interpreter."""

import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from yun.db import Database

if "astrbot.api" not in sys.modules:
    host = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = Mock()
    host.api = api
    sys.modules["astrbot"] = host
    sys.modules["astrbot.api"] = api


@pytest.fixture
async def db(tmp_path: Path):
    """Always close test workers, including when assertions fail."""
    store = Database(tmp_path)
    await store.open()
    try:
        yield store
    finally:
        await store.close()
