"""Role-aware linter for application documents against AGENTS.md and WRITING_GUIDE.md.

Usage:
  py tools/check.py <application-folder> [--profile technical|business|research]
  py tools/check.py --text "some sentence to test" [--profile technical|business|research]
  py tools/check.py --site <path>

Draft and structural violations exit 1 (ERROR); tone/profile/layout hints print WARN.
"""
from __future__ import annotations

from pathlib import Path
import argparse
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
DOC_GLOBS = ("CV*.tex", "cover*.tex", "email*.md", "followup*.md", "outreach*.md")

# Unresolved drafting markers (ERROR)
FORBIDDEN = [
    (r"\[TODO", "unresolved [TODO]"),
]

CV_WEAK_SIGNALS = [
    (r"\bhis own\b", "third person in CV; use 'an original...'"),
    (r"\\resumeItem\{\s*(Built|Designed) it\b", "weak pronoun opener ('Built it'/'Designed it'); lead with concrete noun"),
]

COVER_LETTER_TRUISMS = [
    (r"\bDear Hiring Manager,", "address the exact company: 'Dear [Company] Hiring Team,'"),
    (r"\bbuilds (?:systems|products|tools|platforms) for [^.\n]{2,50},?\s+so\b", "generic opener truism: hook on a concrete problem from the JD"),
    (r"\bin today'?s (?:rapidly|fast|evolving|ai|digital)\b", "generic opener truism"),
]

CV_EVIDENCE_REQUIRED: list[tuple[str, str, str]] = [
    ("React", r"\breact\b", r"\breact\b"),
    ("PostgreSQL", r"\bpostgres(?:ql)?\b", r"\bpostgres(?:ql)?\b"),
    (
        "REST APIs",
        r"\brest\s+apis?\b",
        r"\b(?:rest\s+apis?|openapi|axum\s+rest|http\s+apis?|mcp/rest|rest/mcp)\b",
    ),
]

AI_TONE = [
    (r"\bI am writing to (express|apply|inquire)\b", "run-up opener: open on employer problem + proof"),
    (r"\b(delve|leverag(e|ing)|showcas(e|ing)|underscor(e|es|ing)|testament|pivotal|tapestry|landscape of|cutting[- ]edge|seamless(ly)?|spearhead(ed)?|foster(ing)?|game[- ]chang\w*|synerg\w*)\b", "AI buzzword"),
    (r"\bpassionate about\b|\bthrilled to\b|\bexcited to\b", "generic enthusiasm filler"),
    (r"\b(at its core|the real question is|here'?s the (thing|kicker))\b", "filler transition"),
    (r"\b(this month|this week|recently|last month)\b", "relative time goes stale; use month/year"),
    (r"\bserves as\b|\bstands as\b|\bboasts\b", "use 'is' or 'has'"),
    (r"\b\d[\d,]* (unit |automated )?(tests?|commits?|rows|lines of code|ADRs?|closed claims|golden[- ]set cases)\b", "internal effort count"),
]

CORPORATE = [
    (r"\bdynamic (team|environment|company)\b|\bfast[- ]paced environment\b", "corporate filler"),
    (r"\bvaluable asset\b|\bproven track record\b|\bresults[- ]driven\b|\bdetail[- ]oriented\b|\bteam player\b|\bhard[- ]working\b", "empty self-praise"),
    (r"\bI (believe|feel|think) (that )?I (would|will|could) (be|make) (a )?(great|good|strong|ideal|perfect) (fit|candidate|addition)\b", "deferential fit phrasing"),
    (r"\b(I would be|I'd be) (grateful|honou?red) (for|to)\b|\bthank you for (your time and )?consideration\b", "deferential close; ask directly for next step"),
    (r"\bplease do not hesitate\b|\bdon'?t hesitate to (contact|reach)\b", "corporate close"),
    (r"\bjust (checking|following) (in|up)\b|\bI understand (that )?you('re| are) (very )?busy\b", "weak follow-up filler"),
]

# Internal/noisy process jargon flagged on ALL profiles
INTERNAL_JARGON = [
    (r"\bworktrees?\b", "internal git workflow detail"),
    (r"\bpass at \d+ of \d+\b|\bno reruns\b", "protocol detail; state result instead"),
]

