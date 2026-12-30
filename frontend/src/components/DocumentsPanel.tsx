import { useRef, useState } from "react";
import { api } from "../lib/api";
import { fmtDateTime } from "../lib/format";
import { t } from "../lib/i18n";
import { useApi } from "../lib/useApi";
import { ErrorBox, Spinner, useToast } from "./ui";

export type DocKind = "cv" | "linkedin" | "github";
type Version = { id: string; kind: DocKind; version: number; url: string | null; filename: string | null; status: string; note: string | null;
  submitted_by: string | null; created_at: string; notion?: { status: string | null; detail: string | null; at: string | null } };
type Ev = { id: string; kind: string; version: number; by: string | null; detail: string | null; at: string };
type Doc = { current: Version | null; approved: Version | null; versions: Version[]; history: Ev[] };
export type DocsData = { student: { id: string; name: string }; items: Record<DocKind, Doc>; notion_on?: boolean };

export const DOC_KINDS: DocKind[] = ["cv", "linkedin", "github"];
export const docLabel: Record<DocKind, string> = { cv: "CV", linkedin: "LinkedIn", github: "GitHub" };
export const docStatus: Record<string, [string, string]> = {
  missing: [t("Missing"), "pg"], waiting_team: [t("Waiting for the team"), "pa"], waiting_student: [t("Waiting for the student"), "pa"],
  changes_requested: [t("Changes requested"), "pr"], approved: [t("Approved"), "pb"], replaced: [t("Replaced"), "pg"],
};
const evLabel: Record<string, string> = {
  submitted: t("Submitted"), team_ok: t("The team said yes"), student_ok: t("The student confirmed it"), approved: t("Approved by both"),
  changes_requested: t("Changes requested"), replaced: t("Replaced by a newer version"), notion: t("Copy to Notion"),
};
const notionLabel: Record<string, [string, string]> = {
  saved: [t("In Notion"), "pb"], already_there: [t("In Notion"), "pb"], different_value: [t("Review in Notion"), "pr"],
  no_field: [t("No column in Notion"), "pa"], not_linked: [t("Not linked to Notion"), "pa"], error: [t("Notion copy failed"), "pr"],
  check: [t("Check Notion by hand"), "pr"],
};

export function DocPill({ status }: { status: string }) {
  const [label, cls] = docStatus[status] || [status, "pg"];
  return <span className={`pill ${cls}`}>{label}</span>;
}

export function DocumentsPanel({ studentId, staff }: { studentId: string; staff?: boolean }) {
  const r = useApi<DocsData>(`/students/${studentId}/deliverables`);
  if (r.loading) return <Spinner />;
  if (!r.data) return <ErrorBox error={r.error} />;
  return (
    <div className="stack" style={{ gap: 20 }}>
      {DOC_KINDS.map((k) => <DocCard key={k} kind={k} doc={r.data!.items[k]} studentId={studentId} staff={!!staff}
        first={r.data!.student.name.split(" ")[0]} notionOn={!!r.data!.notion_on} onData={r.setData} reload={r.reload} />)}
    </div>);
}

