"""Create local working files from the public starter, preserving existing files."""
from pathlib import Path
import argparse
import shutil

ROOT = Path(__file__).resolve().parent.parent
STARTER = ROOT / "starter"


def copy_new(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as output, source.open("rb") as original:
            shutil.copyfileobj(original, output)
    except FileExistsError:
        print(f"Kept    {destination.relative_to(ROOT)}")
    else:
        print(f"Created {destination.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Add the fictional application and tracker row")
    args = parser.parse_args()

    for source, destination in (
        ("candidate.yaml", "profile/candidate.yaml"),
        ("components.yaml", "profile/components.yaml"),
        ("search-profile.md", "profile/search-profile.md"),
        ("ats-watchlist.yaml", "opportunities/ats-watchlist.yaml"),
        ("interview-stories.md", "evidence/interview-stories.md"),
    ):
        copy_new(STARTER / source, ROOT / destination)
    tracker = "demo/TRACKER.md" if args.demo else "TRACKER.md"
    copy_new(STARTER / tracker, ROOT / "applications" / "TRACKER.md")
    if args.demo:
        for name in ("jd.md", "cv-spec.yaml", "cover-letter.tex", "email.md"):
            copy_new(STARTER / "demo" / name, ROOT / "applications" / "example-analyst" / name)


if __name__ == "__main__":
    main()
