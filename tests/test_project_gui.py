"""Open / create projects from the GUI: project creation, role guessing, folder listing."""
import shutil

from conftest import FIXTURE, local_client

from rdf_workbench.app import create_app
from rdf_workbench.project import guess_role


def test_guess_role():
    assert [guess_role(n) for n in ("ontology.ttl", "vocabulary.ttl", "data.ttl", "shapes.ttl",
                                     "my-taxonomy.ttl", "model.owl", "constraints.ttl")] == [
        "ontology", "vocabulary", "data", "shapes", "vocabulary", "ontology", "shapes"]


def test_create_project_from_a_folder_of_files(tmp_path):
    folder = tmp_path / "fresh"
    shutil.copytree(FIXTURE, folder)
    (folder / "project.toml").unlink()
    c = local_client(create_app())  # started without a project
    assert c.get("/api/project").json() is None
    info = c.post("/api/project/create", json={"path": str(folder), "name": "Fresh"}).json()
    assert info["name"] == "Fresh"
    roles = {g["file"]: (g["role"], g["iri"]) for g in info["graphs"]}
    assert roles == {
        "data.ttl": ("data", "urn:graph:data"), "ontology.ttl": ("ontology", "urn:graph:ontology"),
        "shapes.ttl": ("shapes", "urn:graph:shapes"), "vocabulary.ttl": ("vocabulary", "urn:graph:vocabulary")}
    # the new project works straight away: acceptance check 2 holds
    rep = c.post("/api/shacl/validate").json()
    assert rep["total"] == 5 and rep["focus_count"] == 4
    # creating again in the same folder is refused
    assert c.post("/api/project/create", json={"path": str(folder)}).status_code == 400


def test_create_empty_project_in_a_new_folder(tmp_path):
    c = local_client(create_app())
    info = c.post("/api/project/create", json={"path": str(tmp_path / "a" / "b"), "add_files": False}).json()
    assert info["name"] == "b" and info["graphs"] == []
    assert (tmp_path / "a" / "b" / "project.toml").exists()


def test_open_another_project(client, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(FIXTURE, other)
    info = client.post("/api/project/open", json={"path": str(other)}).json()
    assert info["root"] == str(other.resolve())
    assert client.post("/api/project/open", json={"path": str(tmp_path)}).status_code == 400  # no project.toml


def test_folder_listing(client, project_dir):
    d = client.get("/api/fs/list", params={"path": str(project_dir.parent)}).json()
    entry = next(x for x in d["dirs"] if x["name"] == project_dir.name)
    assert entry["is_project"] is True
    inside = client.get("/api/fs/list", params={"path": str(project_dir)}).json()
    assert inside["is_project"] is True and inside["parent"] == str(project_dir.parent.resolve())
    assert {f["name"]: f["role"] for f in inside["rdf_files"]}["shapes.ttl"] == "shapes"
    assert {x["name"] for x in inside["dirs"]} >= {"queries", "examples"}
    # a path that does not exist yet (a new project folder) lists the nearest existing folder
    up = client.get("/api/fs/list", params={"path": str(project_dir / "new" / "deeper")}).json()
    assert up["path"] == str(project_dir.resolve())


def test_projects_exist_for_pruning_recents(client, project_dir, tmp_path):
    r = client.post("/api/fs/projects", json={"paths": [str(project_dir), str(tmp_path), str(tmp_path / "gone")]}).json()
    assert r == {str(project_dir): True, str(tmp_path): False, str(tmp_path / "gone"): False}
