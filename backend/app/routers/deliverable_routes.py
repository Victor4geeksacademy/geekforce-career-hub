"""Student deliverables: CV (PDF), LinkedIn and GitHub. Students submit; their advisor approves or asks for changes."""
import hashlib
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import deliverables as D
from ..auth import current_user, require_staff, student_for
from ..db import get_db
from ..models import Deliverable, DeliverableEvent, DeliverableFile, Student, User
from ..serializers import iso
from ..services import deliverables_notion as DN
from ..timeutil import now_utc

router = APIRouter(tags=["deliverables"])


def _dict(d: Deliverable, names: dict, staff: bool) -> dict:
    out = {"id": d.id, "kind": d.kind, "version": d.version, "url": d.url, "filename": d.filename, "size": d.size,
           "status": d.status, "note": d.note, "submitted_by": names.get(d.submitted_by), "created_at": iso(d.created_at),
           "student_ok_at": iso(d.student_ok_at), "team_ok_at": iso(d.team_ok_at), "team_ok_by": names.get(d.team_ok_by),
           "approved_at": iso(d.approved_at)}
    if staff:
        out["notion"] = {"status": d.notion_status, "detail": d.notion_detail, "at": iso(d.notion_at)}
    return out


def _detail(db: Session, st: Student, user: User) -> dict:
    staff = user.role != "student"
    rows = db.scalars(select(Deliverable).where(Deliverable.student_id == st.id)
                      .order_by(Deliverable.version.desc())).all()
    evs = db.scalars(select(DeliverableEvent).where(DeliverableEvent.deliverable_id.in_([d.id for d in rows]))
                     .order_by(DeliverableEvent.created_at.desc())).all() if rows else []
    if not staff:
        evs = [e for e in evs if e.kind != "notion"]
    ids = {x for d in rows for x in (d.submitted_by, d.team_ok_by)} | {e.actor_id for e in evs}
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids - {None})))} if ids - {None} else {}
    by_id = {d.id: d for d in rows}
    out = {}
    for kind in D.KINDS:
        versions = [_dict(d, names, staff) for d in rows if d.kind == kind]
        out[kind] = {"current": versions[0] if versions else None,
                     "approved": next((v for v in versions if v["status"] == "approved"), None), "versions": versions,
                     "history": [{"id": e.id, "kind": e.kind, "version": by_id[e.deliverable_id].version,
                                  "by": names.get(e.actor_id), "detail": e.detail, "at": iso(e.created_at)}
                                 for e in evs if by_id[e.deliverable_id].kind == kind]}
    res = {"student": {"id": st.id, "name": st.user.name}, "items": out}
    if staff:
        res["notion_on"] = DN.enabled()
    return res


def _one(db: Session, user: User, did: str) -> tuple[Student, Deliverable]:
    d = db.get(Deliverable, did)
    if not d:
        raise HTTPException(404, "Document not found")
    return student_for(db, user, d.student_id), d


def _copy_to_notion(db: Session, st: Student, d: Deliverable, user: User) -> None:
    """After the approval is committed, so a Notion failure never undoes it."""
    if not DN.enabled():
        return
    d = D.lock(db, d)
    if d.status != "approved" or d.notion_status in ("saved", "already_there", "check"):
        db.commit()
        return
    f = db.get(DeliverableFile, d.id) if d.kind == "cv" else None
    d.notion_status, d.notion_detail = DN.push(st, d, f.data if f else None)
    d.notion_at = now_utc()
    D.log(db, d, "notion", user, d.notion_detail)
    db.commit()


