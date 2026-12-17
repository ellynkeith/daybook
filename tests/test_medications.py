"""Daily vs as-needed medications, through the demo login (no database)."""
import base64
import importlib
import io
import zipfile

import pytest
from fastapi.testclient import TestClient


def basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "famPW")
    monkeypatch.setenv("DEMO_PASSWORD", "demo")
    monkeypatch.setenv("VIEWER_PASSWORD", "viewPW")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import auth, demo_store, routes, main
    for m in (auth, demo_store, routes, main):
        importlib.reload(m)
    c = TestClient(main.app)
    c.headers.update(basic("demo", "demo"))
    return c


def meds(c):
    return {m["name"]: m for m in c.get("/api/medications").json()}


def test_list_says_which_are_as_needed(demo):
    m = meds(demo)
    assert m["allergy syrup"]["as_needed"] is True
    assert m["am meds"]["as_needed"] is False


def test_switch_schedule_both_ways(demo):
    r = demo.post("/api/medications/schedule", json={"name": "Vitamin D", "as_needed": True})
    assert r.status_code == 200
    assert meds(demo)["vitamin d"]["as_needed"] is True
    demo.post("/api/medications/schedule", json={"name": "vitamin d", "as_needed": False})
    assert meds(demo)["vitamin d"]["as_needed"] is False


def test_unknown_med_is_404(demo):
    r = demo.post("/api/medications/schedule", json={"name": "nope", "as_needed": True})
    assert r.status_code == 404


def test_read_only_login_cannot_change_it(demo):
    r = demo.post("/api/medications/schedule", json={"name": "am meds", "as_needed": True},
                  headers=basic("viewer", "viewPW"))
    assert r.status_code == 403


def test_export_includes_medication_list(demo):
    z = zipfile.ZipFile(io.BytesIO(demo.get("/api/export").content))
    text = z.read("medications.csv").decode("utf-8-sig")
    assert text.splitlines()[0] == "name,active,as_needed"
    assert "allergy syrup,true,true" in text


def test_insights_ignore_as_needed_comings_and_goings(demo):
    def allergy_changes():
        changes = demo.get("/api/insights").json()["phase"]["med_changes"]
        return [c for c in changes if "allergy" in c["drug"]]
    assert allergy_changes() == []
    # The same doses, read as a daily med, look like it started and stopped.
    demo.post("/api/medications/schedule", json={"name": "allergy syrup", "as_needed": False})
    assert allergy_changes() != []
