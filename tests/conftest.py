import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rdf_workbench.app import create_app
from rdf_workbench.project import Project

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "city-library"

LIB = "https://example.org/library/ontology/"
VOC = "https://example.org/library/vocabulary/"
DATA = "https://example.org/library/data/"


def local_client(app) -> TestClient:
    """The app only answers to local host names, so the test client must use one."""
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def project_dir(tmp_path) -> Path:
    """A private copy of the fixture project, so tests never touch fixtures/. The settings that using the
    demo project in the app may change (reasoning, validation mode) are reset to the defaults the tests expect."""
    dst = tmp_path / "city-library"
    shutil.copytree(FIXTURE, dst)
    toml = dst / "project.toml"
    text = re.sub(r"(\[reasoning\][^\[]*?enabled\s*=\s*)\w+", r"\1false", toml.read_text())
    text = re.sub(r'(\[validation\][^\[]*?mode\s*=\s*)"[^"]*"', r'\1"batch"', text)
    text = re.sub(r"(\[validation\][^\[]*?use_inferred\s*=\s*)\w+", r"\1false", text)
    toml.write_text(text)
    return dst


@pytest.fixture
def project(project_dir) -> Project:
    return Project.open(project_dir)


@pytest.fixture
def client(project_dir) -> TestClient:
    return local_client(create_app(project_dir))
