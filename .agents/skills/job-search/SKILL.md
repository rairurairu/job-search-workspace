---
name: job-search
description: Find, verify, deduplicate, and rank open jobs for the candidate or update the public ATS watchlist.
---

Read `profile/search-profile.md` for target roles, locations, seniority, and deal-breakers. Use `python tools/check_dup.py --list` to inspect the existing queue before searching. If preferences are incomplete, use the request and available profile data and state material assumptions.

Search employer career pages and job boards with current information. Verify the posting is open at the source and record the application link, location, seniority, eligibility, deadline if listed, and a short fit rationale. Rank by role match and eligibility, putting confirmed deal-breakers aside.

If the watchlist is configured, `python tools/fetch_ats.py` scans employer boards. Check new candidates through `python tools/check_dup.py --check --file leads.csv` using CSV fields `company,role,url,source,notes`. Keep temporary lists in `opportunities/`. Use `--add` to queue verified leads when the user requests a sourcing batch. Report the best options with links and any material uncertainty.
