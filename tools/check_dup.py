"""Fast deduplication and persistent backlog manager for job sourcing.

Reads applications/TRACKER.md and opportunities/backlog.md directly in Python so
agents never have to load the full TRACKER.md into context during discovery.

Usage examples:
  py tools/check_dup.py --count
  py tools/check_dup.py --list
  py tools/check_dup.py --lookup "Futu"
  py tools/check_dup.py --url "https://example.com/jobs/analyst"
  py tools/check_dup.py --company "Lalamove" --role "Business Data Analyst"
  py tools/check_dup.py --check --item "Acme | AI Engineer | https://..."
  py tools/check_dup.py --add --company "Acme" --role "AI Engineer" --url "https://..." --source "JobsDB" --notes "Fresh grad"
  py tools/check_dup.py --add --stdin
  py tools/check_dup.py --pop 5
  py tools/check_dup.py --prune
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse
import argparse
import csv
import io
import json
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TRACKER = ROOT / "applications" / "TRACKER.md"
DEFAULT_BACKLOG = ROOT / "opportunities" / "backlog.md"
DEFAULT_MAX_PER_COMPANY = 3

INACTIVE_STATUS_MARKERS = ("expired", "skipped", "not applying", "withdrawn")

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "refid", "oga", "locale", "source", "src", "trk", "trackingid",
    "fbclid", "gclid", "gh_src", "lever-source", "lever-origin", "origin",
}

CORP_SUFFIXES = {
    "limited", "ltd", "inc", "incorporated", "llc", "llp", "pte", "plc",
    "corp", "corporation", "co", "company", "holdings", "holding", "group",
    "asia", "pacific", "hk", "hong", "kong", "china", "international",
    "global", "services", "solutions", "technologies", "technology", "sar",
}

ROLE_STOPWORDS = {
    "the", "of", "and", "in", "for", "at", "to", "a", "an", "hk", "sar",
    "hong", "kong", "f", "m", "with", "or",
}

URL_RE = re.compile(r"(?:https?://|mailto:)[^\s)\]>\"'`]+", re.IGNORECASE)

BACKLOG_HEADER = """# Opportunity Backlog

Persistent queue of verified, unapplied job leads. Popped first before running fresh web searches.
Managed via `py tools/check_dup.py` (`--count`, `--list`, `--check`, `--add`, `--pop 5`, `--prune`) and `py tools/fetch_ats.py --to-backlog`.

- Last ATS scan: {last_ats}

