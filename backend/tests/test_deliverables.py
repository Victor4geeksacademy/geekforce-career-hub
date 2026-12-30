"""Deliverables: CV, LinkedIn and GitHub. Invented people only, and a simulated Notion."""
import io
import json

import httpx
import pytest
from pypdf import PdfWriter
from sqlalchemy import select

from app.auth import hash_password
from app.config import settings
from app.models import (AuditLog, Deliverable, DeliverableEvent, DeliverableFile, Notification, PointsEvent, ProfileTask,
                        Student, User)
from app.services import deliverables_notion as DN
from app.services.notion import NotionClient

from .conftest import auth

A = "/api/v1"


def pdf(pages: int = 1, password: str | None = None) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(200, 200)
    if password:
        w.encrypt(password)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def send_cv(client, user, sid="me", data=None, final=True, name="cv.pdf"):
    return client.post(f"{A}/students/{sid}/deliverables/cv", headers=auth(user),
                       files={"file": (name, data or pdf(), "application/pdf")}, data={"final": str(final).lower()})


def send_link(client, user, kind, url, sid="me", final=True):
    return client.post(f"{A}/students/{sid}/deliverables/{kind}", headers=auth(user), json={"url": url, "final": final})


def current(r, kind):
    assert r.status_code < 300, r.text
    return r.json()["items"][kind]["current"]


class FakeNotion:
    """The few Notion endpoints the copy uses. Like the real one, a files update replaces the whole list."""

    def __init__(self, props, lose_files=False, fail=None):
        self.props, self.lose_files, self.fail = props, lose_files, fail
        self.calls, self.uploads = [], {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/v1")
        self.calls.append((req.method, path))
        if self.fail:
            return httpx.Response(self.fail, json={"message": "no"})
        if path == "/file_uploads":
            fid = f"up{len(self.uploads) + 1}"
            self.uploads[fid] = json.loads(req.content)["filename"]
            return httpx.Response(200, json={"id": fid, "status": "pending"})
        if path.endswith("/send"):
            assert req.headers["content-type"].startswith("multipart/form-data")
            assert req.headers["authorization"] == "Bearer fake"
            assert b"%PDF-" in req.read()
            return httpx.Response(200, json={"id": path.split("/")[2], "status": "uploaded"})
        if req.method == "PATCH":
            for col, val in json.loads(req.content)["properties"].items():
                if "files" in val:
                    new = [{"name": f["name"], "type": "file", "file": {"url": "https://files.example/x"}}
                           if f["type"] == "file_upload" else f for f in val["files"]]
                    self.props[col]["files"] = new[-1:] if self.lose_files else new
                else:
                    self.props[col].update(val)
        return httpx.Response(200, json={"id": "page-1", "properties": self.props})

    @property
    def writes(self):
        return [c for c in self.calls if c[0] == "PATCH"]


def tracker(cv=(), linkedin=None, github=False):
    p = {"CV File": {"type": "files", "files": list(cv)}, "LinkedIn": {"type": "url", "url": linkedin}}
    if github:
        p["Github profile"] = {"type": "url", "url": None}
    return p


@pytest.fixture()
def notion(monkeypatch, db, people):
    """Turn the copy on, against a simulated Notion."""
    def on(props, **kw):
        fake = FakeNotion(props, **kw)
        monkeypatch.setattr(settings, "notion_write_token", "fake")
        monkeypatch.setattr(DN, "client", lambda: NotionClient("fake", transport=httpx.MockTransport(fake)))
        people["student"].notion_page_id = "page-1"
        db.commit()
        return fake
    return on


# ── submitting ──

def test_student_submits_and_team_approves(client, db, people):
    stu, adv = people["student_user"], people["advisor"]
    d = current(send_cv(client, stu, name="../My CV (final).pdf"), "cv")
    assert (d["status"], d["version"], d["filename"]) == ("waiting_team", 1, "My CV (final).pdf")
    assert db.scalar(select(Notification).where(Notification.user_id == adv.id)).link == f"/staff/documents/{people['student'].id}"
    d = current(client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(adv)), "cv")
    assert d["status"] == "approved" and d["student_ok_at"] and d["team_ok_by"] == adv.name
    assert d["notion"]["status"] is None  # the copy to Notion is off by default
    db.expire_all()
    assert db.scalar(select(ProfileTask).where(ProfileTask.task == "cv"))
    assert len(db.scalars(select(PointsEvent).where(PointsEvent.event_type == "profile_task")).all()) == 1
    assert db.scalar(select(AuditLog).where(AuditLog.action == "deliverable_approved"))


