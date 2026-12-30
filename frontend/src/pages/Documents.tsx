import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { DOC_KINDS, docLabel, DocPill, DocumentsPanel, type DocKind } from "../components/DocumentsPanel";
import { IBack } from "../components/Icons";
import { ErrorBox, Spinner } from "../components/ui";
import { relTime } from "../lib/format";
import { t } from "../lib/i18n";
import { useApi } from "../lib/useApi";

export function Documents() {
  return (
    <>
      <header className="top"><div><h1>{t("My documents")}</h1>
        <div className="sub">{t("Send your CV, LinkedIn and GitHub. Your advisor reviews each one and you see here if it's approved.")}</div></div></header>
      <div className="content"><DocumentsPanel studentId="me" /></div>
    </>);
}

type Cell = { status: string; at?: string; version?: number; notion?: string | null };
type Row = { id: string; name: string; cohort: string | null; docs: Record<DocKind, Cell> };

export function StaffDocuments() {
  const r = useApi<{ items: Row[]; notion_on: boolean }>("/advisor/deliverables");
  const [f, setF] = useState("all");
  if (r.loading) return <Spinner />;
  if (!r.data) return <div className="content"><ErrorBox error={r.error} /></div>;
  const has = (x: Row, s: string) => DOC_KINDS.some((k) => x.docs[k].status === s);
  const complete = (x: Row) => DOC_KINDS.every((k) => x.docs[k].status === "approved");
  const match = (x: Row, k: string) => k === "all" || (k === "complete" ? complete(x) : has(x, k));
  const rows = r.data.items.filter((x) => match(x, f));
  return (
    <>
      <header className="top"><div><h1>{t("Student documents")}</h1>
        <div className="sub">{t("Who sent their CV, LinkedIn and GitHub, and who is missing.")}</div></div></header>
      <div className="content">
        <div className="stats">
          {([["waiting_team", t("Waiting for you"), "s-amber"], ["waiting_student", t("Waiting for the student"), "s-cream"],
            ["changes_requested", t("Changes requested"), "s-red"],
            ["missing", t("Something missing"), "s-cream"], ["complete", t("All approved"), "s-blue"]] as const).map(([k, l, c]) =>
            <button key={k} className={`stat ${c}`} aria-pressed={f === k}
              style={{ textAlign: "left", cursor: "pointer", outline: f === k ? "3px solid var(--blue-deep)" : undefined }}
              onClick={() => setF(f === k ? "all" : k)}><span className="l">{l}</span>
              <span className="v">{r.data!.items.filter((x) => match(x, k)).length}</span></button>)}
        </div>
        <div className="tw"><table>
          <thead><tr><th>{t("Student")}</th>{DOC_KINDS.map((k) => <th key={k}>{docLabel[k]}</th>)}</tr></thead>
          <tbody>{rows.map((x) => <tr key={x.id}>
            <td><Link to={`/staff/documents/${x.id}`} style={{ fontWeight: 700, color: "var(--ink)" }}>{x.name}</Link><div className="cap">{x.cohort}</div></td>
            {DOC_KINDS.map((k) => <td key={k}><DocPill status={x.docs[k].status} />
              {x.docs[k].at && <div className="cap">{relTime(x.docs[k].at!)}</div>}</td>)}</tr>)}
            {rows.length === 0 && <tr><td colSpan={4} className="cap">{t("No students here.")}</td></tr>}</tbody></table></div>
      </div>
    </>);
}

export function StaffDocument() {
  const { id } = useParams();
  const r = useApi<{ student: { name: string } }>(`/students/${id}/deliverables`);
  return (
    <>
      <header className="top"><div>
        <Link to="/staff/documents" className="cap" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><IBack size={14} />{t("Student documents")}</Link>
        <h1 style={{ marginTop: 6 }}>{r.data?.student.name || t("Documents")}</h1></div>
        <Link className="btn bg sm" to={`/staff/students/${id}`}>{t("Student profile")}</Link></header>
      <div className="content"><DocumentsPanel key={id} studentId={id!} staff /></div>
    </>);
}
