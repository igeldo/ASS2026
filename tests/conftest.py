"""Gemeinsame pytest-Fixtures für die Test-Suite der German Invoice OCR API."""

import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture
def client() -> TestClient:
    """Stellt einen FastAPI-Testclient für die zu testende Anwendung bereit."""
    return TestClient(app)