def test_student_must_confirm_it_is_final(client, people):
    stu = people["student_user"]
    assert send_cv(client, stu, final=False).status_code == 422
    assert send_link(client, stu, "github", "github.com/maria-demo", final=False).status_code == 422


def test_team_version_needs_the_students_yes(client, db, people):
    stu, adv, sid = people["student_user"], people["advisor"], people["student"].id
    first = current(send_cv(client, stu), "cv")
    d = current(send_cv(client, adv, sid, pdf(2)), "cv")
    assert (d["status"], d["version"]) == ("waiting_student", 2)
    assert db.get(Deliverable, first["id"]).status == "replaced"
    assert client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(adv)).status_code == 409
    assert client.post(f"{A}/deliverables/{d['id']}/confirm", headers=auth(adv)).status_code == 403
    assert client.post(f"{A}/deliverables/{d['id']}/confirm", headers=auth(people["admin"])).status_code == 403
    assert current(client.post(f"{A}/deliverables/{d['id']}/confirm", headers=auth(stu)), "cv")["status"] == "approved"


def test_team_upload_is_not_student_activity(client, db, people):
    send_cv(client, people["advisor"], people["student"].id)
    db.expire_all()
    assert db.get(Student, people["student"].id).last_activity_at is None


def test_changes_requested_then_new_version_keeps_history(client, db, people):
    stu, adv = people["student_user"], people["advisor"]
    d = current(send_link(client, stu, "github", "github.com/maria-demo"), "github")
    url = f"{A}/advisor/deliverables/{d['id']}/request-changes"
    assert client.post(url, headers=auth(adv), json={"note": "   "}).status_code == 422
    assert current(client.post(url, headers=auth(adv), json={"note": "Add a photo"}), "github")["note"] == "Add a photo"
    assert client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(adv)).status_code == 409
    r = send_link(client, stu, "github", "github.com/maria-demo")  # same link again is fine after fixing the profile
    g = r.json()["items"]["github"]
    assert [v["version"] for v in g["versions"]] == [2, 1]
    assert [v["status"] for v in g["versions"]] == ["waiting_team", "changes_requested"]
    assert {(h["kind"], h["version"], h["by"]) for h in g["history"]} == {
        ("submitted", 1, stu.name), ("changes_requested", 1, adv.name), ("submitted", 2, stu.name)}


def test_approved_version_survives_a_new_one(client, people):
    stu, adv = people["student_user"], people["advisor"]
    d = current(send_link(client, stu, "linkedin", "linkedin.com/in/maria-demo"), "linkedin")
    client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(adv))
    assert send_link(client, stu, "linkedin", "https://es.linkedin.com/in/maria-demo/").status_code == 409  # same profile
    li = send_link(client, stu, "linkedin", "linkedin.com/in/maria-new").json()["items"]["linkedin"]
    assert li["current"]["version"] == 2 and li["approved"]["version"] == 1


@pytest.mark.parametrize("kind,raw,ok", [
    ("linkedin", "https://www.linkedin.com/in/maria-demo?utm=x", "https://www.linkedin.com/in/maria-demo"),
    ("linkedin", "mx.linkedin.com/in/maria-demo/es", "https://www.linkedin.com/in/maria-demo"),
    ("linkedin", "https://linkedin.com.evil.io/in/maria", None),
    ("linkedin", "https://www.linkedin.com/company/demo", None),
    ("linkedin", "javascript:alert(1)//linkedin.com/in/x", None),
    ("github", "github.com/Maria-Demo/", "https://github.com/Maria-Demo"),
    ("github", "https://github.com/maria-demo/my-repo", None),
    ("linkedin", "https://www.linkedin.com/in/%2e%2e", None),
    ("github", "https://github.com/settings", None),
    ("github", "https://github.com/security", None),
    ("github", "https://user@github.com/maria", None),
    ("github", "https://gitlab.com/maria-demo", None),
    ("github", "https://[bad/maria", None),
])
def test_links(client, people, kind, raw, ok):
    r = send_link(client, people["student_user"], kind, raw)
    if ok:
        assert current(r, kind)["url"] == ok
    else:
        assert r.status_code == 422