# Engineering terms flagged ONLY on `business` profile (kept freely on `technical` & `research`!)
BUSINESS_ONLY_JARGON = [
    (r"\bdeterministic\b", "fixed rules (business profile)"),
    (r"\bidempoten(t|cy)\b", "every payment recorded once (business profile)"),
    (r"\bcontract[- ](first|generated)\b|\bgenerated client\b", "shared contract (business profile)"),
    (r"\bSSE\b|\bturn ownership\b", "disconnect-safe task continuity (business profile)"),
    (r"\bmany-to-many\b|\bstable IDs\b", "reusable taxonomy (business profile)"),
    (r"\bpoint-in-time\b|\bseason-forward\b", "out-of-sample validation (business profile)"),
    (r"\bfan-out\b|µs\b", "plain scale/speed against target (business profile)"),
]

NUMBER = re.compile(r"(?<![A-Za-z])\d[\d,.]*")
YEAR = re.compile(r"^(19|20)\d\d$")


def detect_profile(folder: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    spec = folder / "cv-spec.yaml"
    if spec.exists():
        m = re.search(r"^\s*profile:\s*(technical|business|research)\b", spec.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "technical"


def strip_tex(text: str) -> str:
    text = re.sub(r"(?<!\\)%.*", "", text)
    text = re.sub(r"\\(textbf|emph|textit|small|href\{[^}]*\})", " ", text)
    return text.replace("\\%", "%").replace("\\&", "&").replace("~", " ")


def jargon_warnings(name: str, text: str, is_cv: bool, profile: str) -> list[str]:
    if is_cv:
        text = re.split(r"\\section\{Skills\}|^Skills$", text, maxsplit=1, flags=re.MULTILINE)[0]
    patterns = list(INTERNAL_JARGON)
    if profile == "business":
        patterns += BUSINESS_ONLY_JARGON
    out = []
    for pattern, plain in patterns:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m:
            out.append(f"{name}: jargon '{m.group(0)}' ({plain})")
    return out


def lint_text(name: str, text: str, is_cv: bool, profile: str = "technical",
              site: bool = False) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    for pattern, message in FORBIDDEN + (CV_WEAK_SIGNALS if is_cv else []):
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            errors.append(f"{name}: {message}: '{match.group(0)}'")
    for pattern, message in AI_TONE:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            warnings.append(f"{name}: AI tone ({message}): '{match.group(0)}'")
    for pattern, message in CORPORATE:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            warnings.append(f"{name}: corporate tone ({message}): '{match.group(0)}'")
    prose = "\n".join(l for l in text.splitlines() if not l.lstrip("> ").startswith("Subject:"))
    if not is_cv and re.search(r"\w\s?—\s?\w", prose):
        warnings.append(f"{name}: em dash in prose - prefer full stop, comma, or colon")
    if is_cv:
        for bullet in re.findall(r"\\resumeItem\{(.*)\}", text):
            nums = [n for n in NUMBER.findall(bullet) if not YEAR.match(n.rstrip(".,"))]
            if len(nums) > 4:
                warnings.append(f"{name}: {len(nums)} numbers in one bullet ('{bullet[:45]}...')")
    return errors, warnings


def check_letter_rhythm(name: str, body: str) -> list[str]:
    warnings = []
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
    run = 0
    for s in sentences:
        if re.match(r"^I(\s|'d|'m|'ve)\b", s):
            run += 1
            if run == 3:
                warnings.append(f"{name}: 3+ consecutive sentences start with 'I' - vary rhythm")
        else:
            run = 0
    return warnings


def check_cv_structure(name: str, raw_tex: str) -> tuple[list[str], list[str]]:
    """Enforce CV deduplication, no Activities filler, and Skills-to-Projects evidence alignment."""
    errors, warnings = [], []
    # Generic Activities filler line
    if re.search(r"\\textbf\{Activities:\}", raw_tex):
        warnings.append(f"{name}: remove generic Activities filler line")

    # Duplicate skills across \skillRow entries + Skills-to-Projects evidence alignment
    skill_rows = re.findall(r"\\skillRow\{([^}]*)\}\{([^}]*)\}", raw_tex)
    seen_skills: dict[str, str] = {}
    all_skills_text = []
    for label, items in skill_rows:
        items_clean = strip_tex(items)
        all_skills_text.append(items_clean)
        for raw_tok in items_clean.split(","):
            tok = re.sub(r"\s+", " ", raw_tok.strip()).lower()
            base = re.sub(r"\s*\([^)]*\)", "", tok).strip()
            if not base:
                continue
            if base in seen_skills and seen_skills[base] != label:
                errors.append(
                    f"{name}: duplicate skill '{raw_tok.strip()}' in '{seen_skills[base]}' and '{label}'"
                )
            else:
                seen_skills[base] = label

    proj_match = re.search(
        r"\\section\{Projects\}(.*?)(?=\\section\{|\\end\{document\})",
        raw_tex,
        flags=re.DOTALL,
    )
    if proj_match and all_skills_text:
        proj_plain = strip_tex(proj_match.group(1))
        skills_joined = " , ".join(all_skills_text)
        for skill_name, skill_pat, proj_pat in CV_EVIDENCE_REQUIRED:
            if re.search(skill_pat, skills_joined, flags=re.IGNORECASE):
                if not re.search(proj_pat, proj_plain, flags=re.IGNORECASE):
                    errors.append(
                        f"{name}: BANK GAP — Skills highlights '{skill_name}' without explicit evidence in any selected project variant"
                    )
    return errors, warnings


def check_cover_letter_rules(name: str, letter_part: str) -> tuple[list[str], list[str]]:
    """Enforce Employer-First anti-boilerplate guardrails on cover letters."""
    errors, warnings = [], []
    for pattern, message in COVER_LETTER_TRUISMS:
        for match in re.finditer(pattern, letter_part, flags=re.IGNORECASE):
            warnings.append(f"{name}: {message}: '{match.group(0)}'")
    return errors, warnings


def find_orphans(page) -> list[str]:
    orphans = []
    for block in page.get_text("dict")["blocks"]:
        lines = [
            (" ".join(span["text"] for span in line["spans"]).strip(),
             round(max((span["size"] for span in line["spans"]), default=0), 1))
            for line in block.get("lines", [])
        ]
        for (prev, prev_size), (line, size) in zip(lines, lines[1:]):
            words = line.split()
            if (len(words) == 1 and len(prev.split()) > 4 and size == prev_size
                    and re.search(r"[A-Za-z]{2,}[.)]?$", words[0])):
                orphans.append(words[0])
    return orphans


def check_pdfs(folder: Path, profile: str) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    out = folder / "output"
    pdfs = sorted(out.rglob("*.pdf")) if out.exists() else []
    if not pdfs:
        return errors, warnings
    try:
        import fitz
    except ImportError:
        warnings.append("PyMuPDF missing: skipped PDF checks")
        fitz = None
    newest_source = max((p.stat().st_mtime for p in folder.glob("*.tex")), default=0)
    uses_shared = any("templates/resume.sty" in p.read_text(encoding="utf-8") for p in folder.glob("*.tex"))
    newest_style = (ROOT / "templates" / "resume.sty").stat().st_mtime if uses_shared else 0
    for pdf in pdfs:
        if pdf.stat().st_mtime < max(newest_source, newest_style):
            errors.append(f"{pdf.name}: older than .tex/template - rebuild")
        if pdf.name.endswith("_Application.pdf"):
            continue
        if fitz:
            with fitz.open(pdf) as doc:
                if doc.page_count != 1:
                    errors.append(f"{pdf.name}: {doc.page_count} pages (must be 1)")
                text = "\n".join(page.get_text() for page in doc)
                page = doc[0]
                blocks = [b for b in page.get_text("blocks") if b[4].strip()]
                if blocks:
                    fill = max(b[3] for b in blocks) / page.rect.height
                    if "CV" in pdf.name and fill < 0.85:
                        warnings.append(f"{pdf.name}: page only {fill:.0%} filled (target 88-97%)")
                for orphan in find_orphans(page):
                    warnings.append(f"{pdf.name}: orphaned word '{orphan}' ends a line")
            e, w = lint_text(pdf.name, text, is_cv="CV" in pdf.name, profile=profile)
            errors += e
            warnings += w
    return errors, warnings


def flat(text: str) -> str:
    text = strip_tex(text).replace("\\&", "&").replace("--", "-")
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)
    text = re.sub(r"[{}$|]", " ", text)
    return re.sub(r"\s+", " ", text).lower()


def check_coverage(folder: Path) -> tuple[list[str], list[str]]:
    fit = folder / "fit.md"
    if not fit.exists():
        return [], []
    section = re.search(r"^## Requirement coverage\s*$(.*?)(?=^## |\Z)", fit.read_text(encoding="utf-8"),
                        flags=re.MULTILINE | re.DOTALL)
    if not section:
        return [], ["fit.md: missing '## Requirement coverage' table"]
    docs = {p.name: flat(p.read_text(encoding="utf-8")) for pat in ("CV*.tex", "cover*.tex") for p in folder.glob(pat)}
    warnings, answered, no_room, gaps, rows = [], 0, [], [], 0
    for line in section.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or set(cells[0]) <= set("-: ") or cells[0].lower().startswith("requirement"):
            continue
        rows += 1
        req, shown = cells[0].strip('"'), cells[-1]
        phrases = re.findall(r"`([^`]+)`", shown)
        if not phrases:
            if "no room" in shown.lower():
                no_room.append(req)
            elif "gap" in shown.lower():
                gaps.append(req)
            else:
                warnings.append(f"fit.md: '{req[:50]}' missing `phrase`, 'no room', or 'gap'")
            continue
        missing = [ph for ph in phrases if not any(flat(ph) in text for text in docs.values())]
        if missing:
            warnings.append(f"coverage: '{req[:55]}' missing {', '.join(repr(m) for m in missing)}")
        else:
            answered += 1
    summary = f"coverage: {answered}/{rows} requirements answered"
    if no_room:
        summary += f"; no room: {len(no_room)}"
    if gaps:
        summary += f"; gaps: {len(gaps)}"
    return [], warnings + [summary]


def check_folder(folder: Path, explicit_profile: str | None = None) -> tuple[list[str], list[str]]:
    profile = detect_profile(folder, explicit_profile)
    errors, warnings = check_coverage(folder)
    paths = sorted({p for pattern in DOC_GLOBS for p in folder.glob(pattern)})
    for path in paths:
        raw = path.read_text(encoding="utf-8")
        text = strip_tex(raw) if path.suffix == ".tex" else raw
        is_cv = path.stem.lower().startswith("cv")
        e, w = lint_text(path.name, text, is_cv, profile=profile)
        errors += e
        warnings += w
        warnings += jargon_warnings(path.name, raw if is_cv else text, is_cv, profile)
        if path.suffix == ".tex" and is_cv:
            ce, cw = check_cv_structure(path.name, raw)
            errors += ce
            warnings += cw
        if path.suffix == ".tex" and "cover" in path.stem.lower():
            body = re.sub(r"\\[a-zA-Z]+(\[[^\]]*\])?(\{[^}]*\})?", " ", text)
            letter_part = body.split("Dear", 1)[-1]
            if "Dear" in body:
                letter_part = "Dear" + letter_part
            words = len(re.findall(r"[A-Za-z0-9][\w'’\-.,%$]*", letter_part))
            if words > 290 or words < 210:
                warnings.append(f"{path.name}: ~{words} words (target 220-280)")
            if "[" in body and re.search(r"\[[A-Z][A-Z /0-9.-]{2,}\]", body):
                warnings.append(f"{path.name}: unfilled [SLOT] placeholders remain")
            warnings += check_letter_rhythm(path.name, letter_part)
            cle, clw = check_cover_letter_rules(path.name, letter_part)
            errors += cle
            warnings += clw
    e, w = check_pdfs(folder, profile)
    return errors + e, warnings + w


def html_text(raw: str) -> str:
    raw = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S)
    raw = re.sub(r"<(?!a )[^>]+>", " ", raw)
    import html
    return html.unescape(raw)


