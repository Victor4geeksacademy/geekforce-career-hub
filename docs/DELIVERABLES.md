# Student deliverables: CV, LinkedIn and GitHub

Students submit their CV (PDF), LinkedIn and GitHub in **My documents**. The team follows them in **Student documents**: who sent what, who is missing, and what is waiting for review.

| Rule | How it works |
|---|---|
| Approval needs two yeses | A student's version needs the team's approval. A version uploaded by the team needs the student's confirmation; nobody can confirm for them |
| Nothing is lost | Every submission is a new version. An open version becomes "replaced"; an approved one stays approved until a newer one is |
| History | Each version keeps who submitted, approved or asked for changes, and when |
| Points | Approval completes the existing one-time profile task (`pts_profile_task`). Submitting gives no points. The older `POST /students/me/profile-tasks/{task}` route (no screen uses it) still lets a student complete the task alone: decide whether to restrict it. Approving a resume in Resume Studio also completes the "cv" task, without a document here |
| Access | Same as the rest of the hub: students see their own, advisors their students, admins everyone |

PDFs (5 MB at most) are stored in Postgres, in `deliverable_files`. Deleting a person for good deletes their files too. **Before turning this on, check that the database has backups and that students can read a privacy notice.**

LinkedIn and GitHub links are checked by shape only. The hub doesn't open them.

## Copy to Notion (off by default)

Set `NOTION_WRITE_TOKEN` to copy each approved version to the student's row in the tracker. Use a separate integration with "Read content" and "Update content", shared only with that tracker. `NOTION_TOKEN` stays read-only.

- **LinkedIn / GitHub:** written only if the column is empty. A different value is never overwritten; the team sees "Review in Notion".
- **CV:** added next to the files already there. Notion's API replaces the whole list on update, so the hub sends the current files back with the new one and reads the row again to check that none is missing. It reads the list right before saving, but a file added by hand in that same instant could still be lost; the row's history in Notion has it. If the check fails, the team sees "Check Notion by hand" and the hub doesn't try again.
- **Only linked students:** the student must have come from the Notion sync (`notion_page_id`). Others show "Not linked to Notion".
- **GitHub:** the USA tracker has no GitHub column yet. Until someone adds "Github profile" (type URL), the hub shows "No column in Notion" and the link stays in the hub.
- If Notion fails, the approval stands and the team can press **Copy to Notion** again.

First run: try it with one test row that already has a file in "CV File", and confirm both files are there.