def test_pdf_checks(client, db, people):
    stu = people["student_user"]
    assert send_cv(client, stu, data=b"PK\x03\x04 a word file").status_code == 422
    assert send_cv(client, stu, data=b"%PDF-1.7 broken").status_code == 422
    assert send_cv(client, stu, data=pdf(password="x")).status_code == 422
    assert send_cv(client, stu, data=b"%PDF-" + b"0" * (5 * 1024 * 1024)).status_code == 413
    data = pdf()
    d = current(send_cv(client, stu, data=data), "cv")
    assert send_cv(client, stu, data=data).status_code == 409
    r = client.get(f"{A}/deliverables/{d['id']}/file", headers=auth(stu))
    assert r.content == data and r.headers["content-disposition"].startswith("attachment")


def test_a_new_submission_never_buries_an_approval(client, db, people):
    """The team approves v1 in another session after this one read it: v1 must stay approved."""
    from app import deliverables as D
    from app.db import SessionLocal
    d = current(send_link(client, people["student_user"], "github", "github.com/maria-demo"), "github")
    stale = db.get(Deliverable, d["id"])  # this session now remembers "waiting_team"
    db.rollback()
    with SessionLocal() as other:
        o = other.get(Deliverable, d["id"])
        D.team_approve(other, other.get(Student, o.student_id), o, other.get(User, people["advisor"].id))
        other.commit()
    st = db.get(Student, people["student"].id)
    D.submit(db, st, db.get(User, people["student_user"].id), "github", url="https://github.com/maria-two")
    db.commit()
    db.refresh(stale)
    assert stale.status == "approved"


# ── who can see and do what ──

def test_permissions(client, db, people):
    other = User(email="other@test.io", name="Other Student", role="student", password_hash=hash_password("secret123"))
    adv2 = User(email="adv2@test.io", name="Other Advisor", role="advisor", password_hash=hash_password("secret123"))
    db.add_all([other, adv2])
    db.flush()
    db.add(Student(user_id=other.id))
    db.commit()
    stu = people["student_user"]
    d = current(send_cv(client, stu), "cv")
    for u in (other, adv2):
        assert client.get(f"{A}/deliverables/{d['id']}/file", headers=auth(u)).status_code == 403
        assert client.get(f"{A}/students/{people['student'].id}/deliverables", headers=auth(u)).status_code == 403
        assert client.post(f"{A}/deliverables/{d['id']}/confirm", headers=auth(u)).status_code == 403
    assert client.get(f"{A}/deliverables/{d['id']}/file").status_code == 401
    assert client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(adv2)).status_code == 403
    assert client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(stu)).status_code == 403
    assert client.get(f"{A}/advisor/deliverables", headers=auth(stu)).status_code == 403
    assert client.get(f"{A}/advisor/deliverables", headers=auth(adv2)).json()["items"] == []
    assert "notion" not in client.get(f"{A}/students/me/deliverables", headers=auth(stu)).json()["items"]["cv"]["current"]


def test_team_list_shows_who_is_missing(client, people):
    send_link(client, people["student_user"], "github", "github.com/maria-demo")
    items = client.get(f"{A}/advisor/deliverables", headers=auth(people["advisor"])).json()["items"]
    assert {k: v["status"] for k, v in items[0]["docs"].items()} == {
        "cv": "missing", "linkedin": "missing", "github": "waiting_team"}


def test_permanent_delete_removes_the_files(client, db, people):
    send_cv(client, people["student_user"])
    r = client.post(f"{A}/admin/users/{people['student_user'].id}/remove", headers=auth(people["admin"]), json={"permanent": True})
    assert r.status_code == 200, r.text
    db.expire_all()
    for t in (Deliverable.id, DeliverableFile.deliverable_id, DeliverableEvent.id):
        assert db.scalars(select(t)).all() == []


# ── copy to Notion (simulated) ──

