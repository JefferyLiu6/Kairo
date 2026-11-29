"""The API schema and its docs pages are off unless API_DOCS asks for them."""
from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kairo.api.app import api_schema_url, app

_PAGES = ["/openapi.json", "/docs", "/redoc"]


def _client(raw: str) -> TestClient:
    return TestClient(FastAPI(openapi_url=api_schema_url(raw)))


@pytest.mark.parametrize("raw", ["", "  ", "false", "0", "no", "off", "anything"])
@pytest.mark.parametrize("page", _PAGES)
def test_schema_and_docs_are_off_by_default(raw: str, page: str):
    assert _client(raw).get(page).status_code == 404


@pytest.mark.parametrize("raw", ["true", "TRUE", " 1 ", "yes"])
@pytest.mark.parametrize("page", _PAGES)
def test_schema_and_docs_are_served_when_asked_for(raw: str, page: str):
    assert _client(raw).get(page).status_code == 200


def test_the_app_follows_the_setting():
    assert app.openapi_url == api_schema_url(os.environ.get("API_DOCS", ""))
