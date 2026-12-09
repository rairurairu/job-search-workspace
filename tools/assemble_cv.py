"""Assemble and validate a tailored LaTeX CV from a spec and candidate YAML."""
from __future__ import annotations

from pathlib import Path
import argparse
import re
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "profile"
TRACKER = ROOT / "applications" / "TRACKER.md"

# High-scrutiny stack claims that MUST be evidenced in at least one selected project variant.
EVIDENCE_REQUIRED_SKILLS: list[tuple[str, str, str]] = [
    ("React", r"\breact\b", r"\breact\b"),
    ("PostgreSQL", r"\bpostgres(?:ql)?\b", r"\bpostgres(?:ql)?\b"),
    (
        "REST APIs",
        r"\brest\s+apis?\b",
        r"\b(?:rest\s+apis?|openapi|axum\s+rest|http\s+apis?|mcp/rest|rest/mcp)\b",
    ),
]


def load_sent_folders() -> set[str]:
    """Read frozen sent/interview folder names from applications/TRACKER.md."""
    sent: set[str] = set()
    if not TRACKER.exists():
        return sent
    for line in TRACKER.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        folder_cell, status_cell = cells[3], cells[4].lower()
        m = re.search(r"applications/([^/`\s]+)/?", folder_cell)
        if m and any(k in status_cell for k in ("sent", "interview", "offer")):
            sent.add(m.group(1))
    return sent


