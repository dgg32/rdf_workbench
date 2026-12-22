"""The server has no login, so it must serve nothing but the UI and must answer to local host names only."""
import pytest
from conftest import local_client
from fastapi.testclient import TestClient

from rdf_workbench.app import WEB_DIST, create_app

INDEX = (WEB_DIST / "index.html").read_text()


@pytest.mark.parametrize("path", ["//etc/hosts", "/%2Fetc/hosts", "/%2e%2e/%2e%2e/pyproject.toml", "/..%2f..%2fpyproject.toml"])
def test_files_outside_the_ui_are_not_served(path):
    r = local_client(create_app()).get("http://127.0.0.1" + path)
    assert r.text == INDEX


def test_ui_files_are_still_served():
    c = local_client(create_app())
    assert c.get("/").text == INDEX
    assert c.get("/favicon.svg").text == (WEB_DIST / "favicon.svg").read_text()


@pytest.mark.parametrize("path", ["/", "/api/project", "/api/fs/list"])
def test_foreign_host_names_are_refused(path):
    assert TestClient(create_app(), base_url="http://evil.example").get(path).status_code == 400
    assert TestClient(create_app(), base_url="http://localhost:8765").get(path).status_code == 200
