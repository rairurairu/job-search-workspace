"""Fetch public job-board listings from an employer watchlist."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import argparse
import csv
import json
import re
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
WATCHLIST = ROOT / "opportunities" / "ats-watchlist.yaml"
TRACKER = ROOT / "applications" / "TRACKER.md"
BACKLOG = ROOT / "opportunities" / "backlog.md"
UA = "Mozilla/5.0 (compatible; CVWorkspaceATSFetcher/1.0)"

sys.path.insert(0, str(ROOT / "tools"))
import check_dup  # noqa: E402


def http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: int = 8) -> dict | list:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_company(entry: dict) -> list[dict]:
    provider = entry["provider"].lower()
    slug = quote(entry["slug"], safe="")
    name = entry["name"]
    jobs: list[dict] = []

    if provider == "greenhouse":
        data = http_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        for j in data.get("jobs", []):
            jobs.append({
                "company": name,
                "provider": provider,
                "title": j.get("title", ""),
                "location": (j.get("location") or {}).get("name", ""),
                "url": j.get("absolute_url", ""),
                "updated": (j.get("updated_at") or "")[:10],
            })
    elif provider == "lever":
        data = http_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
        for j in data if isinstance(data, list) else []:
            cats = j.get("categories") or {}
            loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
            jobs.append({
                "company": name,
                "provider": provider,
                "title": j.get("text", ""),
                "location": loc,
                "url": j.get("hostedUrl", ""),
                "updated": "",
            })
    elif provider == "ashby":
        data = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        for j in data.get("jobs", []):
            loc = j.get("location") or ""
            if j.get("isRemote") and "remote" not in loc.lower():
                loc = f"{loc} (Remote)".strip()
            jobs.append({
                "company": name,
                "provider": provider,
                "title": j.get("title", ""),
                "location": loc,
                "url": j.get("jobUrl") or j.get("applyUrl") or "",
                "updated": (j.get("publishedAt") or "")[:10],
            })
    elif provider == "workable":
        data = http_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        for j in data.get("jobs", []):
            loc_parts = [j.get("city", ""), j.get("country", "")]
            loc = ", ".join(p for p in loc_parts if p)
            if j.get("telecommuting") and "remote" not in loc.lower():
                loc = f"{loc} (Remote)".strip(", ")
            jobs.append({
                "company": name,
                "provider": provider,
                "title": j.get("title", ""),
                "location": loc,
                "url": j.get("url") or j.get("shortlink") or "",
                "updated": (j.get("published_on") or "")[:10],
            })
    else:
        raise ValueError(f"Unsupported provider: {provider}")
    return jobs


def matches_any(text: str, terms: list[str], word_boundary: bool = False) -> bool:
    for term in terms:
        term = term.strip().casefold()
        if not term:
            continue
        if word_boundary:
            if re.search(rf"\b{re.escape(term)}\b", text):
                return True
        elif term in text:
            return True
    return False


def classify(job: dict, filters: dict) -> tuple[bool, str]:
    title_l = job["title"].casefold()
    loc_l = (job["location"] or "").casefold()

    if matches_any(title_l, filters.get("exclude_title_terms", []), word_boundary=True):
        return False, ""
    included_titles = filters.get("include_title_terms", [])
    if included_titles and not matches_any(title_l, included_titles, word_boundary=True):
        return False, ""

    primary = filters.get("primary_location_terms", [])
    secondary = filters.get("secondary_location_terms", [])
    if matches_any(loc_l, primary) or not (primary or secondary):
        return True, "Primary"
    if matches_any(loc_l, secondary):
        return True, "Secondary"
    return False, ""


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Fetch open jobs from ATS JSON boards.")
    parser.add_argument("--watchlist", default=str(WATCHLIST))
    parser.add_argument("--primary-only", action="store_true", help="Return only primary location matches")
    parser.add_argument("--to-backlog", action="store_true", help="Append unseen matches into opportunities/backlog.md (at most once per day)")
    parser.add_argument("--force", action="store_true", help="Bypass the once-per-day guard for --to-backlog")
    parser.add_argument("--dry-run", action="store_true", help="Preview --to-backlog additions without modifying backlog.md")
    parser.add_argument("--backlog", default=str(BACKLOG), help="Optional override path for backlog.md")
    parser.add_argument("--max-per-company", type=int, default=check_dup.DEFAULT_MAX_PER_COMPANY, help=f"Max active roles per canonical company across TRACKER + backlog (default: {check_dup.DEFAULT_MAX_PER_COMPANY}; 0 disables)")
    parser.add_argument("--out", default=None, help="Optional folder to write ats-results.md and ats-results.csv")
    args = parser.parse_args(argv)

    today_str = date.today().isoformat()
    backlog_path = Path(args.backlog)
    if args.to_backlog and not args.force:
        last_ats, backlog_rows = check_dup.read_backlog(backlog_path)
        if last_ats == today_str:
            print(f"ATS scan already ran today ({today_str}); skipping fetch. Backlog queued: {len(backlog_rows)} (pass --force to override).")
            return 0

    cfg = yaml.safe_load(Path(args.watchlist).read_text(encoding="utf-8")) or {}
    filters = cfg.get("filters", {})
    tracker_idx, _, _, _ = check_dup.build_index(TRACKER, backlog_path, include_backlog=False)

    results, errors = [], []
    companies = cfg.get("companies", [])

    def _fetch_one(entry: dict) -> tuple[dict, list[dict] | None, str | None]:
        try:
            return entry, fetch_company(entry), None
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            return entry, None, f"{entry['name']} ({entry['provider']}/{entry['slug']}): {exc}"

    with ThreadPoolExecutor(max_workers=min(10, max(1, len(companies)))) as pool:
        futures = [pool.submit(_fetch_one, entry) for entry in companies]
        for fut in as_completed(futures):
            _, raw, err = fut.result()
            if err:
                errors.append(err)
                continue
            for j in raw or []:
                ok, bucket = classify(j, filters)
                if not ok:
                    continue
                if args.primary_only and bucket != "Primary":
                    continue
                j["bucket"] = bucket
                match, _ = tracker_idx.find_match(company=j["company"], role=j["title"], url=j["url"])
                j["in_tracker"] = match is not None
                results.append(j)

    # Sort: Primary first, then untracked first, then company/title
    results.sort(key=lambda r: (0 if r["bucket"] == "Primary" else 1, 1 if r["in_tracker"] else 0, r["company"], r["title"]))

    primary_count = sum(1 for r in results if r["bucket"] == "Primary")
    sec_count = len(results) - primary_count
    print(f"ATS Scan ({today_str}): {primary_count} primary match(es), {sec_count} secondary match(es), {len(errors)} error(s)")

    for r in results[:30]:
        flag = " [in-tracker]" if r["in_tracker"] else ""
        print(f"  [{r['bucket']:9}] {r['company']} | {r['title']} | {r['location']}{flag}")
        if r["url"]:
            print(f"              {r['url']}")
    if len(results) > 30:
        print(f"  ... ({len(results) - 30} more; pass --out <folder> to save all)")
    if errors:
        print("Errors:")
        for e in errors:
            print(f"  WARN  {e}")

    if args.to_backlog and results:
        candidates = [
            {
                "added": today_str,
                "company": r["company"],
                "role": r["title"],
                "url": r["url"],
                "source": f"ATS ({r['provider']})",
                "notes": r["location"],
            }
            for r in results
        ]
        added, skipped, total = check_dup.add_leads(
            candidates,
            tracker_path=TRACKER,
            backlog_path=backlog_path,
            dry_run=args.dry_run,
            set_last_ats=today_str if not errors else None,
            max_per_company=args.max_per_company,
        )
        cap_skips = sum(1 for _, reason in skipped if reason.startswith("company_cap:"))
        dup_skips = len(skipped) - cap_skips
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}Backlog update: added {len(added)} unseen match(es), skipped {dup_skips} duplicate(s) and {cap_skips} over-cap. Backlog total: {total}.")

    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        csv_path = out_dir / "ats-results.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["bucket", "in_tracker", "company", "title", "location", "updated", "url", "provider"])
            writer.writeheader()
            writer.writerows(results)

        md_lines = [
            f"# ATS Watchlist Scan ({date.today().isoformat()})",
            "",
            f"- **Primary matches:** {primary_count}",
            f"- **Secondary matches:** {sec_count}",
            "",
            "| Track | Company | Role | Location | In Tracker | Link |",
            "|---|---|---|---|---|---|",
        ]
        for r in results:
            link = f"[Apply]({r['url']})" if r["url"] else ""
            md_lines.append(f"| {r['bucket']} | {r['company']} | {r['title']} | {r['location']} | {'yes' if r['in_tracker'] else 'no'} | {link} |")
        md_path = out_dir / "ats-results.md"
        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        print(f"Saved {md_path} and {csv_path}")
    return 1 if errors and len(errors) == len(companies) else 0


if __name__ == "__main__":
    sys.exit(main())
