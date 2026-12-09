"""Build an application folder's CV and cover letter to PDF, render previews, lint, then refresh portal.

Usage:
  py tools/build.py applications/<folder> [--org OrgName] [--profile technical|business|research] [--assemble] [--no-sync]

Reads frozen sent/interview folders dynamically from applications/TRACKER.md so sent packages are
never overwritten. Automatically refreshes portal/index.html after a passing build unless --no-sync is set.
"""
from __future__ import annotations

from pathlib import Path
import argparse
import re
import shutil
import subprocess
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
TECTONIC_FALLBACK = Path.home() / "tools" / "tectonic" / "tectonic.exe"
DOCS = (("CV.tex", "CV"), ("cover-letter.tex", "Cover_Letter"))

sys.path.insert(0, str(ROOT / "tools"))
import assemble_cv  # noqa: E402
import build_portal  # noqa: E402
import check  # noqa: E402


def find_engine() -> list[str]:
    for name in ("tectonic", "pdflatex"):
        exe = shutil.which(name)
        if exe:
            return [exe]
    if TECTONIC_FALLBACK.exists():
        return [str(TECTONIC_FALLBACK)]
    raise SystemExit("No LaTeX engine found (tectonic or pdflatex).")


def org_label(folder: Path) -> str:
    name = re.sub(r"^\d{4}-\d{2}-", "", folder.name).lstrip("_")
    return "".join(part.capitalize() for part in re.split(r"[-_ ]+", name) if part)


def render_previews(pdf: Path, out: Path) -> None:
    try:
        import fitz
    except ImportError:
        print("PyMuPDF missing: skipped previews")
        return
    with fitz.open(pdf) as doc:
        for i, page in enumerate(doc, start=1):
            target = out / f"preview-{pdf.stem}-{i}.png"
            page.get_pixmap(dpi=110).save(target)
            print(f"Preview  {target.relative_to(ROOT)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile CV/cover letter PDFs, previews, and lint.")
    parser.add_argument("folder")
    parser.add_argument("--org", default=None)
    parser.add_argument("--profile", choices=("technical", "business", "research"), default=None)
    parser.add_argument("--assemble", action="store_true", help="Run assemble_cv.py first if cv-spec.yaml exists")
    parser.add_argument("--no-sync", action="store_true", help="Skip automatic portal/index.html refresh after build")
    args = parser.parse_args(argv)

    folder = Path(args.folder).resolve()
    if folder.name in assemble_cv.load_sent_folders():
        raise SystemExit(
            f"{folder.name} is marked sent/interview in TRACKER.md: never rebuild it. "
            "Copy it to a new folder for a revision."
        )

    spec_path = folder / "cv-spec.yaml"
    spec_data = {}
    if spec_path.exists():
        spec_data = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
        if args.assemble:
            rc_asm = assemble_cv.main([str(folder)])
            if rc_asm != 0:
                return rc_asm
        elif (folder / "CV.tex").exists() and spec_path.stat().st_mtime > (folder / "CV.tex").stat().st_mtime:
            print("Note: cv-spec.yaml is newer than CV.tex (pass --assemble to re-render CV.tex first).")

    org = args.org or spec_data.get("org") or org_label(folder)
    profile = args.profile or spec_data.get("profile")

    candidate = yaml.safe_load((ROOT / "profile" / "candidate.yaml").read_text(encoding="utf-8"))
    name = re.sub(r"[^\w-]+", "_", candidate["name"]).strip("_") or "Candidate"
    org = re.sub(r"[^\w-]+", "_", str(org)).strip("_") or "Employer"
    if not any((folder / filename).exists() for filename, _ in DOCS):
        parser.error("No LaTeX source found. Pass --assemble or add CV.tex or cover-letter.tex.")

    out = folder / "output"
    out.mkdir(exist_ok=True)
    engine = find_engine()
    for stale in out.glob("preview-*.png"):
        stale.unlink()

    for tex, label in DOCS:
        if not (folder / tex).exists():
            continue
        if "tectonic" in Path(engine[0]).name:
            cmd = engine + ["--outdir", str(out), tex]
        else:
            cmd = engine + ["-interaction=nonstopmode", "-halt-on-error", f"-output-directory={out}", tex]
        subprocess.run(cmd, cwd=folder, check=True)
        built = out / (Path(tex).stem + ".pdf")
        final = out / f"{name}_{label}_{org}.pdf"
        built.replace(final)
        print(f"Built    {final.relative_to(ROOT)}")
        render_previews(final, out)

    check_argv = [str(folder)]
    if profile:
        check_argv.extend(["--profile", profile])
    rc = check.main(check_argv)
    if rc == 0 and not args.no_sync:
        build_portal.main()
    return rc


if __name__ == "__main__":
    sys.exit(main())