def collect_texts(items: list[str]) -> list[tuple[str, str]]:
    out = []
    for a in items:
        p = Path(a)
        if p.is_dir():
            files = [f for ext in ("*.html", "*.md", "*.txt") for f in p.rglob(ext) if "node_modules" not in f.parts]
        elif p.is_file():
            files = [p]
        else:
            continue
        for f in sorted(files):
            raw = f.read_text(encoding="utf-8", errors="ignore")
            out.append((str(f.relative_to(p) if p.is_dir() else f.name), html_text(raw) if f.suffix == ".html" else raw))
    return out or [("text", " ".join(items))]


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Role-aware application document linter.")
    parser.add_argument("targets", nargs="*", help="Folders, files, or literal text")
    parser.add_argument("--profile", choices=("technical", "business", "research"), default=None)
    parser.add_argument("--text", action="store_true", help="Lint files or literal strings directly")
    parser.add_argument("--site", action="store_true", help="Lint personal site HTML/text")
    args = parser.parse_args(argv)

    errors, warnings = [], []
    if args.text or args.site:
        prof = args.profile or "technical"
        for name, text in collect_texts(args.targets):
            e, w = lint_text(name, text, is_cv=False, profile=prof, site=args.site)
            errors += e
            warnings += w
            warnings += jargon_warnings(name, text, False, prof)
    else:
        folders = [Path(a).resolve() for a in args.targets] or [Path.cwd()]
        for folder in folders:
            e, w = check_folder(folder, explicit_profile=args.profile)
            errors += e
            warnings += w

    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    print(f"check: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
