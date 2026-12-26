"""Isolate the default application before tests import app.main."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

_folder = TemporaryDirectory()
os.environ.update(
    API_KEY="test-key",
    REVIEWER_KEY="",
    DEMO_MODE="true",
    OPENAI_API_KEY="",
    DATABASE_PATH=str(Path(_folder.name) / "suite.db"),
    LANGSMITH_TRACING="false",
    LANGCHAIN_TRACING_V2="false",
)


def pytest_unconfigure():
    _folder.cleanup()


@pytest.fixture(autouse=True)
def no_provider(monkeypatch):
    def blocked(_settings):
        pytest.fail("Test attempted to reach a model provider")

    monkeypatch.setattr("app.graph._model", blocked)
