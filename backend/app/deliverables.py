"""Rules for student deliverables (CV, LinkedIn, GitHub).

A version is approved only when BOTH the student and the career team said yes:
  - the student submits (that is their yes) → the team approves or asks for changes;
  - the team uploads a corrected version (that is their yes) → the student confirms it.
A new version never edits the previous one: an open version becomes "replaced", an approved one stays approved.
"""
import re
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import engine, events
from .i18n import M
from .models import AuditLog, Deliverable, DeliverableEvent, DeliverableFile, Student, User
from .notify import alert_advisor, notify_student
from .timeutil import now_utc

KINDS = ("cv", "linkedin", "github")
LABEL = {"cv": "CV", "linkedin": "LinkedIn", "github": "GitHub"}
OPEN = ("waiting_team", "waiting_student")
MAX_PDF = 5 * 1024 * 1024
# github.com/<word> pages that aren't a person's profile
_GITHUB_PAGES = {"about", "apps", "collections", "dashboard", "enterprise", "explore", "features", "join", "login",
                 "marketplace", "new", "notifications", "orgs", "pricing", "search", "security", "settings", "signup", "sponsors",
                 "topics", "trending", "users"}


def clean_url(kind: str, raw: str) -> str:
    """The profile link in one canonical form. 422 if it isn't a personal LinkedIn / GitHub profile.
    Only checks the shape: nobody opens the page from here."""
    raw = (raw or "").strip()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        host, port, u = "", None, None
    parts = [p for p in u.path.split("/") if p] if u else []
    if u and u.scheme in ("http", "https") and port in (None, 80, 443) and not u.username:
        if kind == "linkedin" and (host == "linkedin.com" or host.endswith(".linkedin.com")) \
                and len(parts) >= 2 and parts[0].lower() == "in" and re.fullmatch(r"[\w\-.]{2,120}", unquote(parts[1])) \
                and unquote(parts[1]).strip("."):
            return f"https://www.linkedin.com/in/{parts[1]}"
        if kind == "github" and host in ("github.com", "www.github.com") and len(parts) == 1 \
                and parts[0].lower() not in _GITHUB_PAGES and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", parts[0]):
            return f"https://github.com/{parts[0]}"
    if kind == "linkedin":
        raise HTTPException(422, "Paste your LinkedIn profile link. It looks like linkedin.com/in/your-name")
    raise HTTPException(422, "Paste your GitHub profile link, not a repository. It looks like github.com/your-user")