| Added | Company | Role | URL | Source | Notes |
|---|---|---|---|---|---|
"""


def _clean_cell(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("|", "/")).strip()


def _unwrap_md_url(cell: str) -> str:
    cell = (cell or "").strip()
    m = re.search(r"\]\(([^)]+)\)", cell)
    if m:
        return m.group(1).strip()
    m = URL_RE.search(cell)
    return m.group(0).rstrip(".,;:") if m else cell


def canonicalize_url(raw_url: str) -> set[str]:
    """Return canonical dedup keys for a single URL (generic + provider job ID)."""
    keys: set[str] = set()
    url = (raw_url or "").strip().rstrip(".,;:")
    if not url:
        return keys
    low = url.lower()
    if low.startswith("mailto:"):
        addr = low.split("?", 1)[0].strip()
        keys.add(addr)
        return keys

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", parsed.path)
    path_no_apply = re.sub(r"/apply$", "", path, flags=re.IGNORECASE)
    kept_q = sorted(
        (k.lower(), v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    )
    if host:
        q_str = urlencode(kept_q)
        norm = f"url:{host}{path_no_apply.lower()}" + (f"?{q_str}" if q_str else "")
        keys.add(norm)

    # Provider-specific stable requisition IDs
    patterns = [
        (r"jobsdb\.com/(?:[a-z]{2}/)?job/(\d+)", lambda m: f"jobsdb:{m.group(1)}"),
        (r"linkedin\.com/jobs/view/(?:[^/?#]*?-)?(\d+)", lambda m: f"linkedin:{m.group(1)}"),
        (r"apply\.workable\.com/([^/]+)/j/([a-z0-9]+)", lambda m: f"workable:{m.group(1)}:{m.group(2)}"),
        (r"apply\.workable\.com/(?:[^/]+/)?j/([a-z0-9]+)", lambda m: f"workable_id:{m.group(1)}"),
        (r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", lambda m: f"lever:{m.group(1)}:{m.group(2)}"),
        (r"greenhouse\.io/[^/]+/jobs/(\d+)", lambda m: f"greenhouse:{m.group(1)}"),
        (r"greenhouse\.io/embed/job_app\?.*?\btoken=(\d+)", lambda m: f"greenhouse:{m.group(1)}"),
        (r"[?&]gh_jid=(\d+)", lambda m: f"greenhouse:{m.group(1)}"),
        (r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", lambda m: f"ashby:{m.group(1)}:{m.group(2)}"),
        (r"indeed\.com/viewjob\?.*?\bjk=([a-z0-9]+)", lambda m: f"indeed:{m.group(1)}"),
        (r"recruit\.com\.hk/.*?\b(?:joborder|jobordertxt)=([a-z0-9]+)", lambda m: f"recruit:{m.group(1)}"),
        (r"jobs\.smartrecruiters\.com/[^/]+/(\d+)", lambda m: f"smartrecruiters:{m.group(1)}"),
        (r"careers\.hkpc\.org/(?:job/[^/]+|talentcommunity/apply)/(\d+)", lambda m: f"hkpc:{m.group(1)}"),
        (r"careers\.ey\.com/talentcommunity/apply/(\d+)", lambda m: f"ey:{m.group(1)}"),
        (r"jobs\.polyu\.edu\.hk/apply\.php\?.*?\bjob=(\d+)", lambda m: f"polyu:{m.group(1)}"),
        (r"myworkdayjobs\.com/.*?(jr\d{5,})", lambda m: f"workday:{m.group(1)}"),
        (r"[?&]ljobid=(\d+)", lambda m: f"pageup:{m.group(1)}"),
        (r"[?&]postid=([a-z0-9]+)", lambda m: f"hkmc:{m.group(1)}"),
    ]
    for pat, fmt in patterns:
        m = re.search(pat, low)
        if m:
            keys.add(fmt(m))
    return keys


def extract_url_keys_from_text(text: str) -> set[str]:
    """Extract canonical URL and board-ID keys from free-form text (e.g. TRACKER Notes)."""
    keys: set[str] = set()
    if not text:
        return keys
    for m in URL_RE.finditer(text):
        keys.update(canonicalize_url(m.group(0)))
    low = text.lower()
    for m in re.finditer(r"\bjobsdb(?:\s+hong\s+kong)?\s+(\d{7,10})\b", low):
        keys.add(f"jobsdb:{m.group(1)}")
    for m in re.finditer(r"\blinkedin\s+(\d{9,12})\b", low):
        keys.add(f"linkedin:{m.group(1)}")
    for m in re.finditer(r"\brecruit(?:\.com\.hk)?\s+(l\d{8,12})\b", low):
        keys.add(f"recruit:{m.group(1)}")
    for m in re.finditer(r"\bworkable\s+([a-z0-9]{10})\b", low):
        keys.add(f"workable_id:{m.group(1)}")
    return keys


def canonical_company_key(name: str) -> str:
    """Normalize company names for duplicate matching."""
    text = (name or "").strip().lower()
    if not text:
        return ""
    # Strip parenthetical suffixes like "(regional office)" when text remains outside
    stripped = re.sub(r"\([^)]*\)", " ", text).strip()
    if stripped:
        text = stripped
    # Take primary brand before spaced separators or slash-separated brand aliases
    text = re.split(r"\s+(?:/|—|–|·|\|)\s+|/", text, maxsplit=1)[0].strip()
    raw = re.findall(r"[a-z0-9]+", text)
    if not raw:
        raw = re.findall(r"[a-z0-9]+", (name or "").lower())
    filtered = [t for t in raw if t not in CORP_SUFFIXES]
    key = " ".join(filtered if filtered else raw)
    return key


def is_active_entry(entry: dict) -> bool:
    """Return True for active tracker/backlog roles (ignoring EXPIRED/SKIPPED)."""
    kind = (entry.get("source_kind") or "").lower()
    if kind in {"backlog", "batch"}:
        return True
    status = (entry.get("status") or "").strip().lower()
    if not status:
        return True
    return not any(marker in status for marker in INACTIVE_STATUS_MARKERS)


def company_tokens(name: str) -> set[str]:
    key = canonical_company_key(name)
    if key:
        return set(key.split())
    raw = re.findall(r"[a-z0-9]+", (name or "").lower())
    filtered = [t for t in raw if t not in CORP_SUFFIXES]
    return set(filtered if filtered else raw)


def companies_match(a: str, b: str) -> bool:
    ka, kb = canonical_company_key(a), canonical_company_key(b)
    if ka and kb and ka == kb:
        return True
    na = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).strip()
    nb = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).strip()
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = company_tokens(a), company_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    shorter, longer = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return shorter <= longer and len("".join(shorter)) >= 2


def role_tokens(role: str) -> set[str]:
    text = (role or "").lower()
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\b202\d\s+fresh\s+grad(?:uate)?\s*(?:hire|program(?:me)?)?\b", " ", text)
    text = re.sub(r"\bwelcome\s+fresh(?:\s+graduate)?s?\b", " ", text)
    text = re.sub(r"\bhong\s+kong(?:\s+sar)?\b", " ", text)
    text = re.sub(r"\b(?:full|part)[\s-]time\b", " ", text)
    text = re.sub(r"\b(?:ref|req)[:.\s]+[a-z0-9/_-]+\b", " ", text)
    text = re.sub(r"\b\d+k\s*[-–]\s*\d+k\b", " ", text)
    text = re.sub(r"\([a-z0-9/_-]{6,}\)", " ", text)
    tokens = [t for t in re.findall(r"[a-z0-9]+", text) if t not in ROLE_STOPWORDS]
    if not tokens:
        tokens = re.findall(r"[a-z0-9]+", (role or "").lower())
    return set(tokens)


def roles_match(a: str, b: str) -> bool:
    ta, tb = role_tokens(a), role_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter >= 2 and (inter / union) >= 0.80


def load_tracker(path: Path = DEFAULT_TRACKER) -> list[dict]:
    entries: list[dict] = []
    if not path.exists():
        return entries
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or not cells[0][:4].isdigit():
            continue
        company = cells[1]
        role = cells[2]
        folder = cells[3].strip("` ")
        status = cells[4]
        notes = cells[6] if len(cells) >= 7 else ""
        keys = extract_url_keys_from_text(notes)
        entries.append({
            "source_kind": "tracker",
            "date": cells[0],
            "company": company,
            "role": role,
            "folder": folder,
            "status": status,
            "notes": notes,
            "url_keys": keys,
        })
    return entries


def read_backlog(path: Path = DEFAULT_BACKLOG) -> tuple[str, list[dict]]:
    """Return (last_ats_scan, leads) from opportunities/backlog.md."""
    last_ats = "none"
    leads: list[dict] = []
    if not path.exists():
        return last_ats, leads
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*-\s*Last ATS scan:\s*(\S+)", line, re.IGNORECASE)
        if m:
            last_ats = m.group(1).strip()
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not cells[0][:4].isdigit():
            continue
        url = _unwrap_md_url(cells[3])
        source = cells[4] if len(cells) >= 5 else ""
        notes = cells[5] if len(cells) >= 6 else ""
        leads.append({
            "source_kind": "backlog",
            "added": cells[0],
            "company": cells[1],
            "role": cells[2],
            "url": url,
            "source": source,
            "notes": notes,
            "url_keys": canonicalize_url(url),
        })
    return last_ats, leads


def write_backlog(
    leads: list[dict],
    last_ats: str = "none",
    path: Path = DEFAULT_BACKLOG,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [BACKLOG_HEADER.format(last_ats=last_ats or "none").rstrip("\n")]
    for item in leads:
        added = _clean_cell(item.get("added") or date.today().isoformat())
        company = _clean_cell(item.get("company", ""))
        role = _clean_cell(item.get("role", ""))
        url = _clean_cell(item.get("url", ""))
        source = _clean_cell(item.get("source", ""))
        notes = _clean_cell(item.get("notes", ""))
        lines.append(f"| {added} | {company} | {role} | {url} | {source} | {notes} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class DupIndex:
    """In-memory index over TRACKER.md and/or backlog.md for fast dedup and company-cap checks."""

    def __init__(self, entries: list[dict]):
        self.entries = list(entries)
        self.by_url_key: dict[str, dict] = {}
        self.company_counts: dict[str, int] = {}
        for entry in self.entries:
            for k in entry.get("url_keys") or set():
                self.by_url_key.setdefault(k, entry)
            if is_active_entry(entry):
                ckey = canonical_company_key(entry.get("company", ""))
                if ckey:
                    self.company_counts[ckey] = self.company_counts.get(ckey, 0) + 1

    def add_seen(self, item: dict) -> None:
        entry = {
            "source_kind": item.get("source_kind", "batch"),
            "company": item.get("company", ""),
            "role": item.get("role", ""),
            "status": item.get("status", "queued"),
            "url_keys": canonicalize_url(item.get("url", "")),
        }
        self.entries.append(entry)
        for k in entry["url_keys"]:
            self.by_url_key.setdefault(k, entry)
        if is_active_entry(entry):
            ckey = canonical_company_key(entry.get("company", ""))
            if ckey:
                self.company_counts[ckey] = self.company_counts.get(ckey, 0) + 1

    def company_count(self, company: str) -> int:
        ckey = canonical_company_key(company)
        return self.company_counts.get(ckey, 0) if ckey else 0

    def is_company_capped(
        self,
        company: str,
        max_per_company: int = DEFAULT_MAX_PER_COMPANY,
    ) -> tuple[bool, int, str]:
        ckey = canonical_company_key(company)
        cnt = self.company_counts.get(ckey, 0) if ckey else 0
        if max_per_company <= 0 or not ckey:
            return False, cnt, ckey
        return cnt >= max_per_company, cnt, ckey

    def find_match(self, company: str = "", role: str = "", url: str = "") -> tuple[dict | None, str]:
        for k in canonicalize_url(url):
            if k in self.by_url_key:
                return self.by_url_key[k], f"url ({k})"
        if company and role:
            for entry in self.entries:
                if companies_match(company, entry.get("company", "")) and roles_match(role, entry.get("role", "")):
                    return entry, "company+role"
        return None, ""


def build_index(
    tracker_path: Path = DEFAULT_TRACKER,
    backlog_path: Path = DEFAULT_BACKLOG,
    include_backlog: bool = True,
) -> tuple[DupIndex, list[dict], str, list[dict]]:
    tracker = load_tracker(tracker_path)
    last_ats, backlog = read_backlog(backlog_path)
    combined = tracker + (backlog if include_backlog else [])
    return DupIndex(combined), tracker, last_ats, backlog


def add_leads(
    candidates: list[dict],
    tracker_path: Path = DEFAULT_TRACKER,
    backlog_path: Path = DEFAULT_BACKLOG,
    dry_run: bool = False,
    set_last_ats: str | None = None,
    max_per_company: int = DEFAULT_MAX_PER_COMPANY,
) -> tuple[list[dict], list[tuple[dict, str]], int]:
    """Append only unseen, under-cap candidates into backlog.md. Returns (added, skipped, total_backlog)."""
    idx, _, last_ats, backlog = build_index(tracker_path, backlog_path, include_backlog=True)
    added: list[dict] = []
    skipped: list[tuple[dict, str]] = []
    today = date.today().isoformat()

    for c in candidates:
        company = _clean_cell(c.get("company", ""))
        role = _clean_cell(c.get("role", ""))
        url = _clean_cell(c.get("url", ""))
        if not (url or (company and role)):
            continue
        match, reason = idx.find_match(company=company, role=role, url=url)
        if match is not None:
            src = match.get("source_kind", "seen")
            skipped.append((c, f"{src}:{reason}"))
            continue
        capped, cnt, ckey = idx.is_company_capped(company, max_per_company)
        if capped:
            skipped.append((c, f"company_cap:{ckey} ({cnt}/{max_per_company})"))
            continue
        row = {
            "added": _clean_cell(c.get("added") or today),
            "company": company,
            "role": role,
            "url": url,
            "source": _clean_cell(c.get("source", "")),
            "notes": _clean_cell(c.get("notes", "")),
        }
        added.append(row)
        idx.add_seen(row)

    new_backlog = backlog + added
    new_last_ats = set_last_ats if set_last_ats is not None else last_ats
    if not dry_run and (added or set_last_ats is not None or not backlog_path.exists()):
        write_backlog(new_backlog, last_ats=new_last_ats, path=backlog_path)
    return added, skipped, len(new_backlog)


def pop_leads(
    count: int = 5,
    tracker_path: Path = DEFAULT_TRACKER,
    backlog_path: Path = DEFAULT_BACKLOG,
    dry_run: bool = False,
    max_per_company: int = DEFAULT_MAX_PER_COMPANY,
) -> tuple[list[dict], list[dict], int]:
    """Pop up to `count` unapplied leads round-robin by company, auto-pruning tracked/over-cap rows."""
    tracker_idx, _, last_ats, backlog = build_index(tracker_path, backlog_path, include_backlog=False)
    pruned: list[dict] = []
    eligible: list[dict] = []

    for row in backlog:
        match, _ = tracker_idx.find_match(row["company"], row["role"], row["url"])
        if match is not None:
            pruned.append(row)
            continue
        capped, _, _ = tracker_idx.is_company_capped(row["company"], max_per_company)
        if capped:
            pruned.append(row)
            continue
        eligible.append(row)
        tracker_idx.add_seen(row)

    if count <= 0:
        popped: list[dict] = []
        remaining = eligible
    else:
        # Round-robin by canonical company key: at most 1 per company per pass
        buckets: dict[str, list[int]] = {}
        order: list[str] = []
        for i, row in enumerate(eligible):
            ckey = canonical_company_key(row["company"]) or f"__row_{i}"
            if ckey not in buckets:
                buckets[ckey] = []
                order.append(ckey)
            buckets[ckey].append(i)

        popped_indices: list[int] = []
        while len(popped_indices) < count:
            picked_any = False
            for ckey in order:
                if buckets[ckey]:
                    popped_indices.append(buckets[ckey].pop(0))
                    picked_any = True
                    if len(popped_indices) >= count:
                        break
            if not picked_any:
                break

        popped_set = set(popped_indices)
        popped = [eligible[i] for i in popped_indices]
        remaining = [row for i, row in enumerate(eligible) if i not in popped_set]

    if not dry_run and (popped or pruned):
        write_backlog(remaining, last_ats=last_ats, path=backlog_path)
    return popped, pruned, len(remaining)


def parse_item_line(line: str) -> dict | None:
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    if text.startswith("{"):
        obj = json.loads(text)
        return {
            "company": obj.get("company") or obj.get("org") or obj.get("employer") or "",
            "role": obj.get("role") or obj.get("title") or "",
            "url": obj.get("url") or obj.get("link") or "",
            "source": obj.get("source") or "",
            "notes": obj.get("notes") or "",
        }
    if "|" in text:
        parts = [p.strip() for p in text.strip("|").split("|")]
        if len(parts) >= 2 and parts[0].lower() in {"company", "employer", "added"}:
            return None
        if all(set(p) <= {"-", ":"} for p in parts if p):
            return None
        # Handle either "Company | Role | URL [| Source | Notes]" or URL-only
        return {
            "company": parts[0] if len(parts) >= 1 else "",
            "role": parts[1] if len(parts) >= 2 else "",
            "url": _unwrap_md_url(parts[2]) if len(parts) >= 3 else "",
            "source": parts[3] if len(parts) >= 4 else "",
            "notes": parts[4] if len(parts) >= 5 else "",
        }
    if re.match(r"^(?:https?://|mailto:)", text, re.IGNORECASE):
        return {"company": "", "role": "", "url": text, "source": "", "notes": ""}
    return None


def parse_candidates_text(raw: str) -> list[dict]:
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        data = json.loads(stripped)
        out = []
        for obj in data:
            if isinstance(obj, str):
                parsed = parse_item_line(obj)
                if parsed:
                    out.append(parsed)
            elif isinstance(obj, dict):
                out.append({
                    "company": obj.get("company") or obj.get("org") or obj.get("employer") or "",
                    "role": obj.get("role") or obj.get("title") or "",
                    "url": obj.get("url") or obj.get("link") or "",
                    "source": obj.get("source") or "",
                    "notes": obj.get("notes") or "",
                })
        return out
    if stripped.startswith("{") and "\n" not in stripped:
        parsed = parse_item_line(stripped)
        return [parsed] if parsed else []
    # Check CSV header
    first_line = stripped.splitlines()[0].lower()
    if "," in first_line and "|" not in first_line and any(k in first_line for k in ("company", "employer", "url", "role", "title")):
        reader = csv.DictReader(io.StringIO(stripped))
        out = []
        for row in reader:
            low_row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            out.append({
                "company": low_row.get("company") or low_row.get("employer") or low_row.get("org") or "",
                "role": low_row.get("role") or low_row.get("title") or "",
                "url": _unwrap_md_url(low_row.get("url") or low_row.get("link") or ""),
                "source": low_row.get("source") or "",
                "notes": low_row.get("notes") or "",
            })
        return out
    out = []
    for line in stripped.splitlines():
        parsed = parse_item_line(line)
        if parsed:
            out.append(parsed)
    return out


def _collect_candidates(args: argparse.Namespace) -> list[dict]:
    items: list[dict] = []
    if args.company or args.role or args.url:
        items.append({
            "company": args.company or "",
            "role": args.role or "",
            "url": args.url or "",
            "source": args.source or "",
            "notes": args.notes or "",
        })
    for raw in args.item or []:
        parsed = parse_item_line(raw)
        if parsed:
            items.append(parsed)
    for raw in args.positional or []:
        parsed = parse_item_line(raw)
        if parsed:
            items.append(parsed)
    if args.file:
        items.extend(parse_candidates_text(Path(args.file).read_text(encoding="utf-8")))
    if args.stdin:
        items.extend(parse_candidates_text(sys.stdin.read()))
    return items


def _fmt_lead(row: dict) -> str:
    parts = [row.get("company") or "(no company)", row.get("role") or "(no role)"]
    if row.get("url"):
        parts.append(row["url"])
    if row.get("source"):
        parts.append(f"[{row['source']}]")
    if row.get("notes"):
        parts.append(f"— {row['notes']}")
    return " | ".join(parts[:3]) + (" " + " ".join(parts[3:]) if len(parts) > 3 else "")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Deduplicate job leads against TRACKER.md + backlog.md and manage opportunities/backlog.md.")
    parser.add_argument("positional", nargs="*", help="Candidate URLs or 'Company | Role | URL' items to check/add")
    parser.add_argument("--tracker", default=str(DEFAULT_TRACKER), help="Path to TRACKER.md")
    parser.add_argument("--backlog", default=str(DEFAULT_BACKLOG), help="Path to backlog.md")
    parser.add_argument("--check", action="store_true", help="Check candidates and return only NEW unseen ones (default mode)")
    parser.add_argument("--add", action="store_true", help="Append unseen candidates to backlog.md")
    parser.add_argument("--pop", type=int, metavar="N", help="Pop up to N unapplied leads from backlog.md")
    parser.add_argument("--count", action="store_true", help="Print backlog and tracker counts")
    parser.add_argument("--list", action="store_true", help="List queued leads in backlog.md")
    parser.add_argument("--prune", action="store_true", help="Remove backlog rows already in TRACKER.md or over per-company cap")
    parser.add_argument("--lookup", metavar="QUERY", help="Search TRACKER.md & backlog.md by company, role, folder, or URL substring")
    parser.add_argument("--max-per-company", type=int, default=DEFAULT_MAX_PER_COMPANY, help=f"Max active roles per canonical company across TRACKER + backlog (default: {DEFAULT_MAX_PER_COMPANY}; 0 disables)")
    parser.add_argument("--company", default="", help="Candidate company name")
    parser.add_argument("--role", default="", help="Candidate role title")
    parser.add_argument("--url", default="", help="Candidate posting/apply URL")
    parser.add_argument("--source", default="", help="Lead source (e.g. JobsDB, LinkedIn, ATS)")
    parser.add_argument("--notes", default="", help="Short notes (eligibility, deadline, fit)")
    parser.add_argument("--item", action="append", help="Repeatable 'Company | Role | URL [| Source | Notes]' item")
    parser.add_argument("--file", help="Read candidates from JSON, JSONL, CSV, or pipe-separated file")
    parser.add_argument("--stdin", action="store_true", help="Read candidates from stdin")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying backlog.md")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    parser.add_argument("--verbose", action="store_true", help="Also report skipped duplicates")
    args = parser.parse_args(argv)

    tracker_path = Path(args.tracker)
    backlog_path = Path(args.backlog)

    if args.count:
        _, tracker, last_ats, backlog = build_index(tracker_path, backlog_path)
        if args.as_json:
            print(json.dumps({"backlog": len(backlog), "tracker": len(tracker), "last_ats_scan": last_ats}))
        else:
            print(f"backlog: {len(backlog)} | tracker: {len(tracker)} | last_ats_scan: {last_ats}")
        return 0

    if args.list:
        last_ats, backlog = read_backlog(backlog_path)
        if args.as_json:
            print(json.dumps({"last_ats_scan": last_ats, "leads": [{k: v for k, v in r.items() if k not in {"url_keys", "source_kind"}} for r in backlog]}, ensure_ascii=False, indent=2))
        else:
            print(f"Backlog ({len(backlog)} queued, last ATS scan: {last_ats}):")
            for i, row in enumerate(backlog, 1):
                print(f"  {i}. {_fmt_lead(row)}")
        return 0

    if args.lookup:
        q = args.lookup.strip().lower()
        q_keys = canonicalize_url(args.lookup)
        _, tracker, _, backlog = build_index(tracker_path, backlog_path)
        hits = []
        for entry in tracker + backlog:
            hay = " ".join([entry.get("company", ""), entry.get("role", ""), entry.get("folder", ""), entry.get("notes", ""), entry.get("url", "")]).lower()
            if q in hay or (q_keys and (q_keys & entry.get("url_keys", set()))):
                hits.append({k: v for k, v in entry.items() if k != "url_keys"})
        if args.as_json:
            print(json.dumps(hits, ensure_ascii=False, indent=2))
        else:
            print(f"Lookup '{args.lookup}': {len(hits)} match(es)")
            for h in hits:
                if h["source_kind"] == "tracker":
                    print(f"  [TRACKER | {h['status']}] {h['company']} | {h['role']} | {h['folder']}")
                else:
                    print(f"  [BACKLOG | {h['added']}] {_fmt_lead(h)}")
        return 0

    if args.prune:
        popped, pruned, remaining = pop_leads(
            0, tracker_path, backlog_path, dry_run=args.dry_run, max_per_company=args.max_per_company
        )
        tag = "[dry-run] " if args.dry_run else ""
        if args.as_json:
            print(json.dumps({"dry_run": args.dry_run, "pruned": len(pruned), "remaining": remaining}))
        else:
            print(f"{tag}Pruned {len(pruned)} tracked/over-cap row(s). Backlog remaining: {remaining}.")
        return 0

    if args.pop is not None:
        popped, pruned, remaining = pop_leads(
            max(args.pop, 0), tracker_path, backlog_path, dry_run=args.dry_run, max_per_company=args.max_per_company
        )
        clean_popped = [{k: v for k, v in r.items() if k not in {"url_keys", "source_kind"}} for r in popped]
        tag = "[dry-run] " if args.dry_run else ""
        if args.as_json:
            print(json.dumps({"dry_run": args.dry_run, "popped": clean_popped, "pruned": len(pruned), "remaining": remaining}, ensure_ascii=False, indent=2))
        else:
            note = f" (auto-pruned {len(pruned)} tracked/over-cap)" if pruned else ""
            print(f"{tag}Popped {len(popped)} lead(s){note}. Remaining in backlog: {remaining}.")
            for i, row in enumerate(popped, 1):
                print(f"  {i}. {_fmt_lead(row)}")
        return 0

    candidates = _collect_candidates(args)
    if args.add:
        added, skipped, total = add_leads(
            candidates,
            tracker_path,
            backlog_path,
            dry_run=args.dry_run,
            max_per_company=args.max_per_company,
        )
        cap_skips = sum(1 for _, r in skipped if r.startswith("company_cap:"))
        dup_skips = len(skipped) - cap_skips
        tag = "[dry-run] " if args.dry_run else ""
        if args.as_json:
            print(json.dumps({
                "dry_run": args.dry_run,
                "added": added,
                "skipped": len(skipped),
                "skipped_duplicates": dup_skips,
                "skipped_capped": cap_skips,
                "backlog_total": total,
            }, ensure_ascii=False, indent=2))
        else:
            print(f"{tag}Added {len(added)} new lead(s), skipped {dup_skips} duplicate(s) and {cap_skips} over-cap. Backlog total: {total}.")
            for row in added:
                print(f"  + {_fmt_lead(row)}")
            if args.verbose:
                for cand, reason in skipped:
                    label = "CAP" if reason.startswith("company_cap:") else "DUP"
                    print(f"  = {label} ({reason}): {_fmt_lead(cand)}")
        return 0

    if not candidates:
        parser.print_help()
        return 1

    # Default / --check mode: filter candidates and return ONLY unseen, under-cap NEW ones
    idx, _, _, _ = build_index(tracker_path, backlog_path, include_backlog=True)
    new_items, dup_items, cap_items = [], [], []
    for c in candidates:
        match, reason = idx.find_match(c.get("company", ""), c.get("role", ""), c.get("url", ""))
        if match is not None:
            dup_items.append((c, f"{match.get('source_kind', 'seen')}:{reason}"))
            continue
        capped, cnt, ckey = idx.is_company_capped(c.get("company", ""), args.max_per_company)
        if capped:
            cap_items.append((c, f"company_cap:{ckey} ({cnt}/{args.max_per_company})"))
            continue
        new_items.append(c)
        idx.add_seen(c)
    if args.as_json:
        print(json.dumps({
            "checked": len(candidates),
            "new": new_items,
            "duplicates": len(dup_items),
            "capped": len(cap_items),
        }, ensure_ascii=False, indent=2))
    else:
        print(f"Checked {len(candidates)}: {len(new_items)} NEW, {len(dup_items)} duplicate(s), {len(cap_items)} over-cap.")
        for row in new_items:
            print(f"  NEW  {_fmt_lead(row)}")
        if args.verbose:
            for cand, reason in dup_items:
                print(f"  DUP  ({reason}) {_fmt_lead(cand)}")
            for cand, reason in cap_items:
                print(f"  CAP  ({reason}) {_fmt_lead(cand)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
