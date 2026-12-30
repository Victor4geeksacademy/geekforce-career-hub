"""Copies an approved deliverable to the student's row in the Notion tracker. The hub's only writes to Notion.

Never overwrites and never removes:
  - link columns are written only when empty; a different value is left alone and reported;
  - the CV is added next to the files already there. Notion replaces the whole list on update, so the current files
    are sent back with the new one, and the row is read again to check that none is missing.
Off until NOTION_WRITE_TOKEN is set.
"""
import logging
from collections import Counter

import httpx

from ..config import settings
from ..models import Deliverable, Student
from .notion import NotionClient

log = logging.getLogger("geekforce.notion")
MAX_FILES = 100  # Notion's limit per files property


def enabled() -> bool:
    return bool(settings.notion_write_token)


def client() -> NotionClient:
    return NotionClient(settings.notion_write_token)


def _column(kind: str) -> str:
    return {"cv": settings.notion_cv_property, "linkedin": settings.notion_linkedin_property,
            "github": settings.notion_github_property}[kind]


def _get_page(nc: NotionClient, page_id: str) -> dict:
    r = nc.http.get(f"/pages/{page_id}")
    r.raise_for_status()
    return r.json()


def _set(nc: NotionClient, page_id: str, column: str, value: dict) -> None:
    r = nc.http.patch(f"/pages/{page_id}", json={"properties": {column: value}})
    r.raise_for_status()


def _upload(nc: NotionClient, filename: str, data: bytes) -> str:
    r = nc.http.post("/file_uploads", json={"mode": "single_part", "filename": filename, "content_type": "application/pdf"})
    r.raise_for_status()
    fid = r.json()["id"]
    # The client sends JSON by default; this one call is multipart, so it needs its own headers.
    headers = {k: v for k, v in nc.http.headers.items() if k.lower() in ("authorization", "notion-version")}
    url = str(nc.http.base_url).rstrip("/") + f"/file_uploads/{fid}/send"
    r = nc.http.send(httpx.Request("POST", url, headers=headers, files={"file": (filename, data, "application/pdf")}))
    r.raise_for_status()
    if r.json().get("status") != "uploaded":
        raise RuntimeError("Notion didn't finish receiving the file")
    return fid


def _keep(f: dict) -> dict | None:
    """An existing file, in the form Notion accepts back. None = a type we don't know how to keep."""
    t = f.get("type")
    if t == "external" and (f.get("external") or {}).get("url"):
        return {"type": "external", "name": f.get("name") or "file", "external": {"url": f["external"]["url"]}}
    if t == "file" and (f.get("file") or {}).get("url"):
        keep = {"url": f["file"]["url"]}
        if f["file"].get("expiry_time"):
            keep["expiry_time"] = f["file"]["expiry_time"]
        return {"type": "file", "name": f.get("name") or "file", "file": keep}
    return None


def cv_filename(st: Student, d: Deliverable) -> str:
    name = "".join(c for c in st.user.name if c.isalnum() or c in " -.").strip()[:80] or "Student"
    return f"CV - {name} - v{d.version}.pdf"


def _same_link(kind: str, a: str, b: str) -> bool:
    from fastapi import HTTPException

    from ..deliverables import clean_url
    try:
        a = clean_url(kind, a)
    except HTTPException:
        pass
    return a.strip().rstrip("/").lower() == b.strip().rstrip("/").lower()


def push(st: Student, d: Deliverable, data: bytes | None, nc: NotionClient | None = None) -> tuple[str, str]:
    """Returns (status, detail for the team). Never raises."""
    if not st.notion_page_id:
        return "not_linked", "This student isn't linked to a row in the Notion tracker."
    column = _column(d.kind)
    try:
        nc = nc or client()
        page = _get_page(nc, st.notion_page_id)
        if page.get("archived") or page.get("in_trash"):
            return "not_linked", "The student's row is in the Notion trash."
        prop = (page.get("properties") or {}).get(column)
        want = "files" if d.kind == "cv" else "url"
        if not prop:
            return "no_field", f"The Notion tracker has no “{column}” column."
        if prop.get("type") != want:
            return "error", f"The “{column}” column in Notion isn't of type {want}. Nothing was changed."
        if d.kind == "cv":
            return _push_cv(nc, st, d, data, column, prop.get("files") or [])
        now = (prop.get("url") or "").strip()
        if now and _same_link(d.kind, now, d.url or ""):
            return "already_there", f"“{column}” already had this link."
        if now:
            return "different_value", f"“{column}” already has a different link in Notion. It wasn't changed: review it by hand."
        _set(nc, st.notion_page_id, column, {"url": d.url})
        return "saved", f"Saved in “{column}”."
    except httpx.HTTPStatusError as e:
        log.warning("notion write failed: %s %s", e.request.method, e.response.status_code)
        why = {401: "The Notion token isn't valid.", 403: "The Notion token has no permission to update content.",
               404: "Notion can't find the row. Share the tracker with the integration.",
               429: "Notion is busy. Try again in a minute."}.get(e.response.status_code,
                                                                 f"Notion answered with error {e.response.status_code}.")
        return "error", why
    except Exception as e:  # noqa: BLE001 — the approval stands even if Notion fails
        log.warning("notion write failed: %s", type(e).__name__)
        return "error", "Couldn't confirm the copy to Notion. Check the row in Notion before trying again."


def _push_cv(nc: NotionClient, st: Student, d: Deliverable, data: bytes | None, column: str, files: list) -> tuple[str, str]:
    name = cv_filename(st, d)
    if any(f.get("name") == name for f in files):
        return "already_there", f"“{column}” already had {name}."
    kept = [_keep(f) for f in files]
    if None in kept or len(files) >= MAX_FILES:
        return "different_value", f"“{column}” has files the hub can't keep safely. It wasn't changed: add the CV by hand."
    if not data:
        return "error", "The PDF is missing in the hub."
    fid = _upload(nc, name, data)
    # Uploading takes a moment: read the list again right before replacing it, in case someone just added a file.
    files = ((_get_page(nc, st.notion_page_id).get("properties") or {}).get(column) or {}).get("files") or []
    kept = [_keep(f) for f in files]
    if None in kept or len(files) >= MAX_FILES:
        return "different_value", f"“{column}” has files the hub can't keep safely. It wasn't changed: add the CV by hand."
    _set(nc, st.notion_page_id, column,
         {"files": kept + [{"type": "file_upload", "name": name, "file_upload": {"id": fid}}]})
    try:
        after = Counter(f.get("name") for f in
                        ((_get_page(nc, st.notion_page_id).get("properties") or {}).get(column) or {}).get("files") or [])
    except (httpx.HTTPError, ValueError):
        after = Counter()
    if Counter(f["name"] for f in kept) - after or not after[name]:
        log.error("notion CV check failed for deliverable %s", d.id)
        return "check", (f"Look at “{column}” in Notion now: after saving, the hub couldn't confirm that every file is there. "
                         "The row's history has the previous version.")
    return "saved", f"Added to “{column}”" + (f", next to {len(files)} file(s) already there." if files else ".")
