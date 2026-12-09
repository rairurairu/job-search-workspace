# Job Search Workspace

A local workspace for finding open roles, managing applications, tailoring CVs and cover letters, and preparing for interviews. Use it with Codex or run the Python commands directly.

## Quick start

Install Python 3.10+ and Git. Install Tectonic or a LaTeX distribution with `pdflatex` and put the executable on your PATH if you want to build PDFs. On Windows, use `py` anywhere the instructions use `python` if that is how Python is installed.

```sh
git clone https://github.com/rairurairu/job-search-workspace.git
cd job-search-workspace
python -m pip install -r requirements.txt
python tools/init_workspace.py
```

Open the checkout in Codex. Start with “Help me set up my job-search profile and first sourcing batch.” Edit the local `profile/search-profile.md` for roles and locations. Replace the fictional data in `profile/candidate.yaml` and `profile/components.yaml` with your own contact details, verified skills, and work examples before drafting anything for an employer.

To try the PDF and portal workflow with fictional data, use `python tools/init_workspace.py --demo` **in a fresh checkout in place of** the plain initialization command. Initialization preserves existing files on reruns.

```sh
python tools/build.py applications/example-analyst --assemble
python tools/serve_portal.py --rebuild
```

The demo builds a CV, a cover letter, and PNG previews. The sample is intentionally short, so the linter may flag length and page fill. Stop the local portal with Ctrl+C.

## Find and track jobs

1. Search company career sites and verify each posting. For recurring sources, add board slugs to `opportunities/ats-watchlist.yaml` and configure title and location filters. The fetcher supports public Greenhouse, Lever, Ashby, and Workable boards.
2. Run `python tools/fetch_ats.py` to preview watchlist matches. Add `--to-backlog` to queue them or `--primary-only` to limit the results to your primary locations.
3. Run `python tools/check_dup.py --list` to inspect the queue. Add a role from any source with `python tools/check_dup.py --add --item "Employer | Role | https://example.com/jobs/role"`. Run `--count` for totals and `--help` for search and duplicate options.
4. Create `applications/<folder>/` for each application. Add the posting and its application URL to `jd.md` and add a row to `applications/TRACKER.md`. Use `DRAFTED` and `READY` for work in progress, then `SENT`, `INTERVIEW`, or `OFFER` as the application progresses. Use `EXPIRED` or `SKIPPED` when appropriate.

## Build and manage an application

1. Use [the fictional example](starter/demo) for the expected files. In `cv-spec.yaml`, set the employer and select a role archetype or list project variants explicitly. Use `python tools/assemble_cv.py --recommend applications/<folder>/jd.md` to try matching the job description to keywords in your component bank.
2. Add `cover-letter.tex` and `email.md` as needed. Run `python tools/build.py applications/<folder> --assemble`. Upload-ready files and previews appear in that folder’s `output/`.
3. Run `python tools/serve_portal.py --rebuild` to open the local dashboard. It shows copyable contact details, application text, links, and filenames. Use it to record an application as sent or expired after checking the result yourself.
4. Add interview stories under `evidence/`. Run `python tools/sync_outputs.py` to regenerate the portal and the Markdown profile and prompt in `web-pack/`.

Codex workflows live in [.agents/skills](.agents/skills). The repository also includes a [writing guide](WRITING_GUIDE.md). Try “Find five open roles that match my search profile,” “Tailor a CV for this posting,” or “Prepare me for the interview in this application folder.”

## Keep personal data local

The starter in `starter/` is public. Your editable profile, job leads, application history, evidence, PDFs, portal, and Markdown exports live in Git-ignored folders. Put personal content in those folders and check `git status` before pushing changes.

The portal runs on localhost and is intended for your own machine. To mirror the Markdown export to a private Google Drive folder, configure `CV_DRIVE_SYNC_DIR` (or `CV_DRIVE_RCLONE_REMOTE` for an rclone subfolder) and explicitly run `python tools/sync_outputs.py --drive`. Use a dedicated destination folder for the mirror.
