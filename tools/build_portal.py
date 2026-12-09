"""Generate the no-scroll single-screen Copy-Easy Application Portal at portal/index.html.

Reads profile/candidate.yaml, applications/TRACKER.md, and all application folders to create a
self-contained static HTML dashboard with:
  1. Sticky/pinned personal-info sidebar (1-click Copy for every common application field)
  2. Application switcher with 1-click Copy for output folder path, CV/Cover Letter PDF paths,
     email subject/body, cover letter plain text, and CV plain text.

Usage:
  py tools/build_portal.py
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import html
import json
import re
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "profile"
APPS_DIR = ROOT / "applications"
TRACKER = APPS_DIR / "TRACKER.md"
OUT_HTML = ROOT / "portal" / "index.html"


def clean_tex_to_plain(tex: str) -> str:
    """Convert CV.tex or cover-letter.tex into clean copyable plain text."""
    # Remove preamble before \begin{document}
    if r"\begin{document}" in tex:
        tex = tex.split(r"\begin{document}", 1)[1]
    tex = tex.replace(r"\end{document}", "")
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    # Remove header macro
    tex = re.sub(r"\\resumeHeader\{[^}]*\}\{[^}]*\}", "", tex)
    # Format sections & headings cleanly
    tex = re.sub(r"\\section\{([^}]*)\}", r"\n=== \1 ===\n", tex)
    tex = re.sub(r"\\resumeProjectHeading\{(.*?)\}\{([^}]*)\}", r"\n\1 (\2)", tex)
    tex = re.sub(r"\\resumeSubheading\s*\{([^}]*)\}\{([^}]*)\}\s*\{([^}]*)\}\{([^}]*)\}", r"\1 (\2) — \3 | \4", tex)
    tex = re.sub(r"\\skillRow\{([^}]*)\}\{([^}]*)\}", r"\1: \2", tex)
    tex = re.sub(r"\\resumeItem\{", "- ", tex)
    tex = re.sub(r"\\resumeLine\{", "", tex)
    tex = re.sub(r"\\resumeSummary\{", "", tex)
    tex = re.sub(r"\\href\{([^}]*)\}\{([^}]*)\}", r"\2", tex)
    tex = re.sub(r"\\(?:textbf|emph|textit|small)\{", "", tex)
    tex = re.sub(r"\\(?:par|vspace\{[^}]*\}|item\b)", "\n", tex)
    tex = re.sub(r"\\(?:begin|end)\{[^}]*\}(?:\[[^\]]*\])?", "", tex)
    tex = re.sub(r"\\(?:resumeSubHeadingListStart|resumeSubHeadingListEnd|resumeItemListStart|resumeItemListEnd)", "", tex)
    tex = re.sub(r"\\texteuro\s*", "EUR ", tex)
    tex = tex.replace(r"\&", "&").replace(r"\%", "%").replace(r"\$", "$").replace(r"\_", "_").replace(r"\#", "#")
    tex = tex.replace("``", '"').replace("''", '"').replace("--", "–").replace(r"$\cdot$", "|").replace(r"$|$", "|").replace(r"$\times$", "x")
    tex = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", tex)
    tex = tex.replace("{", "").replace("}", "")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in tex.splitlines()]
    out = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


def extract_first_url(*texts: str, excluded: set[str]) -> str:
    for t in texts:
        if not t:
            continue
        for m in re.finditer(r"https?://[^\s\)>\]\"'`]+", t):
            u = m.group(0).rstrip(".,;:")
            if u not in excluded:
                return u
    return ""


def parse_email_md(text: str) -> tuple[str, str]:
    """Extract subject (if present) and clean paste-ready body from email.md / outreach.md.

    Strips Markdown metadata headers (`# Application Note...`, `- **Direct Apply URL:**...`,
    `**Subject:**...`, `**Email body**`, etc.) so Copy Content copies only the clean body,
    while keeping Subject in its own 1-click Copy button.
    """
    subj = ""
    subj_match = re.search(
        r"^(?:>\s*)?(?:\*\*)?Subject:(?:\*\*)?\s*(.+)$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if subj_match:
        subj = subj_match.group(1).strip().strip("`")

    body_marker = re.search(
        r"^(?:##\s+|\*\*)?Email body:?(?:\*\*)?\s*$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    paste_marker = re.search(
        r"^(?:##\s+(?:Chinese\s+)?Short note|(?:\*\*)?Paste-ready message:?(?:\*\*)?)\s*$",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )

    if body_marker:
        body = text[body_marker.end():]
    elif subj_match:
        body = text[subj_match.end():]
        # Strip an immediately following "**Email body**" / "---" separator if present
        body = re.sub(
            r"^\s*(?:---+\s*\n\s*)?(?:(?:##\s+|\*\*)?Email body:?(?:\*\*)?\s*\n)+",
            "",
            body,
            flags=re.IGNORECASE,
        )
    elif paste_marker:
        body = text[paste_marker.end():]
        # Trim trailing "**Attachments**" metadata block after paste-ready notes
        body = re.sub(r"\n+\*\*Attachments\*\*:?\s*\n[\s\S]*$", "", body, flags=re.IGNORECASE)
    else:
        # Strip leading `# ...` title + `- **Key:** val` metadata header if followed directly by a salutation
        lines = text.splitlines()
        idx = 0
        saw_meta = False
        while idx < len(lines):
            s = lines[idx].strip()
            if not s or s.startswith("#") or re.match(r"^[-*]\s+\*\*[^*]+:\*\*", s) or re.match(r"^---+$", s):
                if s.startswith("#") or re.match(r"^[-*]\s+\*\*[^*]+:\*\*", s):
                    saw_meta = True
                idx += 1
            else:
                break
        if saw_meta and idx < len(lines) and re.match(r"^(?:>\s*)?(?:Dear|Hi|Hello)\b", lines[idx].strip()):
            body = "\n".join(lines[idx:])
        else:
            body = text

    body = body.strip()

    # If the entire extracted message is a Markdown blockquote (e.g. "> Dear ..."), unwrap `> ` cleanly
    non_empty = [ln for ln in body.splitlines() if ln.strip()]
    if non_empty and all(ln.lstrip().startswith(">") for ln in non_empty):
        body = "\n".join(re.sub(r"^\s*>\s?", "", ln) for ln in body.splitlines()).strip()

    return subj, body


def parse_tracker() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if not TRACKER.exists():
        return rows
    for line in TRACKER.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or not cells[0][:4].isdigit():
            continue
        m = re.search(r"applications/([^/`\s]+)/?", cells[3])
        if not m:
            continue
        folder = m.group(1)
        # Prefer latest row if a folder appears twice (e.g. Bowtie intern + grad)
        rows[folder] = {
            "date": cells[0],
            "org": cells[1],
            "role": cells[2],
            "status": cells[4],
            "followup": cells[5],
            "notes": cells[6],
        }
    return rows


def collect_applications(tracker: dict[str, dict], cand: dict | None = None) -> list[dict]:
    cand = cand or {}
    apps = []
    profile_urls = {cand[key] for key in ("website", "github", "linkedin", "product_url") if cand.get(key)}
    for folder in sorted(APPS_DIR.iterdir(), reverse=True):
        if not folder.is_dir():
            continue
        name = folder.name
        meta = tracker.get(name, {})
        out_dir = folder / "output"
        pdfs = sorted(out_dir.glob("*.pdf")) if out_dir.exists() else []
        cv_pdf = next((p for p in pdfs if "_CV_" in p.name or p.name.lower().startswith("cv")), None)
        cl_pdf = next((p for p in pdfs if "Cover_Letter" in p.name or "cover" in p.name.lower()), None)
        combo_pdf = next((p for p in pdfs if p.name.endswith("_Application.pdf")), None)

        has_cv_tex = (folder / "CV.tex").exists()
        has_cl_tex = (folder / "cover-letter.tex").exists()
        email_file = folder / "email.md" if (folder / "email.md").exists() else (folder / "outreach.md" if (folder / "outreach.md").exists() else None)
        jd_file = folder / "jd.md" if (folder / "jd.md").exists() else None

        # Skip pure empty stubs unless tracked or has docs/PDFs
        if not (has_cv_tex or has_cl_tex or email_file or pdfs or meta):
            continue

        email_raw = email_file.read_text(encoding="utf-8", errors="replace") if email_file else ""
        jd_raw = jd_file.read_text(encoding="utf-8", errors="replace") if jd_file else ""
        subject, email_body = parse_email_md(email_raw)
        if not subject and meta.get("role"):
            subject = f"Application: {meta['role']}"
            if cand.get("name"):
                subject += f" — {cand['name']}"

        portal_url = extract_first_url(jd_raw, meta.get("notes", ""), email_raw, excluded=profile_urls)
        cl_plain = clean_tex_to_plain((folder / "cover-letter.tex").read_text(encoding="utf-8", errors="replace")) if has_cl_tex else ""
        cv_plain = clean_tex_to_plain((folder / "CV.tex").read_text(encoding="utf-8", errors="replace")) if has_cv_tex else ""

        raw_status = (meta.get("status") or ("reference" if name.startswith("_") else "drafted")).lower()
        if name.startswith("_"):
            bucket = "reference"
        elif any(k in raw_status for k in ("sent", "interview", "offer")):
            bucket = "sent"
        elif any(k in raw_status for k in ("skip", "not applying", "rejected", "expired")):
            bucket = "skipped"
        elif "ready" in raw_status:
            bucket = "ready"
        elif "outreach" in name or (email_file and email_file.name == "outreach.md"):
            bucket = "outreach"
        else:
            bucket = "drafted"

        upload_dir = str((out_dir if out_dir.exists() else folder).resolve())
        apps.append({
            "id": name,
            "date": meta.get("date", name[:7] if re.match(r"\d{4}-\d{2}", name) else ""),
            "org": meta.get("org") or name,
            "role": meta.get("role") or ("Reference CV" if name.startswith("_") else ""),
            "status": meta.get("status") or bucket,
            "bucket": bucket,
            "followup": meta.get("followup", "—"),
            "notes": meta.get("notes", ""),
            "portal_url": portal_url,
            "folder_path": upload_dir,
            "cv_pdf_name": cv_pdf.name if cv_pdf else "",
            "cv_pdf_path": str(cv_pdf.resolve()) if cv_pdf else "",
            "cl_pdf_name": cl_pdf.name if cl_pdf else "",
            "cl_pdf_path": str(cl_pdf.resolve()) if cl_pdf else "",
            "combo_pdf_name": combo_pdf.name if combo_pdf else "",
            "combo_pdf_path": str(combo_pdf.resolve()) if combo_pdf else "",
            "email_subject": subject,
            "email_body": email_body,
            "cover_letter_text": cl_plain,
            "cv_text": cv_plain,
            "has_pdfs": bool(pdfs),
        })

    # Order: ready (newest first), drafted, outreach, sent, reference, skipped
    grouped = []
    for b in ("ready", "drafted", "outreach", "sent", "reference", "skipped"):
        sub = [a for a in apps if a["bucket"] == b]
        sub.sort(key=lambda a: (a["date"], a["id"]), reverse=True)
        grouped.extend(sub)
    return grouped


def safe_inline_json(data: object) -> str:
    """Serialize data as JSON safe for inline <script type='application/json'> embedding."""
    return (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_sidebar_fields(cand: dict) -> list[dict]:
    edu = cand["education"]
    availability = cand.get("availability", {})
    entries = {
        "Identity & Contact": [
            ("Full Name", cand["name"]), ("Phone", cand.get("phone")),
            ("Email", cand.get("email")), ("Location", cand.get("location")),
            ("Work Authorization", cand.get("right_of_abode")),
        ],
        "Links": [
            ("Portfolio", cand.get("website")), ("GitHub", cand.get("github")),
            ("LinkedIn", cand.get("linkedin")), ("Live Project", cand.get("product_url")),
        ],
        "Education": [
            ("Institution", edu["institution"]), ("Degree", edu["degree"]),
            ("Dates", edu.get("dates_web", edu["dates"])),
            ("Languages", cand.get("languages", {}).get("default")),
        ],
        "Availability & Proof": [
            ("Form Notice", availability.get("form_notice")),
            ("CV Availability", availability.get("cv")),
            ("Letter Availability", availability.get("letter")),
            ("Honors", edu.get("honors", {}).get("plain")),
            ("Leadership", edu.get("leadership", {}).get("plain")),
        ],
    }
    return [
        {"group": group, "label": label, "value": value}
        for group, fields in entries.items()
        for label, value in fields
        if value
    ]


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Application Copy-Easy Portal — Job Search Workspace</title>
<style>
  :root {
    --bg: #0f172a;
    --panel: #111c33;
    --card: #172540;
    --border: #263859;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-dim: rgba(56, 189, 248, 0.14);
    --ready: #34d399;
    --ok: #22c55e;
    --warn: #f59e0b;
    --sent: #818cf8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100vh;
    width: 100vw;
    overflow: hidden;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 13px;
    line-height: 1.35;
  }
  .shell {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    height: 100vh;
    width: 100vw;
  }
  /* Sticky / pinned left personal-info sidebar */
  .sidebar {
    position: sticky;
    top: 0;
    height: 100vh;
    background: var(--panel);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 10px 12px;
    overflow: hidden;
  }
  .sb-head {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    justify-content: space-between;
    align-items: baseline;
    padding-bottom: 6px;
    margin-bottom: 6px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }
  .sb-head h1 { font-size: 14px; font-weight: 700; color: #f8fafc; letter-spacing: 0.2px; }
  .sb-head span { font-size: 10px; color: var(--muted); }
  .sb-fields {
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-content: start;
    gap: 6px 8px;
    overflow-y: auto;
    padding-right: 2px;
  }
  .sb-group {
    grid-column: 1 / -1;
    font-size: 9.5px;
    text-transform: uppercase;
    letter-spacing: 0.8px;
    color: var(--accent);
    margin-top: 4px;
    font-weight: 700;
  }
  .sb-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-rows: auto 1fr;
    align-items: center;
    gap: 2px 8px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 5px 8px;
  }
  .sb-label { grid-column: 1; grid-row: 1; font-size: 11px; color: var(--muted); }
  .sb-val { grid-column: 1; grid-row: 2; align-self: start; font-size: 11.5px; color: var(--text); overflow-wrap: anywhere; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
  .sb-row .btn { grid-column: 2; grid-row: 1 / 3; }

  /* Right main workbench */
  .main {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto auto minmax(200px, 1fr);
    height: 100vh;
    overflow-y: auto;
    padding: 10px 14px;
    gap: 8px;
  }
  .topbar {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .search {
    width: 210px;
    background: var(--card);
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
    outline: none;
  }
  .search:focus { border-color: var(--accent); }
  .pills { display: flex; flex-wrap: wrap; gap: 4px; }
  .pill {
    background: var(--card);
    border: 1px solid var(--border);
    color: var(--muted);
    border-radius: 999px;
    padding: 4px 9px;
    font-size: 11px;
    cursor: pointer;
    font-weight: 600;
  }
  .pill.active { background: var(--accent-dim); border-color: var(--accent); color: var(--accent); }
  .pill[data-bucket="ready"].active { background: rgba(52, 211, 153, 0.16); border-color: var(--ready); color: #6ee7b7; }
  .pill-count { opacity: 0.72; font-weight: 500; margin-left: 3px; }
  .app-select {
    flex: 1 1 180px;
    min-width: 0;
    background: var(--card);
    border: 1px solid var(--border);
    color: #f8fafc;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12.5px;
    font-weight: 600;
    outline: none;
  }
  .nav-btn {
    background: var(--card);
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 12px;
    cursor: pointer;
  }
  .nav-btn:hover { border-color: var(--accent); }

  /* Selected App Header */
  .app-header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 12px;
    gap: 10px;
  }
  .app-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .app-title { font-size: 15px; font-weight: 700; color: #f8fafc; }
  .app-sub { font-size: 11.5px; color: var(--muted); margin-top: 1px; overflow-wrap: anywhere; }
  .badge {
    display: inline-block;
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 999px;
    text-transform: uppercase;
    margin-left: 6px;
    vertical-align: middle;
  }
  .b-ready { background: rgba(16,185,129,0.22); border: 1px solid rgba(52,211,153,0.4); color: #6ee7b7; }
  .b-drafted { background: rgba(245,158,11,0.18); color: var(--warn); }
  .b-sent { background: rgba(129,140,248,0.2); color: var(--sent); }
  .b-outreach { background: rgba(56,189,248,0.18); color: var(--accent); }
  .b-reference { background: rgba(34,197,94,0.18); color: var(--ok); }
  .b-skipped { background: rgba(148,163,184,0.16); color: var(--muted); }

  /* Fast file-dialog copy strip */
  .files-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
  }
  .file-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 7px 9px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }
  .file-label { font-size: 10.5px; font-weight: 700; color: var(--accent); text-transform: uppercase; letter-spacing: 0.5px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; }
  .file-val { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11px; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .file-btns { display: flex; gap: 5px; margin-top: 2px; }

  /* Tabs + copyable pane */
  .workpane {
    display: flex;
    flex-direction: column;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    min-height: 0;
  }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    border-bottom: 1px solid var(--border);
    padding: 6px 10px;
    gap: 8px;
    flex-shrink: 0;
  }
  .tab-btns { display: flex; flex-wrap: wrap; gap: 5px; }
  .tab {
    background: transparent;
    border: 1px solid transparent;
    color: var(--muted);
    padding: 4px 10px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .tab.active { background: var(--accent-dim); border-color: var(--accent); color: var(--accent); }
  .tab-body {
    flex: 1;
    display: flex;
    flex-direction: column;
    padding: 10px;
    gap: 8px;
    min-height: 0;
    overflow: hidden;
  }
  .subj-row {
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 5px 8px;
    flex-shrink: 0;
  }
  .subj-row code { flex: 1; font-size: 12px; color: #f8fafc; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .text-box {
    flex: 1;
    width: 100%;
    background: #0b1220;
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
    padding: 10px;
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px;
    line-height: 1.45;
    resize: none;
    overflow-y: auto;
    outline: none;
  }

  /* Buttons */
  .btn {
    background: var(--accent-dim);
    border: 1px solid rgba(56,189,248,0.45);
    color: #e0f2fe;
    border-radius: 5px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .btn:hover { background: rgba(56,189,248,0.28); }
  .btn.sm { padding: 2px 6px; font-size: 10.5px; }
  .btn.sec { background: var(--card); border-color: var(--border); color: var(--text); }
  .btn.sec:hover { border-color: var(--accent); }
  .btn.mark-sent { background: rgba(16, 185, 129, 0.22); border-color: rgba(52, 211, 153, 0.55); color: #a7f3d0; }
  .btn.mark-sent:hover { background: rgba(16, 185, 129, 0.34); }
  .btn.is-sent { background: rgba(129, 140, 248, 0.16); border-color: rgba(129, 140, 248, 0.4); color: #c7d2fe; opacity: 0.85; cursor: default; }
  .btn.mark-expired { background: rgba(244, 63, 94, 0.16); border-color: rgba(251, 113, 133, 0.48); color: #fecdd3; }
  .btn.mark-expired:hover { background: rgba(244, 63, 94, 0.28); }
  .btn.is-expired { background: rgba(148, 163, 184, 0.16); border-color: rgba(148, 163, 184, 0.38); color: var(--muted); opacity: 0.85; cursor: default; }
  .btn.copied { background: rgba(34,197,94,0.25); border-color: var(--ok); color: #bbf7d0; }
  .btn:disabled { opacity: 0.35; cursor: not-allowed; }
  .btn.is-sent:disabled, .btn.is-expired:disabled { opacity: 0.88; cursor: default; }
  .mode-chip {
    display: inline-flex; align-items: center; gap: 5px;
    font-size: 10px; font-weight: 600; padding: 2px 7px; border-radius: 999px;
    border: 1px solid var(--border); background: var(--card); color: var(--muted);
  }
  .mode-chip .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); }
  .mode-chip.live { border-color: rgba(52,211,153,0.4); color: #6ee7b7; background: rgba(16,185,129,0.14); }
  .mode-chip.live .dot { background: var(--ready); }

  .toast {
    position: fixed;
    bottom: 14px;
    right: 16px;
    background: #052e16;
    border: 1px solid var(--ok);
    color: #bbf7d0;
    padding: 6px 12px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.16s ease;
    z-index: 99;
  }
  .toast.show { opacity: 1; }
  .empty { color: var(--muted); font-style: italic; }

  @media (max-width: 980px) {
    html, body { width: 100%; height: auto; overflow: visible; }
    .shell { grid-template-columns: minmax(0, 1fr); width: 100%; height: auto; }
    .sidebar { position: static; height: auto; border-right: 0; border-bottom: 1px solid var(--border); }
    .main { height: auto; }
    .text-box { min-height: 240px; }
  }
  @media (max-width: 600px) {
    .sb-fields { grid-template-columns: minmax(0, 1fr); }
    .files-grid { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<div class="shell">
  <aside class="sidebar">
    <div class="sb-head">
      <h1>Quick Profile Copy</h1>
      <span class="mode-chip" id="modeChip" title="Launch open_portal.bat for 1-click tracker updates"><span class="dot"></span><span id="modeText">Static · __UPDATED__</span></span>
    </div>
    <div class="sb-fields" id="sidebarFields"></div>
  </aside>

  <main class="main">
    <div class="topbar">
      <input class="search" id="searchBox" type="text" placeholder="Filter company / role...">
      <div class="pills" id="statusPills">
        <button class="pill active" data-bucket="all">All</button>
        <button class="pill" data-bucket="ready">Ready</button>
        <button class="pill" data-bucket="drafted">Drafted</button>
        <button class="pill" data-bucket="outreach">Outreach</button>
        <button class="pill" data-bucket="sent">Sent</button>
        <button class="pill" data-bucket="skipped">Skipped</button>
      </div>
      <select class="app-select" id="appSelect"></select>
      <button class="nav-btn" id="prevBtn" title="Previous application">&#9664;</button>
      <button class="nav-btn" id="nextBtn" title="Next application">&#9654;</button>
    </div>

    <div class="app-header">
      <div style="min-width:0">
        <div class="app-title" id="appTitle"></div>
        <div class="app-sub" id="appSub"></div>
      </div>
      <div class="app-actions">
        <button class="btn mark-sent" id="markSentBtn" style="display:none">Mark Applied (SENT)</button>
        <button class="btn mark-expired" id="markExpiredBtn" style="display:none">Expired / Cannot Apply</button>
        <a class="btn" id="portalLinkBtn" href="#" target="_blank" rel="noopener" style="display:none">Open Portal &#8599;</a>
        <button class="btn sec" id="copyPortalBtn" style="display:none">Copy URL</button>
      </div>
    </div>

    <div class="files-grid" id="filesGrid"></div>

    <section class="workpane">
      <div class="tabs">
        <div class="tab-btns" id="tabBtns">
          <button class="tab active" data-tab="email">Email / Form Note</button>
          <button class="tab" data-tab="letter">Cover Letter Text</button>
          <button class="tab" data-tab="cv">CV Plain Text</button>
          <button class="tab" data-tab="notes">Tracker Notes</button>
        </div>
        <button class="btn" id="copyTabBtn">Copy Content</button>
      </div>
      <div class="tab-body">
        <div class="subj-row" id="subjRow" style="display:none">
          <span style="font-size:11px;color:var(--muted);font-weight:700">SUBJECT:</span>
          <code id="subjCode"></code>
          <button class="btn sm" id="copySubjBtn">Copy Subject</button>
        </div>
        <textarea class="text-box" id="tabText" readonly></textarea>
      </div>
    </section>
  </main>
</div>
<div class="toast" id="toast">Copied!</div>

<script type="application/json" id="portal-data">__PORTAL_DATA_JSON__</script>
<script>
const PORTAL_DATA = JSON.parse(document.getElementById("portal-data").textContent);
const SIDEBAR_FIELDS = PORTAL_DATA.sidebar || [];
const APPS = PORTAL_DATA.apps || [];

let activeBucket = "all";
let filteredApps = [...APPS];
let activeIdx = 0;
let activeTab = "email";
let toastTimer = null;
let serverMode = false;

function showToast(msg, durationMs = 1500) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), durationMs);
}

async function detectServerMode() {
  if (!location.protocol.startsWith("http")) return;
  try {
    const res = await fetch("/api/health", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    if (data && data.ok && data.mode === "local-server") {
      serverMode = true;
      const chip = document.getElementById("modeChip");
      const txt = document.getElementById("modeText");
      chip.classList.add("live");
      chip.title = "Connected to local serve_portal.py — 1-click SENT / EXPIRED updates TRACKER.md directly";
      txt.textContent = data.dry_run ? "Local Server (Dry-Run)" : "Local Server Live";
    }
  } catch (_) {}
}

function isAppExpired(app) {
  return Boolean(app && /expired/i.test(app.status || ""));
}

async function handleStatusAction(app, btn, targetStatus) {
  if (!app || app.bucket === "sent") return;
  if (targetStatus === "EXPIRED" && isAppExpired(app)) return;

  const isExpiredAction = targetStatus === "EXPIRED";
  const cliFlag = isExpiredAction ? "--mark-expired" : "--mark-sent";
  const endpoint = isExpiredAction ? "/api/mark-expired" : "/api/mark-sent";

  if (!serverMode) {
    const cmd = `py tools/serve_portal.py ${cliFlag} ${app.id}`;
    copyText(
      cmd,
      btn,
      `PowerShell ${cliFlag.slice(2)} command`,
      "Static file mode: copied PowerShell command! Launch open_portal.bat for 1-click updates.",
      4200
    );
    return;
  }

  const markSentBtn = document.getElementById("markSentBtn");
  const markExpiredBtn = document.getElementById("markExpiredBtn");
  if (markSentBtn) markSentBtn.disabled = true;
  if (markExpiredBtn) markExpiredBtn.disabled = true;
  btn.textContent = "Saving...";
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: app.id }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error((data && data.error) || `HTTP ${res.status}`);
    }

    app.status = data.status;
    app.bucket = data.bucket || (isExpiredAction ? "skipped" : "sent");
    updatePillCounts();

    const suffix = data.dry_run ? " (dry-run)" : "";
    const remainingReady = APPS.filter(a => a.bucket === "ready");
    if (remainingReady.length > 0) {
      applyFilter(true);
      showToast(`Marked ${app.org} as ${data.status}${suffix} — advanced to next Ready`, 2800);
    } else {
      const targetId = app.id;
      applyFilter(false);
      const keepIdx = filteredApps.findIndex(a => a.id === targetId);
      if (keepIdx >= 0) {
        activeIdx = keepIdx;
        renderApp();
      }
      const doneMsg = isExpiredAction
        ? "no Ready applications remaining."
        : "all Ready applications sent!";
      showToast(`Marked ${app.org} as ${data.status}${suffix} — ${doneMsg}`, 3000);
    }
  } catch (err) {
    renderApp();
    showToast("Failed to update TRACKER.md: " + err.message, 4000);
  }
}

function handleMarkSent(app, btn) {
  return handleStatusAction(app, btn, "SENT");
}

function handleMarkExpired(app, btn) {
  return handleStatusAction(app, btn, "EXPIRED");
}

function copyText(text, btn, label, customToast = null, toastMs = 1500) {
  if (!text) return;
  const finish = () => {
    if (btn) {
      const orig = btn.textContent;
      btn.classList.add("copied");
      btn.textContent = "Copied!";
      setTimeout(() => { btn.classList.remove("copied"); btn.textContent = orig; }, 900);
    }
    showToast(customToast || ("Copied " + (label || "to clipboard")), toastMs);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(finish).catch(() => fallbackCopy(text, finish));
  } else {
    fallbackCopy(text, finish);
  }
}

function fallbackCopy(text, cb) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch (_) {}
  document.body.removeChild(ta);
  cb();
}

function renderSidebar() {
  const wrap = document.getElementById("sidebarFields");
  wrap.innerHTML = "";
  let lastGroup = "";
  SIDEBAR_FIELDS.forEach(f => {
    if (f.group !== lastGroup) {
      const g = document.createElement("div");
      g.className = "sb-group";
      g.textContent = f.group;
      wrap.appendChild(g);
      lastGroup = f.group;
    }
    const row = document.createElement("div");
    row.className = "sb-row";
    row.title = f.value;
    const lbl = document.createElement("span");
    lbl.className = "sb-label";
    lbl.textContent = f.label;
    const val = document.createElement("span");
    val.className = "sb-val";
    val.textContent = f.value;
    const btn = document.createElement("button");
    btn.className = "btn sm";
    btn.textContent = "Copy";
    btn.onclick = () => copyText(f.value, btn, f.label);
    row.append(lbl, val, btn);
    wrap.appendChild(row);
  });
}

function updatePillCounts() {
  const counts = { all: APPS.length };
  APPS.forEach(a => {
    counts[a.bucket] = (counts[a.bucket] || 0) + 1;
  });
  document.querySelectorAll("#statusPills .pill").forEach(btn => {
    const b = btn.dataset.bucket;
    const baseLabel = btn.dataset.label || btn.textContent.trim();
    btn.dataset.label = baseLabel;
    btn.textContent = "";
    btn.append(document.createTextNode(baseLabel));
    const countSpan = document.createElement("span");
    countSpan.className = "pill-count";
    countSpan.textContent = `(${counts[b] || 0})`;
    btn.append(countSpan);
  });
}

function applyFilter(preferReady = false) {
  const q = document.getElementById("searchBox").value.trim().toLowerCase();
  filteredApps = APPS.filter(a => {
    if (activeBucket !== "all" && a.bucket !== activeBucket) return false;
    if (!q) return true;
    return (a.org + " " + a.role + " " + a.id + " " + a.status + " " + a.notes).toLowerCase().includes(q);
  });
  const sel = document.getElementById("appSelect");
  sel.innerHTML = "";
  filteredApps.forEach((a, i) => {
    const opt = document.createElement("option");
    opt.value = String(i);
    const tag = a.bucket.toUpperCase();
    opt.textContent = `[${tag}] ${a.org}${a.role ? " — " + a.role : ""} (${a.date || a.id})`;
    sel.appendChild(opt);
  });
  if (preferReady) {
    const readyIdx = filteredApps.findIndex(a => a.bucket === "ready");
    activeIdx = readyIdx >= 0 ? readyIdx : 0;
  } else {
    activeIdx = 0;
  }
  renderApp();
}

function makeFileCard(title, sub, displayText, copyVal, primaryLabel, toastLabel) {
  const card = document.createElement("div");
  card.className = "file-card";
  const lbl = document.createElement("div");
  lbl.className = "file-label";
  const lblTitle = document.createElement("span");
  lblTitle.textContent = title;
  const lblSub = document.createElement("span");
  lblSub.style.color = "var(--muted)";
  lblSub.style.fontWeight = "500";
  lblSub.style.textTransform = "none";
  lblSub.textContent = sub || "";
  lbl.append(lblTitle, lblSub);
  const val = document.createElement("div");
  val.className = "file-val" + (displayText ? "" : " empty");
  val.title = displayText || "";
  val.textContent = displayText || "Not generated yet";
  const btns = document.createElement("div");
  btns.className = "file-btns";
  const b1 = document.createElement("button");
  b1.className = "btn sm";
  b1.textContent = primaryLabel;
  b1.disabled = !copyVal;
  b1.onclick = () => copyText(copyVal, b1, toastLabel || title);
  btns.appendChild(b1);
  card.append(lbl, val, btns);
  return card;
}

function renderApp() {
  const app = filteredApps[activeIdx];
  const titleEl = document.getElementById("appTitle");
  const subEl = document.getElementById("appSub");
  const markBtn = document.getElementById("markSentBtn");
  const expiredBtn = document.getElementById("markExpiredBtn");
  const linkBtn = document.getElementById("portalLinkBtn");
  const copyUrlBtn = document.getElementById("copyPortalBtn");
  const filesGrid = document.getElementById("filesGrid");
  filesGrid.innerHTML = "";

  if (!app) {
    titleEl.textContent = "No matching applications";
    subEl.textContent = "Clear search or pick another status filter.";
    markBtn.style.display = "none";
    expiredBtn.style.display = "none";
    linkBtn.style.display = "none";
    copyUrlBtn.style.display = "none";
    document.getElementById("subjRow").style.display = "none";
    document.getElementById("tabText").value = "";
    return;
  }

  document.getElementById("appSelect").value = String(activeIdx);
  titleEl.innerHTML = `${escapeHtml(app.org)}${app.role ? " — " + escapeHtml(app.role) : ""} <span class="badge b-${app.bucket}">${escapeHtml(app.status)}</span>`;
  subEl.textContent = `Folder: ${app.id}  •  Date: ${app.date || "—"}  •  Follow-up: ${app.followup || "—"}`;

  if (app.bucket === "reference") {
    markBtn.style.display = "none";
    expiredBtn.style.display = "none";
  } else if (app.bucket === "sent") {
    markBtn.style.display = "inline-flex";
    markBtn.className = "btn is-sent";
    markBtn.textContent = "\u2713 Sent";
    markBtn.disabled = true;
    markBtn.title = "Already marked " + app.status;
    markBtn.onclick = null;
    expiredBtn.style.display = "none";
    expiredBtn.onclick = null;
  } else if (isAppExpired(app)) {
    markBtn.style.display = "none";
    markBtn.onclick = null;
    expiredBtn.style.display = "inline-flex";
    expiredBtn.className = "btn is-expired";
    expiredBtn.textContent = "\u2715 Expired";
    expiredBtn.disabled = true;
    expiredBtn.title = "Already marked " + app.status;
    expiredBtn.onclick = null;
  } else {
    markBtn.style.display = "inline-flex";
    markBtn.className = "btn mark-sent";
    markBtn.textContent = "Mark Applied (SENT)";
    markBtn.disabled = false;
    markBtn.title = serverMode
      ? "Update TRACKER.md to SENT and advance to next Ready app"
      : "Copies PowerShell command (use open_portal.bat for 1-click updates)";
    markBtn.onclick = () => handleMarkSent(app, markBtn);

    expiredBtn.style.display = "inline-flex";
    expiredBtn.className = "btn mark-expired";
    expiredBtn.textContent = "Expired / Cannot Apply";
    expiredBtn.disabled = false;
    expiredBtn.title = serverMode
      ? "Update TRACKER.md to EXPIRED and advance to next Ready app"
      : "Copies PowerShell command (use open_portal.bat for 1-click updates)";
    expiredBtn.onclick = () => handleMarkExpired(app, expiredBtn);
  }

  if (app.portal_url) {
    linkBtn.href = app.portal_url;
    linkBtn.style.display = "inline-flex";
    copyUrlBtn.style.display = "inline-flex";
    copyUrlBtn.onclick = () => copyText(app.portal_url, copyUrlBtn, "Portal URL");
  } else {
    linkBtn.style.display = "none";
    copyUrlBtn.style.display = "none";
  }

  filesGrid.appendChild(makeFileCard(
    "1. Upload Folder Path", "Paste in address bar",
    app.folder_path, app.folder_path, "Copy Folder Path", "Output Folder Path"
  ));
  filesGrid.appendChild(makeFileCard(
    "2. CV PDF", app.cv_pdf_name ? "Select inside folder" : "",
    app.cv_pdf_name, app.cv_pdf_name ? app.folder_path : "", "Copy Folder Path", "Output Folder Path"
  ));
  const clName = app.cl_pdf_name || app.combo_pdf_name;
  const clTitle = app.cl_pdf_name ? "3. Cover Letter PDF" : (app.combo_pdf_name ? "3. Combined Application PDF" : "3. Cover Letter PDF");
  filesGrid.appendChild(makeFileCard(
    clTitle, clName ? "Select inside folder" : "",
    clName, clName ? app.folder_path : "", "Copy Folder Path", "Output Folder Path"
  ));

  renderTab(app);
}

function renderTab(app) {
  const subjRow = document.getElementById("subjRow");
  const subjCode = document.getElementById("subjCode");
  const copySubjBtn = document.getElementById("copySubjBtn");
  const ta = document.getElementById("tabText");
  const copyTabBtn = document.getElementById("copyTabBtn");

  let content = "";
  subjRow.style.display = "none";

  if (activeTab === "email") {
    if (app.email_subject) {
      subjRow.style.display = "flex";
      subjCode.textContent = app.email_subject;
      copySubjBtn.onclick = () => copyText(app.email_subject, copySubjBtn, "Email Subject");
    }
    content = app.email_body || "(No email.md / outreach.md in this folder)";
  } else if (activeTab === "letter") {
    content = app.cover_letter_text || "(No cover-letter.tex in this folder)";
  } else if (activeTab === "cv") {
    content = app.cv_text || "(No CV.tex in this folder)";
  } else {
    const parts = [
      `Organisation: ${app.org}`,
      `Role: ${app.role}`,
      `Status: ${app.status}`,
      `Date: ${app.date}`,
      `Follow-up: ${app.followup}`,
      `Portal URL: ${app.portal_url || "—"}`,
      `Folder: ${app.folder_path}`,
      "",
      `Notes:\n${app.notes || "—"}`
    ];
    if (app.combo_pdf_path) parts.push(`\nCombined PDF: ${app.combo_pdf_path}`);
    content = parts.join("\n");
  }
  ta.value = content;
  copyTabBtn.onclick = () => copyText(ta.value, copyTabBtn, activeTab.toUpperCase() + " text");
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

document.getElementById("searchBox").addEventListener("input", () => applyFilter());
document.getElementById("appSelect").addEventListener("change", e => { activeIdx = Number(e.target.value); renderApp(); });
document.getElementById("prevBtn").addEventListener("click", () => { if (filteredApps.length) { activeIdx = (activeIdx - 1 + filteredApps.length) % filteredApps.length; renderApp(); } });
document.getElementById("nextBtn").addEventListener("click", () => { if (filteredApps.length) { activeIdx = (activeIdx + 1) % filteredApps.length; renderApp(); } });
document.getElementById("statusPills").addEventListener("click", e => {
  const btn = e.target.closest(".pill");
  if (!btn) return;
  document.querySelectorAll(".pill").forEach(p => p.classList.remove("active"));
  btn.classList.add("active");
  activeBucket = btn.dataset.bucket;
  applyFilter();
});
document.getElementById("tabBtns").addEventListener("click", e => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  btn.classList.add("active");
  activeTab = btn.dataset.tab;
  if (filteredApps[activeIdx]) renderTab(filteredApps[activeIdx]);
});

renderSidebar();
updatePillCounts();
applyFilter(true);
detectServerMode().then(() => { if (filteredApps[activeIdx]) renderApp(); });
</script>
</body>
</html>
"""


def main() -> int:
    cand = yaml.safe_load((PROFILE_DIR / "candidate.yaml").read_text(encoding="utf-8"))
    tracker = parse_tracker()
    apps = collect_applications(tracker, cand)
    sidebar = build_sidebar_fields(cand)

    portal_data_json = safe_inline_json({"sidebar": sidebar, "apps": apps})
    # Sanity-check that embedded JSON round-trips cleanly
    parsed = json.loads(portal_data_json)
    assert len(parsed["apps"]) == len(apps) and len(parsed["sidebar"]) == len(sidebar)

    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    rendered = (
        HTML_TEMPLATE
        .replace("__UPDATED__", html.escape(datetime.now().strftime("%Y-%m-%d %H:%M")))
        .replace("__PORTAL_DATA_JSON__", portal_data_json)
    )
    OUT_HTML.write_text(rendered, encoding="utf-8")
    ready_count = sum(1 for a in apps if a["bucket"] == "ready")
    print(f"Built {OUT_HTML.relative_to(ROOT)} ({len(apps)} applications, {ready_count} ready, {len(sidebar)} pinned profile fields)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