function DocCard({ kind, doc, studentId, staff, first, notionOn, onData, reload }: { kind: DocKind; doc: Doc; studentId: string; staff: boolean;
  first: string; notionOn: boolean; onData: (d: DocsData) => void; reload: () => Promise<void> }) {
  const toast = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [final, setFinal] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const cur = doc.current;
  const what = docLabel[kind];

  const run = async (call: () => Promise<DocsData>, done: string) => {
    setBusy(true); setError(null);
    try {
      onData(await call()); toast(done);
      setFile(null); setUrl(""); setFinal(false); setNote(null);
      if (fileRef.current) fileRef.current.value = "";
    } catch (e) {
      await reload();  // show the latest state (someone else may have answered first)
      setError(e);
    } finally { setBusy(false); }
  };
  const send = () => run(() => {
    if (kind !== "cv") return api.post<DocsData>(`/students/${studentId}/deliverables/${kind}`, { url, final });
    const f = new FormData();
    f.append("file", file!); f.append("final", String(final));
    return api.form<DocsData>(`/students/${studentId}/deliverables/cv`, f);
  }, t("Sent"));

  return (
    <section className="card stack" aria-label={what}>
      <div className="between"><h2 className="h2">{what}</h2><DocPill status={cur?.status || "missing"} /></div>

      {cur && <DocLink v={cur} onError={setError} />}
      {cur?.status === "changes_requested" && cur.note && <div className="err" style={{ whiteSpace: "pre-wrap" }}>{cur.note}</div>}
      {doc.approved && doc.approved.id !== cur?.id &&
        <div className="cap">{t("Last approved: version {n}", { n: doc.approved.version })} · <DocLink v={doc.approved} inline onError={setError} /></div>}

      {!staff && cur?.status === "waiting_student" && (
        <div className="between"><span>{t("Your advisor uploaded this version. Open it and confirm it if everything is right. If not, send your own version below.")}</span>
          <button className="btn bp sm" disabled={busy} onClick={() => run(() => api.post(`/deliverables/${cur.id}/confirm`), t("Confirmed"))}>{t("Confirm this version")}</button></div>)}

      {staff && cur?.status === "waiting_team" && note === null && (
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <button className="btn bp sm" disabled={busy} onClick={() => run(() => api.post(`/advisor/deliverables/${cur.id}/approve`), t("Approved"))}>{t("Approve")}</button>
          <button className="btn bg sm" disabled={busy} onClick={() => setNote("")}>{t("Ask for changes")}</button></div>)}
      {staff && cur && note !== null && (
        <div className="stack" style={{ gap: 10 }}>
          <label htmlFor={`note-${kind}`} className="cap">{t("What should {first} change?", { first })}</label>
          <textarea id={`note-${kind}`} className="in" value={note} onChange={(e) => setNote(e.target.value)} />
          <div style={{ display: "flex", gap: 10 }}>
            <button className="btn bp sm" disabled={busy || note.trim().length < 3}
              onClick={() => run(() => api.post(`/advisor/deliverables/${cur.id}/request-changes`, { note }), t("Sent"))}>{t("Send")}</button>
            <button className="btn bg sm" disabled={busy} onClick={() => setNote(null)}>{t("Cancel")}</button></div></div>)}

      {staff && doc.approved && <NotionRow v={doc.approved} on={notionOn} busy={busy}
        retry={() => run(() => api.post(`/advisor/deliverables/${doc.approved!.id}/notion`), t("Done"))} />}

      <div className="stack" style={{ gap: 10, borderTop: "1px solid var(--line)", paddingTop: 14 }}>
        <label htmlFor={`in-${kind}`} className="cap">{staff ? t("Upload a corrected version. {first} has to confirm it.", { first })
          : cur ? t("Send a new version") : kind === "cv" ? t("Upload your CV as a PDF (5 MB at most)") : t("Paste the link to your {what} profile", { what })}</label>
        {kind === "cv"
          ? <input id={`in-${kind}`} ref={fileRef} type="file" accept=".pdf,application/pdf" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          : <input id={`in-${kind}`} className="in" type="url" value={url} onChange={(e) => setUrl(e.target.value)}
              placeholder={kind === "linkedin" ? "linkedin.com/in/your-name" : "github.com/your-user"} />}
        {!staff && <label style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 14 }}>
          <input type="checkbox" checked={final} onChange={(e) => setFinal(e.target.checked)} style={{ width: 18, height: 18 }} />
          {t("This is my final version and the information is correct.")}</label>}
        <div><button className="btn bp sm" disabled={busy || (kind === "cv" ? !file : !url.trim()) || (!staff && !final)} onClick={send}>
          {busy ? t("Sending…") : t("Send")}</button></div>
      </div>
      <ErrorBox error={error} />

      {doc.history.length > 0 && (
        <details><summary className="cap" style={{ cursor: "pointer" }}>{t("History ({n})", { n: doc.history.length })}</summary>
          <ul className="stack" style={{ gap: 10, margin: "12px 0 0", paddingLeft: 18, fontSize: 14 }}>
            {doc.history.map((h) => <li key={h.id}><strong>{evLabel[h.kind] || h.kind}</strong> · {t("version {n}", { n: h.version })}
              <span className="cap"> · {h.by || "—"} · {fmtDateTime(h.at)}</span>
              {h.detail && <div className="cap" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{h.detail}</div>}</li>)}</ul>
          {kind === "cv" && doc.versions.length > 1 && <div className="cap" style={{ marginTop: 12, display: "flex", gap: 12, flexWrap: "wrap" }}>
            {t("Open a version:")} {doc.versions.map((v) => <DocLink key={v.id} v={v} inline onError={setError} />)}</div>}
        </details>)}
    </section>);
}

function DocLink({ v, inline, onError }: { v: Version; inline?: boolean; onError: (e: unknown) => void }) {
  const label = v.url || (inline ? `v${v.version}` : v.filename || "cv.pdf");
  const link = v.url
    ? <a href={v.url} target="_blank" rel="noopener noreferrer" style={{ overflowWrap: "anywhere" }}>{label}</a>
    : <button className="btn bg sm" onClick={() => api.download(`/deliverables/${v.id}/file`, `cv-v${v.version}.pdf`).catch(onError)}>{t("Download")} {label}</button>;
  if (inline) return link;
  return <div className="between"><span>{link}</span><span className="cap">{t("version {n}", { n: v.version })} · {v.submitted_by || "—"} · {fmtDateTime(v.created_at)}</span></div>;
}

function NotionRow({ v, on, busy, retry }: { v: Version; on: boolean; busy: boolean; retry: () => void }) {
  const s = v.notion?.status;
  const done = s === "saved" || s === "already_there";
  if (!s && !on) return <div className="cap">{t("Not copied to Notion: the copy isn't turned on yet.")}</div>;
  return (
    <div className="between"><span style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
      <span className={`pill ${s ? notionLabel[s]?.[1] || "pg" : "pg"}`}>{s ? notionLabel[s]?.[0] || s : t("Not in Notion yet")}</span>
      {v.notion?.detail && <span className="cap">{v.notion.detail}</span>}</span>
      {on && !done && s !== "check" && <button className="btn bg sm" disabled={busy} onClick={retry}>{t("Copy to Notion")}</button>}</div>);
}