def check_pdf(data: bytes) -> None:
    if len(data) > MAX_PDF:
        raise HTTPException(413, "That file is over 5 MB.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(422, "Upload your CV as a PDF file.")
    import io

    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        ok = not reader.is_encrypted and len(reader.pages) > 0
    except Exception:  # noqa: BLE001 — any parser failure means we can't trust the file
        ok = False
    if not ok:
        raise HTTPException(422, "We couldn't open that PDF. Export it again without a password and retry.")


def log(db: DB, d: Deliverable, kind: str, user: User | None, detail: str | None = None) -> None:
    db.add(DeliverableEvent(deliverable_id=d.id, kind=kind, actor_id=user.id if user else None, detail=detail,
                            created_at=now_utc()))


def latest(db: DB, student_id: str, kind: str) -> Deliverable | None:
    return db.scalar(select(Deliverable).where(Deliverable.student_id == student_id, Deliverable.kind == kind)
                     .order_by(Deliverable.version.desc()).limit(1))


def lock_student(db: DB, st: Student) -> None:
    """Every change takes the student first and the version second, so simultaneous clicks queue up instead of
    overwriting each other (a new submission can't bury an approval that just happened)."""
    db.scalar(select(Student.id).where(Student.id == st.id).with_for_update())


def lock(db: DB, d: Deliverable) -> Deliverable:
    """Re-read the row under a lock, to decide on what it says now."""
    return db.scalar(select(Deliverable).where(Deliverable.id == d.id).with_for_update()
                     .execution_options(populate_existing=True))


def submit(db: DB, st: Student, user: User, kind: str, *, url: str | None = None, filename: str | None = None,
           data: bytes | None = None, sha256: str | None = None) -> Deliverable:
    lock_student(db, st)
    prev = latest(db, st.id, kind)
    prev = lock(db, prev) if prev else None
    if prev and prev.status != "changes_requested" and \
            ((url and prev.url == url) or (sha256 and prev.sha256 == sha256)):
        raise HTTPException(409, "This is the same version you already have here.")
    n = (db.scalar(select(func.max(Deliverable.version)).where(
        Deliverable.student_id == st.id, Deliverable.kind == kind)) or 0) + 1
    by_student = user.role == "student"
    now = now_utc()
    d = Deliverable(student_id=st.id, kind=kind, version=n, url=url, filename=filename, sha256=sha256,
                    size=len(data) if data is not None else None, submitted_by=user.id,
                    status="waiting_team" if by_student else "waiting_student",
                    student_ok_at=now if by_student else None, team_ok_at=None if by_student else now,
                    team_ok_by=None if by_student else user.id, created_at=now)
    db.add(d)
    db.flush()
    if data is not None:
        db.add(DeliverableFile(deliverable_id=d.id, data=data))
    if prev and prev.status in OPEN:
        prev.status = "replaced"
        log(db, prev, "replaced", user)
    log(db, d, "submitted", user, url or filename)
    label = LABEL[kind]
    if by_student:
        alert_advisor(db, st, M("{name} submitted their {what}", name=st.user.name, what=label),
                      M("Open it to approve it or ask for changes."), link=f"/staff/documents/{st.id}")
        engine.touch(st)  # a version uploaded by the team isn't student activity
    else:
        notify_student(db, st, type="info", category="advisor", pref_key="documents",
                       title=M("Check the new version of your {what}", what=label),
                       body=M("Your advisor uploaded it. Open it and confirm it if everything is right."), link="/documents")
    return d


def _approved(db: DB, st: Student, d: Deliverable, user: User) -> None:
    """Both said yes."""
    d.status, d.approved_at = "approved", now_utc()
    log(db, d, "approved", user)
    label = LABEL[d.kind]
    engine.complete_profile_task(db, st, d.kind, user)  # Stage 1 checklist + profile points (once)
    db.add(AuditLog(actor_id=user.id, student_id=st.id, action="deliverable_approved",
                    detail=f"{label} version {d.version} approved by the student and the team"))
    events.emit(db, "deliverable_approved", st, {"kind": d.kind, "version": d.version, "url": d.url})


def team_approve(db: DB, st: Student, d: Deliverable, user: User) -> Deliverable:
    lock_student(db, st)
    d = lock(db, d)
    if d.status != "waiting_team":
        raise HTTPException(409, "This version isn't waiting for the team. Reload the page to see the latest one.")
    d.team_ok_at, d.team_ok_by = now_utc(), user.id
    log(db, d, "team_ok", user)
    _approved(db, st, d, user)
    notify_student(db, st, type="success", category="advisor", pref_key="documents",
                   title=M("Your {what} is approved", what=LABEL[d.kind]), body="", link="/documents")
    return d


def student_confirm(db: DB, st: Student, d: Deliverable, user: User) -> Deliverable:
    lock_student(db, st)
    d = lock(db, d)
    if d.status != "waiting_student":
        raise HTTPException(409, "This version isn't waiting for you. Reload the page to see the latest one.")
    d.student_ok_at = now_utc()
    log(db, d, "student_ok", user)
    _approved(db, st, d, user)
    return d


def request_changes(db: DB, st: Student, d: Deliverable, user: User, note: str) -> Deliverable:
    lock_student(db, st)
    d = lock(db, d)
    if d.status not in OPEN:
        raise HTTPException(409, "This version is already closed. Reload the page to see the latest one.")
    d.status, d.note = "changes_requested", note
    log(db, d, "changes_requested", user, note)
    notify_student(db, st, type="info", category="advisor", pref_key="documents",
                   title=M("{name} asked for changes to your {what}", name=user.name.split()[0], what=LABEL[d.kind]),
                   body=note, link="/documents")
    return d