def tex_escape(text: str) -> str:
    """Escape plain text for LaTeX while converting straight double quotes and clean punctuation."""
    s = " ".join(str(text).strip().split())
    out_chars = []
    open_q = True
    for ch in s:
        if ch == '"':
            out_chars.append("``" if open_q else "''")
            open_q = not open_q
        else:
            out_chars.append(ch)
    s = "".join(out_chars)
    replacements = [
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
        ("~", r"\textasciitilde{}"),
        ("^", r"\textasciicircum{}"),
        ("€", r"\texteuro "),
        ("–", "--"),
        ("—", "---"),
        ("×", r"$\times$"),
        ("≈", r"$\approx$"),
    ]
    replacement_map = dict(replacements)
    s = "".join(replacement_map.get(char, char) for char in s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", s)
    return s


def build_header(cand: dict, include_phone: bool, include_product: bool) -> str:
    parts = [tex_escape(cand["location"])]
    if include_phone and cand.get("phone"):
        parts.append(tex_escape(cand["phone"]))
    parts.append(rf"\href{{mailto:{cand['email']}}}{{{tex_escape(cand['email'])}}}")
    if cand.get("website"):
        parts.append(rf"\href{{{cand['website']}}}{{{tex_escape(cand.get('website_label', cand['website']))}}}")
    if cand.get("github"):
        parts.append(rf"\href{{{cand['github']}}}{{{tex_escape(cand.get('github_label', cand['github']))}}}")
    if cand.get("linkedin"):
        lbl = cand["linkedin"].replace("https://", "").replace("http://", "").rstrip("/")
        parts.append(rf"\href{{{cand['linkedin']}}}{{{tex_escape(lbl)}}}")
    if include_product and cand.get("product_url"):
        parts.append(rf"\href{{{cand['product_url']}}}{{{tex_escape(cand.get('product_label', cand['product_url']))}}}")
    contact = " \\sep ".join(parts)
    return rf"\resumeHeader{{{tex_escape(cand['name'])}}}{{{contact}}}"


def resolve_spec_with_archetype(spec: dict, comp_data: dict) -> tuple[dict, dict | None]:
    """Merge archetype defaults from profile/components.yaml with explicit overrides in cv-spec.yaml."""
    archetype_name = spec.get("archetype")
    if not archetype_name:
        return dict(spec), None
    archetypes = comp_data.get("role_archetypes", {})
    if archetype_name not in archetypes:
        raise SystemExit(
            f"Unknown archetype '{archetype_name}'. Valid: {sorted(archetypes)}"
        )
    arch = archetypes[archetype_name]
    merged = {
        "profile": arch.get("profile", "technical"),
        "summary_preset": arch.get("summary_preset"),
        "coursework_preset": arch.get("coursework_preset"),
        "skill_preset": arch.get("skill_preset"),
        "projects": list(arch.get("projects", [])),
    }
    for key, val in spec.items():
        if val is not None:
            merged[key] = val
    return merged, arch


def validate_cv_selection(
    spec: dict,
    arch: dict | None,
    project_ids: list[str],
    projects_plain_text: str,
    skill_pairs: list[tuple[str, str]],
) -> tuple[list[str], list[str]]:
    """Validate deduplication, archetype ordering, and Skills-to-Projects evidence alignment."""
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Duplicate skill tokens across rows
    seen_skills: dict[str, str] = {}
    for label, items in skill_pairs:
        for raw_tok in items.split(","):
            tok = re.sub(r"\s+", " ", raw_tok.strip()).lower()
            base = re.sub(r"\s*\([^)]*\)", "", tok).strip()
            if not base:
                continue
            if base in seen_skills and seen_skills[base] != label:
                errors.append(
                    f"Duplicate skill '{raw_tok.strip()}' appears in both '{seen_skills[base]}' and '{label}'."
                )
            else:
                seen_skills[base] = label

    # 2. Skills-to-Projects Evidence Rule
    skills_joined = " , ".join(items for _, items in skill_pairs)
    for skill_name, skill_pat, proj_pat in EVIDENCE_REQUIRED_SKILLS:
        if re.search(skill_pat, skills_joined, flags=re.IGNORECASE):
            if not re.search(proj_pat, projects_plain_text, flags=re.IGNORECASE):
                errors.append(
                    f"BANK GAP / EVIDENCE MISMATCH: Skill row highlights '{skill_name}', "
                    f"but no selected project variant explicitly demonstrates '{skill_name}'. "
                    f"Select an evidence-bearing variant, drop '{skill_name}' from this CV, "
                    f"or ask the candidate for verified project evidence."
                )

    # Archetype ordering guardrails
    if arch and arch.get("rules"):
        rules = arch["rules"]
        req_first = rules.get("required_first")
        if req_first and (not project_ids or project_ids[0] != req_first):
            errors.append(
                f"Archetype '{spec.get('archetype')}' requires '{req_first}' as Project #1 "
                f"(got '{project_ids[0] if project_ids else 'none'}')."
            )
        for req_id in rules.get("required_top2", []):
            if req_id not in project_ids[:2]:
                errors.append(
                    f"Archetype '{spec.get('archetype')}' requires '{req_id}' in Top 2 projects "
                    f"(got {project_ids[:2]})."
                )

    return errors, warnings


def render_cv(spec: dict, cand: dict, comp_data: dict) -> tuple[str, list[str], list[str]]:
    merged, arch = resolve_spec_with_archetype(spec, comp_data)
    profile = merged.get("profile", "technical")
    include_phone = merged.get("include_phone", True)
    include_product = merged.get("include_product_url", False)
    web_dates = merged.get("web_dates", False)
    show_stack = merged.get("show_stack", profile in ("technical", "research"))
    include_honors = merged.get("include_honors", True)
    include_activities = merged.get("include_activities", False)
    include_leadership = merged.get("include_leadership", False)
    include_experience = merged.get("include_experience", False)
    itemsep = merged.get("itemsep", "1.2pt")
    topsep = merged.get("topsep", "1.5pt")
    skill_itemsep = merged.get("skill_itemsep", "1.2pt")
    arch_tag = f", archetype: {merged['archetype']}" if merged.get("archetype") else ""
    comment = merged.get("comment", f"Assembled from cv-spec.yaml (profile: {profile}{arch_tag}).")

    # Summary: prefer summary_preset from profile/candidate.yaml; fall back to custom summary if provided
    if merged.get("summary_preset"):
        preset = merged["summary_preset"]
        if preset not in cand["summaries"]:
            raise SystemExit(f"Unknown summary_preset '{preset}'. Valid: {sorted(cand['summaries'])}")
        summary_text = cand["summaries"][preset]
    elif merged.get("summary"):
        summary_text = merged["summary"]
    else:
        preset = "default" if "default" in cand["summaries"] else next(iter(cand["summaries"]))
        summary_text = cand["summaries"][preset]

    # Coursework
    if "coursework" in merged and merged["coursework"]:
        courses = merged["coursework"]
    else:
        cp = merged.get("coursework_preset", "default")
        courses = cand["education"].get("coursework_sets", {}).get(cp, [])
    courses_tex = "; ".join(tex_escape(c) for c in courses)

    # Education
    edu = cand["education"]
    edu_dates = edu.get("dates_web", edu["dates"]) if web_dates else edu["dates"]
    edu_lines = [
        r"\section{Education}",
        r"\resumeSubHeadingListStart",
        r"  \resumeSubheading",
        f"    {{{tex_escape(edu['institution'])}}}{{{tex_escape(edu['location'])}}}",
        f"    {{{tex_escape(edu['degree'])}}}{{{tex_escape(edu_dates)}}}",
    ]
    if include_honors and edu.get("honors"):
        edu_lines.append(rf"  \resumeLine{{\textbf{{Honors:}} {edu['honors']['latex']}}}")
    if include_activities and edu.get("activities"):
        edu_lines.append(rf"  \resumeLine{{\textbf{{Activities:}} {edu['activities']['latex']}}}")
    if include_leadership and edu.get("leadership"):
        edu_lines.append(rf"  \resumeLine{{\textbf{{Leadership:}} {edu['leadership']['latex']}}}")
    if courses_tex:
        edu_lines.append(rf"  \resumeLine{{\textbf{{Coursework:}} {courses_tex}}}")
    edu_lines.append(r"\resumeSubHeadingListEnd")

    # Projects
    components = comp_data["components"]
    proj_entries = merged.get("projects")
    if not proj_entries:
        proj_entries = [{"id": cid, "variant": "technical" if profile != "business" else "business"}
                        for cid in comp_data["default_order"]]

    proj_lines = [r"\section{Projects}", r"\resumeSubHeadingListStart"]
    project_ids: list[str] = []
    projects_plain_chunks: list[str] = []
    for item in proj_entries:
        if isinstance(item, str):
            item = {"id": item}
        cid = item["id"]
        if cid not in components:
            raise SystemExit(f"Unknown component id '{cid}'. Valid: {sorted(components)}")
        project_ids.append(cid)
        comp = components[cid]
        variant = item.get("variant", "technical" if profile != "business" else "business")
        regulated = item.get("regulated", False)

        title = item.get("title") or (comp.get("regulated_title") if regulated and comp.get("regulated_title") else comp["title"])
        subtitles = comp.get("subtitles", {})
        subtitle = item.get("subtitle") or subtitles.get(variant) or subtitles.get("default", "")
        variant_stacks = comp.get("stacks", {})
        stack = item.get("stack") or variant_stacks.get(variant) or comp.get("stack", "")
        dates = item.get("dates", comp["dates"])

        heading_left = rf"\textbf{{{tex_escape(title)}}}"
        if subtitle:
            heading_left += rf" $|$ \emph{{{tex_escape(subtitle)}}}"
        if show_stack and stack and item.get("show_stack", True):
            heading_left += rf" $\cdot$ {tex_escape(stack)}"

        if "bullets" in item and item["bullets"]:
            bullets = list(item["bullets"])
        else:
            variants = comp["variants"]
            if variant not in variants:
                fallback = "technical" if "technical" in variants else next(iter(variants))
                bullets = list(variants[fallback])
            else:
                bullets = list(variants[variant])
        max_b = item.get("max_bullets")
        if max_b is not None:
            bullets = bullets[: int(max_b)]

        projects_plain_chunks.extend([title, subtitle, stack, *bullets])

        proj_lines.append(rf"  \resumeProjectHeading{{{heading_left}}}{{{tex_escape(dates)}}}")
        proj_lines.append(r"  \resumeItemListStart")
        for b in bullets:
            proj_lines.append(rf"    \resumeItem{{{tex_escape(b)}}}")
        proj_lines.append(r"  \resumeItemListEnd")
    proj_lines.append(r"\resumeSubHeadingListEnd")

    # Optional experience section
    exp_lines = []
    experience = comp_data.get("experience", {}) if include_experience else {}
    if experience:
        exp_lines = ["", r"\section{Experience}", r"\resumeSubHeadingListStart"]
        for exp in experience.values():
            exp_lines.extend([
                r"  \resumeSubheading",
                f"    {{{tex_escape(exp['title'])}}}{{{tex_escape(exp['dates'])}}}",
                f"    {{{tex_escape(exp['org'])}}}{{{tex_escape(exp['location'])}}}",
                r"  \resumeItemListStart",
            ])
            for bullet in exp["bullets"]:
                exp_lines.append(rf"    \resumeItem{{{tex_escape(bullet)}}}")
            exp_lines.append(r"  \resumeItemListEnd")
        exp_lines.append(r"\resumeSubHeadingListEnd")

    # Skills
    if "skills" in merged and merged["skills"]:
        raw_skills = merged["skills"]
    else:
        sp = merged.get("skill_preset", profile if profile in cand["skill_presets"] else "default")
        raw_skills = cand["skill_presets"][sp]

    skill_pairs: list[tuple[str, str]] = []
    skill_lines = [
        r"\section{Skills}",
        rf"\begin{{itemize}}[leftmargin=0.15in,label={{}},itemsep={skill_itemsep},topsep=0pt,parsep=0pt,partopsep=0pt]",
        r"  \small",
    ]
    for s in raw_skills:
        if isinstance(s, str):
            row = cand["skill_rows"][s]
            label, items = row["label"], row["items"]
        else:
            label, items = s["label"], s["items"]
        skill_pairs.append((label, items))
        skill_lines.append(rf"  \item \skillRow{{{tex_escape(label)}}}{{{tex_escape(items)}}}")
    skill_lines.append(r"\end{itemize}")

    doc = [
        f"% {comment}",
        r"\documentclass[letterpaper,11pt]{article}",
        r"\input{../../templates/resume.sty}",
        rf"\renewcommand{{\resumeItemListStart}}{{\begin{{itemize}}[leftmargin=0.2in,itemsep={itemsep},topsep={topsep},parsep=0pt,partopsep=0pt]}}",
        "",
        r"\begin{document}",
        "",
        build_header(cand, include_phone=include_phone, include_product=include_product),
        "",
    ]
    if preference := merged.get("application_preference"):
        doc.extend([
            rf"\resumeSummary{{\textbf{{{tex_escape(preference)}}}}}",
            "",
        ])
    if not merged.get("omit_summary", False):
        doc.extend([
            r"\section{Summary}",
            rf"\resumeSummary{{{tex_escape(summary_text)}}}",
            "",
        ])
    doc.extend(edu_lines)
    doc.append("")
    doc.extend(proj_lines)
    if exp_lines:
        doc.extend(exp_lines)
    doc.append("")
    doc.extend(skill_lines)
    doc.extend(["", r"\end{document}", ""])
    rendered = "\n".join(doc)

    errors, warnings = validate_cv_selection(
        merged, arch, project_ids, "\n".join(projects_plain_chunks), skill_pairs
    )
    return rendered, errors, warnings


def recommend_archetype(jd_text: str, comp_data: dict) -> list[tuple[str, int, list[str]]]:
    low = jd_text.casefold()
    scored: list[tuple[str, int, list[str]]] = []
    for name, archetype in comp_data.get("role_archetypes", {}).items():
        score = 0
        hits: list[str] = []
        for kw in archetype.get("keywords", []):
            if re.search(rf"(?<!\w){re.escape(kw.casefold())}(?!\w)", low):
                score += 1
                hits.append(kw)
        scored.append((name, score, hits))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def print_archetypes(comp_data: dict) -> None:
    for name, arch in comp_data.get("role_archetypes", {}).items():
        order = " > ".join(f"{p['id']}:{p.get('variant', 'default')}" if isinstance(p, dict) else p for p in arch.get("projects", []))
        print(f"- {name} [{arch.get('profile')}] | summary={arch.get('summary_preset')} | skills={arch.get('skill_preset')}")
        print(f"  {arch.get('description', '')}")
        print(f"  Order: {order}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble CV.tex from cv-spec.yaml + profile YAML.")
    parser.add_argument("folder", nargs="?", help="Application folder containing cv-spec.yaml")
    parser.add_argument("--spec", default="cv-spec.yaml", help="Spec filename inside folder")
    parser.add_argument("--out", default="CV.tex", help="Output TeX filename inside folder")
    parser.add_argument("--list-archetypes", action="store_true", help="List available role archetypes and project orders")
    parser.add_argument("--recommend", metavar="JD_FILE", help="Recommend a role archetype from a JD file")
    parser.add_argument("--allow-gaps", action="store_true", help="Write CV.tex even if validation flags evidence/ranking errors")
    args = parser.parse_args(argv)

    cand = yaml.safe_load((PROFILE_DIR / "candidate.yaml").read_text(encoding="utf-8"))
    comp = yaml.safe_load((PROFILE_DIR / "components.yaml").read_text(encoding="utf-8"))

    if args.list_archetypes:
        print_archetypes(comp)
        return 0

    if args.recommend:
        jd_path = Path(args.recommend).resolve()
        if not jd_path.exists():
            raise SystemExit(f"JD file not found: {jd_path}")
        ranked = recommend_archetype(jd_path.read_text(encoding="utf-8"), comp)
        if not ranked or not ranked[0][1]:
            print("No archetype keyword matched. Select projects and skill rows from your evidence.")
            return 0
        top_name, top_score, _ = ranked[0]
        print(f"Recommended archetype: {top_name} (score={top_score})")
        for name, score, hits in ranked[:4]:
            print(f"  {name:22s} score={score:2d}  hits={', '.join(hits) or '-'}")
        arch = comp["role_archetypes"][top_name]
        print("\nStarter cv-spec.yaml:")
        print(f"archetype: {top_name}")
        print(f"profile: {arch['profile']}")
        print("org: <OrgName>")
        return 0

    if not args.folder:
        parser.error("folder is required unless --list-archetypes or --recommend is set")

    folder = Path(args.folder).resolve()
    if folder.name in load_sent_folders():
        raise SystemExit(
            f"Refusing to modify sent/interview folder '{folder.name}'. Copy to a new folder for a revision."
        )
    spec_path = folder / args.spec
    if not spec_path.exists():
        raise SystemExit(f"Missing spec file: {spec_path}")

    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
    tex, errors, warnings = render_cv(spec, cand, comp)

    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    if errors and not args.allow_gaps:
        print("Aborted CV assembly due to validation error(s). Fix cv-spec.yaml/bank or pass --allow-gaps.")
        return 1

    out_path = folder / args.out
    out_path.write_text(tex, encoding="utf-8")
    print(f"Assembled {out_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
