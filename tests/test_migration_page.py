"""The guided Migration page: role gating, the demo flow through the real routes, and the downloads."""
import asyncio

import httpx
import pytest

pytestmark = pytest.mark.sqlite_only


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import control_plane.db as cdb
    import ui.app as app_module
    import ui.state as state_module
    monkeypatch.setattr(cdb, "DB_PATH", tmp_path / "t.db")
    cdb.init_db()
    monkeypatch.setattr(state_module, "SOURCE_UPLOAD_ROOT", tmp_path / "uploads")
    store = state_module.WorkspaceStateStore()
    store.questionnaire_data["migration_id"] = "MIG-PAGE"
    monkeypatch.setattr(app_module, "state_store", store)
    monkeypatch.setitem(app_module.session_mgr.active_sessions, "sid", {"email": "t@example.invalid", "name": "Analyst One", "role": "Migration Analyst"})

    def call(role, method, path, data=None, files=None):
        app_module.session_mgr.active_sessions["sid"]["role"] = role

        async def go():
            transport = httpx.ASGITransport(app=app_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies={"session_id": "sid"}) as c:
                return await c.request(method, path, data=data, files=files, follow_redirects=False, headers={"accept": "text/html"})
        return asyncio.run(go())
    return call


def test_the_page_opens_empty_and_offers_the_demo(client):
    r = client("Migration Analyst", "GET", "/migration")
    assert r.status_code == 200 and "Guided migration" in r.text and "Load the demo" in r.text and 'data-testid="analyze"' in r.text


def test_the_platform_admin_never_sees_migration_data(client):
    assert client("Platform Admin", "GET", "/migration").status_code in (303, 403)


def test_roles_gate_every_action(client):
    for role in ("Domain SME", "Validation Specialist"):
        assert "may+not+perform" in client(role, "POST", "/api/migration/demo").headers["location"]
        assert "may+not+perform" in client(role, "POST", "/api/migration/analyze").headers["location"]
    assert "may+not+perform" in client("Domain SME", "POST", "/api/migration/rules/approve-all").headers["location"]
    assert "may+not+perform" in client("Domain SME", "POST", "/api/migration/run").headers["location"]


def test_the_demo_runs_through_the_page_and_the_downloads_work(client):
    me = "Migration Analyst"
    assert "notice=" in client(me, "POST", "/api/migration/demo").headers["location"]
    page = client(me, "GET", "/migration").text
    assert "accounts.csv" in page and "migration_notes.txt" in page and "Saved model response" in page
    assert "error=" in client(me, "POST", "/api/migration/run").headers["location"]            # nothing approved yet
    assert "notice=" in client(me, "POST", "/api/migration/analyze").headers["location"]
    review = client(me, "GET", "/migration").text
    assert "TARGET_ACCOUNT" in review and "Approve all 57" in review and "line " in review      # rules carry the line they came from
    assert "notice=" in client(me, "POST", "/api/migration/rules/approve-all").headers["location"]
    page = client(me, "GET", "/migration").text
    import re
    first = re.search(r"/api/migration/rules/([^/]+)/decision", page).group(1)
    assert "error=" in client(me, "POST", f"/api/migration/rules/{first}/decision", {"decision": "REJECTED"}).headers["location"]   # a rejection needs a note
    for rid in set(re.findall(r"/api/migration/rules/([^/]+)/decision", page)):
        client(me, "POST", f"/api/migration/rules/{rid}/decision", {"decision": "APPROVED", "note": "Same meaning by name; checked"})

    assert "notice=" in client(me, "POST", "/api/migration/run").headers["location"]
    page = client(me, "GET", "/migration").text
    assert "Waiting on the vendor" in page and "vendor-request.csv" in page
    req = client(me, "GET", "/migration/download/vendor-request.csv")
    assert req.status_code == 200 and req.text.startswith("ACCT_NO,BRANCH_CD") and "attachment" in req.headers["content-disposition"]

    assert "notice=" in client(me, "POST", "/api/migration/vendor-demo").headers["location"]
    assert "notice=" in client(me, "POST", "/api/migration/run").headers["location"]
    page = client(me, "GET", "/migration").text
    assert "Results of run #2" in page and "identical" in page and "differ" not in page.split("Results of run")[1].split("Set aside")[0]
    assert "XYZ" in page and "MDL-THEM" in page                                                   # the planted problems are listed with reasons
    acc = client(me, "GET", "/migration/download/TARGET_ACCOUNT.csv")
    assert acc.text.splitlines()[0].startswith("ACCOUNT_ID") and len(acc.text.splitlines()) == 122
    assert client(me, "GET", "/migration/download/exceptions.csv").text.startswith("KIND,TABLE")
    assert client(me, "GET", "/migration/download/NOPE.csv").status_code == 404
    assert client(me, "GET", "/migration/download/..%2Fx.csv").status_code == 404


def test_uploads_through_the_page_are_checked(client):
    me = "Migration Analyst"
    ok = client(me, "POST", "/api/migration/files", files=[("files", ("sample.csv", b"A,B\n1,2\n", "text/csv"))])
    assert "notice=" in ok.headers["location"]
    bad = client(me, "POST", "/api/migration/files", files=[("files", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert "error=" in bad.headers["location"]
    assert "sample.csv" in client(me, "GET", "/migration").text
    assert "notice=" in client(me, "POST", "/api/migration/files/remove", {"name": "sample.csv"}).headers["location"]


def test_loading_the_target_checks_what_was_written(client, tmp_path):
    me = "Migration Analyst"
    client(me, "POST", "/api/migration/demo", {"with_vendor": "1"})
    client(me, "POST", "/api/migration/analyze")
    client(me, "POST", "/api/migration/rules/approve-all")
    import re
    for rid in set(re.findall(r"/api/migration/rules/([^/]+)/decision", client(me, "GET", "/migration").text)):
        client(me, "POST", f"/api/migration/rules/{rid}/decision", {"decision": "APPROVED", "note": "checked"})
    assert "error=" in client(me, "POST", "/api/migration/load-target").headers["location"]       # nothing run yet
    client(me, "POST", "/api/migration/run")
    assert "may+not+perform" in client("Validation Specialist", "POST", "/api/migration/load-target").headers["location"]
    assert "notice=" in client(me, "POST", "/api/migration/load-target").headers["location"]
    page = client(me, "GET", "/migration").text
    assert "every check passed" in page and "TARGET_ACCOUNT" in page and "exists in TARGET_CLIENT" in page
    assert (tmp_path / "dm_demo.db").exists() and not (tmp_path / "dm_demo.db").samefile(tmp_path / "t.db")   # a separate database