@router.get("/students/{student_id}/deliverables")
def get_deliverables(student_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _detail(db, student_for(db, user, student_id), user)


FINAL = "Confirm that this is your final version before sending it."


@router.post("/students/{student_id}/deliverables/cv", status_code=201)
def submit_cv(student_id: str, file: UploadFile = File(...), final: bool = Form(False),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = student_for(db, user, student_id)
    if user.role == "student" and not final:
        raise HTTPException(422, FINAL)
    data = file.file.read(D.MAX_PDF + 1)
    D.check_pdf(data)
    name = re.sub(r"[^\w .()\-]", "", (file.filename or "").replace("\\", "/").split("/")[-1])[-200:].strip() or "cv.pdf"
    D.submit(db, st, user, "cv", filename=name, data=data, sha256=hashlib.sha256(data).hexdigest())
    db.commit()
    return _detail(db, st, user)


class LinkIn(BaseModel):
    url: str = Field(min_length=5, max_length=400)
    final: bool = False


@router.post("/students/{student_id}/deliverables/{kind}", status_code=201)
def submit_link(student_id: str, kind: str, body: LinkIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = student_for(db, user, student_id)
    if kind not in ("linkedin", "github"):
        raise HTTPException(404, "Document not found")
    if user.role == "student" and not body.final:
        raise HTTPException(422, FINAL)
    D.submit(db, st, user, kind, url=D.clean_url(kind, body.url))
    db.commit()
    return _detail(db, st, user)


@router.post("/deliverables/{did}/confirm")
def confirm(did: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The student says yes to a version the team uploaded. Nobody can do it for them."""
    st, d = _one(db, user, did)
    if st.user_id != user.id:
        raise HTTPException(403, "Only the student can confirm this version.")
    D.student_confirm(db, st, d, user)
    db.commit()
    _copy_to_notion(db, st, d, user)
    return _detail(db, st, user)


@router.get("/deliverables/{did}/file")
def download(did: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _, d = _one(db, user, did)
    f = db.get(DeliverableFile, d.id)
    if not f:
        raise HTTPException(404, "Document not found")
    return Response(f.data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="cv-v{d.version}.pdf"', "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store"})


@router.get("/advisor/deliverables")
def team_list(user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Who submitted what and who is missing."""
    q = select(Student).join(User, Student.user_id == User.id).where(
        User.is_active.is_(True), Student.status.in_(["active", "hired", "onboarding"]))
    if user.role != "admin":
        q = q.where(Student.advisor_id == user.id)
    students = db.scalars(q).all()
    current: dict[tuple, Deliverable] = {}
    if students:
        for d in db.scalars(select(Deliverable).where(Deliverable.student_id.in_([s.id for s in students]))
                            .order_by(Deliverable.version)):
            current[(d.student_id, d.kind)] = d  # the highest version wins
    items = []
    for s in students:
        docs = {}
        for k in D.KINDS:
            d = current.get((s.id, k))
            docs[k] = {"status": d.status, "at": iso(d.created_at), "version": d.version,
                       "notion": d.notion_status} if d else {"status": "missing"}
        items.append({"id": s.id, "name": s.user.name, "cohort": s.cohort.name if s.cohort else None, "docs": docs})
    rank = {"waiting_team": 0, "changes_requested": 1, "waiting_student": 1, "missing": 2, "approved": 3}
    items.sort(key=lambda x: (min(rank.get(v["status"], 3) for v in x["docs"].values()), x["name"]))
    return {"items": items, "notion_on": DN.enabled()}


@router.post("/advisor/deliverables/{did}/approve")
def approve(did: str, user: User = Depends(require_staff), db: Session = Depends(get_db)):
    st, d = _one(db, user, did)
    D.team_approve(db, st, d, user)
    db.commit()
    _copy_to_notion(db, st, d, user)
    return _detail(db, st, user)


class ChangesIn(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


@router.post("/advisor/deliverables/{did}/request-changes")
def request_changes(did: str, body: ChangesIn, user: User = Depends(require_staff), db: Session = Depends(get_db)):
    st, d = _one(db, user, did)
    note = body.note.strip()
    if len(note) < 3:
        raise HTTPException(422, "Write what should change.")
    D.request_changes(db, st, d, user, note)
    db.commit()
    return _detail(db, st, user)


@router.post("/advisor/deliverables/{did}/notion")
def copy_again(did: str, user: User = Depends(require_staff), db: Session = Depends(get_db)):
    """Retry the copy to Notion (it failed, or it was approved before the copy was turned on)."""
    st, d = _one(db, user, did)
    if not DN.enabled():
        raise HTTPException(503, "Copying to Notion isn't turned on yet.")
    if d.status != "approved":
        raise HTTPException(409, "Only approved versions go to Notion.")
    if d.notion_status == "check":
        raise HTTPException(409, "Look at this row in Notion by hand first.")
    if db.scalar(select(Deliverable.id).where(Deliverable.student_id == d.student_id, Deliverable.kind == d.kind,
                                              Deliverable.status == "approved", Deliverable.version > d.version)):
        raise HTTPException(409, "There is a newer approved version. Copy that one.")
    _copy_to_notion(db, st, d, user)
    return _detail(db, st, user)