def approve(client, people, kind="cv", url=None):
    stu = people["student_user"]
    d = current(send_cv(client, stu) if kind == "cv" else send_link(client, stu, kind, url), kind)
    return current(client.post(f"{A}/advisor/deliverables/{d['id']}/approve", headers=auth(people["advisor"])), kind)


def test_notion_cv_is_added_next_to_the_old_one(client, people, notion):
    old = [{"name": "old.pdf", "type": "file", "file": {"url": "https://files.example/old", "expiry_time": "2027-01-01T00:00:00Z"}},
           {"name": "link", "type": "external", "external": {"url": "https://drive.example/cv"}}]
    fake = notion(tracker(cv=old))
    d = approve(client, people)
    assert d["notion"]["status"] == "saved"
    files = fake.props["CV File"]["files"]
    assert files[:2] == old and files[2]["name"].endswith("- v1.pdf") and len(files) == 3
    client.post(f"{A}/advisor/deliverables/{d['id']}/notion", headers=auth(people["advisor"]))
    assert len(fake.props["CV File"]["files"]) == 3 and len(fake.writes) == 1  # retrying doesn't duplicate


def test_notion_nothing_is_sent_before_approval(client, people, notion):
    fake = notion(tracker())
    send_cv(client, people["student_user"])
    send_cv(client, people["advisor"], people["student"].id, pdf(2))
    assert fake.calls == []


def test_notion_reports_a_lost_file(client, people, notion):
    notion(tracker(cv=[{"name": "old.pdf", "type": "external", "external": {"url": "https://x.example"}}]), lose_files=True)
    d = approve(client, people)
    assert d["status"] == "approved" and d["notion"]["status"] == "check"
    # a retry must not turn the warning into "already there"
    assert client.post(f"{A}/advisor/deliverables/{d['id']}/notion", headers=auth(people["advisor"])).status_code == 409


def test_notion_file_added_during_the_upload_is_kept(client, people, notion, monkeypatch):
    fake = notion(tracker())
    real = DN._upload

    def slow(nc, name, data):
        fake.props["CV File"]["files"].append({"name": "by hand.pdf", "type": "external", "external": {"url": "https://x.example"}})
        return real(nc, name, data)
    monkeypatch.setattr(DN, "_upload", slow)
    assert approve(client, people)["notion"]["status"] == "saved"
    assert [f["name"] for f in fake.props["CV File"]["files"]][0] == "by hand.pdf" and len(fake.props["CV File"]["files"]) == 2


def test_notion_unknown_file_type_is_left_alone(client, people, notion):
    fake = notion(tracker(cv=[{"name": "odd", "type": "mystery"}]))
    assert approve(client, people)["notion"]["status"] == "different_value" and fake.writes == []


@pytest.mark.parametrize("before,status,writes", [
    (None, "saved", 1), ("https://linkedin.com/in/maria-demo/", "already_there", 0),
    ("https://linkedin.com/in/someone-else", "different_value", 0)])
def test_notion_linkedin_is_never_overwritten(client, people, notion, before, status, writes):
    fake = notion(tracker(linkedin=before))
    d = approve(client, people, "linkedin", "linkedin.com/in/maria-demo")
    assert d["notion"]["status"] == status and len(fake.writes) == writes
    assert fake.props["LinkedIn"]["url"] == (before or "https://www.linkedin.com/in/maria-demo")


def test_notion_github_waits_for_the_column(client, people, notion):
    fake = notion(tracker())
    d = approve(client, people, "github", "github.com/maria-demo")
    assert d["notion"]["status"] == "no_field" and fake.writes == []
    fake.props.update(tracker(github=True))  # the team adds the column; retry works
    r = client.post(f"{A}/advisor/deliverables/{d['id']}/notion", headers=auth(people["advisor"]))
    assert current(r, "github")["notion"]["status"] == "saved"
    assert fake.props["Github profile"]["url"] == "https://github.com/maria-demo"


def test_notion_failure_keeps_the_approval(client, people, notion):
    notion(tracker(), fail=403)
    d = approve(client, people)
    assert d["status"] == "approved" and d["notion"]["status"] == "error" and "permission" in d["notion"]["detail"]
