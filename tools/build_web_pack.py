"""Generate clean, LaTeX-free Markdown files in web-pack/ for Google Drive -> ChatGPT/Gemini/AI Studio.

Usage:
  py tools/build_web_pack.py
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
import re
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "profile"
OUT_DIR = ROOT / "web-pack"


def strip_latex(text: str) -> str:
    """Ensure zero LaTeX commands or escape sequences leak into web-pack Markdown."""
    s = str(text)
    s = re.sub(r"\\href\{([^}]*)\}\{([^}]*)\}", r"\2 (\1)", s)
    s = re.sub(r"\\(?:textbf|emph|textit|small)\{([^}]*)\}", r"\1", s)
    s = s.replace("``", '"').replace("''", '"')
    s = s.replace(r"\&", "&").replace(r"\%", "%").replace(r"\$", "$").replace(r"\_", "_").replace(r"\#", "#")
    s = s.replace(r"\texteuro ", "EUR ").replace(r"\texteuro", "EUR ")
    s = s.replace(r"$\times$", "x").replace(r"$\approx$", "~").replace(r"$\cdot$", "|")
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", s)
    s = s.replace("--", "–")
    return re.sub(r"[ \t]+", " ", s).strip()


def build_candidate_profile(cand: dict, comp_data: dict) -> str:
    edu = cand["education"]
    lines = [
        f"# Candidate Profile — {cand['name']}",
        "",
        f"> Auto-generated on {date.today().isoformat()} from `profile/candidate.yaml` & `profile/components.yaml`. Plain Markdown (zero LaTeX) for ChatGPT Web, Gemini Web, and Google AI Studio.",
        "",
        "## Contact & Core Facts",
        f"- **Name:** {cand['name']}",
        f"- **Location:** {cand['location']}",
        f"- **Email:** {cand['email']}",
    ]
    for label, value in (
        ("Work authorization", cand.get("right_of_abode")),
        ("Phone", cand.get("phone")),
        ("Website", cand.get("website")),
        ("GitHub", cand.get("github")),
        ("LinkedIn", cand.get("linkedin")),
        ("Languages", cand.get("languages", {}).get("default")),
        ("Availability", cand.get("availability", {}).get("form_notice")),
    ):
        if value:
            lines.append(f"- **{label}:** {value}")
    lines.extend([
        "",
        "## Education",
        f"- **Institution:** {edu['institution']} ({edu['location']})",
        f"- **Degree:** {edu.get('degree_full', edu['degree'])} ({strip_latex(edu['dates'])})",
    ])
    for key in ("honors", "leadership"):
        if value := edu.get(key, {}).get("plain"):
            lines.append(f"- **{key.title()}:** {strip_latex(value)}")
    lines.extend(["", "## Positioning Summaries"])
    for key, text in cand["summaries"].items():
        lines.append(f"- **{key}:** {strip_latex(text)}")

    lines.extend(["", "## Skills Matrix"])
    for row in cand["skill_rows"].values():
        lines.append(f"- **{row['label']}:** {strip_latex(row['items'])}")

    lines.extend(["", "## Role Archetypes (Relevance-First Project Selection)"])
    for aname, arch in comp_data.get("role_archetypes", {}).items():
        order = " > ".join(f"{p['id']} ({p.get('variant', 'default')})" if isinstance(p, dict) else p for p in arch.get("projects", []))
        lines.append(f"- **{aname}** (`{arch.get('profile')}`): {arch.get('description', '')} — Order: {order}")

    lines.extend(["", "## Projects & Proof Bank"])
    for cid, comp in comp_data["components"].items():
        title = strip_latex(comp["title"])
        dates = strip_latex(comp["dates"])
        stack = strip_latex(comp.get("stack", ""))
        privacy = " **(PRIVATE REPO: describe only, NEVER link)**" if comp.get("private") else ""
        lines.append(f"### {title} ({dates}) | Stack: {stack}{privacy}")
        if comp.get("links") and not comp.get("private"):
            links_str = " | ".join(f"{k}: {v}" for k, v in comp["links"].items())
            lines.append(f"- **Public Links:** {links_str}")
        for vname, bullets in comp["variants"].items():
            if vname == "short":
                continue
            lines.append(f"- **{vname}:**")
            for b in bullets:
                lines.append(f"  - {strip_latex(b)}")
        lines.append("")

    experience = comp_data.get("experience", {})
    if experience:
        lines.append("## Experience")
        for exp in experience.values():
            lines.append(f"- **{exp['title']}**, {exp['org']} ({exp['dates']})")
            lines.extend(f"  - {strip_latex(bullet)}" for bullet in exp["bullets"])

    return "\n".join(lines).strip() + "\n"


def build_tailoring_prompt() -> str:
    # Preserve Markdown headings/bullets properly: read raw and just ensure no TeX macros
    raw_guide = (ROOT / "WRITING_GUIDE.md").read_text(encoding="utf-8").strip()
    lines = [
        "# Tailoring Prompt for Web LLMs (ChatGPT Web / Gemini Web / Google AI Studio)",
        "",
        "Attach this file together with `CANDIDATE_PROFILE.md`, then paste the Job Description and ask for a tailored CV bullet set, cover letter, or application form answers.",
        "",
        "## Hard Facts & Attribution Guardrails",
        "- Never invent or inflate checkable facts (dates, titles, awards, organizations, real numbers, tools actually used).",
        "- Everything outside checkable facts uses a sharp **marketing mindset**: write concisely and confidently for a hiring manager, with zero defensive caveats or literal audit qualifiers.",
        "",
        "---",
        "",
        raw_guide,
        "",
        "---",
        "",
        "## Requested Output Format",
        "1. **JD-Fit Brief (Internal Pre-Step):** (a) Top 2–3 JD deliverables/pain points, (b) matching role archetype & 2 strongest matching projects, (c) one relevant non-technical edge, and (d) any bank gaps (never ship unsupported React/PostgreSQL/REST APIs in Skills).",
        "2. **Modular CV Selection (`cv-spec.yaml`):** Chosen `archetype`, selected/reordered pre-verified project variants (Project #1 matches employer domain), and deduplicated skill rows.",
        "3. **Cover letter:** Connect the employer’s needs to one or two verified examples.",
        "4. **Short Email / Form Pitch (60–110 words):** Ready to paste.",
    ]
    return "\n".join(lines).strip() + "\n"


def build_readme() -> str:
    return (
        "# Google Drive Web-LLM Pack\n\n"
        "Sync **only this `web-pack/` folder** to Google Drive to use with ChatGPT Web, Gemini Web, or Google AI Studio.\n\n"
        "- `CANDIDATE_PROFILE.md` — Complete structured facts, skills, and project proof variants (~2.5k tokens, zero LaTeX).\n"
        "- `TAILORING_PROMPT.md` — Writing & positioning guide + output template (~1k tokens).\n\n"
        "Regenerate and sync anytime facts change:\n"
        "```powershell\n"
        "py tools/sync_outputs.py\n"
        "```\n"
    )


def main() -> int:
    OUT_DIR.mkdir(exist_ok=True)
    cand = yaml.safe_load((PROFILE_DIR / "candidate.yaml").read_text(encoding="utf-8"))
    comp = yaml.safe_load((PROFILE_DIR / "components.yaml").read_text(encoding="utf-8"))

    profile_md = build_candidate_profile(cand, comp)
    prompt_md = build_tailoring_prompt()
    readme_md = build_readme()

    # Sanity check: ensure no raw LaTeX macros leaked
    for name, content in (("CANDIDATE_PROFILE.md", profile_md), ("TAILORING_PROMPT.md", prompt_md)):
        bad = re.findall(r"\\(?:textbf|emph|resumeItem|resumeLine|section|href|skillRow)\b", content)
        if bad:
            raise SystemExit(f"LaTeX macro leaked into {name}: {bad}")
        (OUT_DIR / name).write_text(content, encoding="utf-8")
        est_tokens = round(len(content) / 4)
        print(f"Wrote web-pack/{name} ({len(content):,} bytes, ~{est_tokens:,} tokens)")

    (OUT_DIR / "README.md").write_text(readme_md, encoding="utf-8")
    print("Wrote web-pack/README.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
