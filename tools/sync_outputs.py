"""Rebuild web-pack/ and portal/index.html, then mirror web-pack/ to Google Drive.

Configuration (environment variables override .sync-config.yaml):
  - CV_DRIVE_SYNC_DIR      (or .sync-config.yaml -> drive_sync_dir):
      Local Google Drive folder to mirror web-pack/ into, e.g. G:\\My Drive\\cv-web-pack
  - CV_DRIVE_RCLONE_REMOTE (or .sync-config.yaml -> drive_rclone_remote):
      Optional rclone fallback remote subfolder, e.g. gdrive:cv-web-pack

Only web-pack/ is ever mirrored (never archive/ or other workspace folders).
If neither destination is configured, Drive sync is gracefully skipped with a short notice.

Usage:
  py tools/sync_outputs.py [--drive] [--portal-only] [--dry-run]
"""
from __future__ import annotations

from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys
import yaml

ROOT = Path(__file__).resolve().parent.parent
WEB_PACK_DIR = (ROOT / "web-pack").resolve()
CONFIG_FILE = ROOT / ".sync-config.yaml"

sys.path.insert(0, str(ROOT / "tools"))
import build_portal  # noqa: E402
import build_web_pack  # noqa: E402

UNSAFE_DEST_NAMES = {
    "my drive",
    "shared drives",
    "google drive",
    "desktop",
    "documents",
    "downloads",
}
IGNORED_FILES = {"desktop.ini", ".ds_store", "thumbs.db"}


def _clean_value(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    return text


def load_sync_config() -> tuple[str, str]:
    """Return (drive_sync_dir, drive_rclone_remote) with env vars taking precedence."""
    cfg: dict = {}
    if CONFIG_FILE.exists():
        loaded = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded

    sync_dir = _clean_value(
        os.environ.get("CV_DRIVE_SYNC_DIR")
        or cfg.get("drive_sync_dir")
        or cfg.get("CV_DRIVE_SYNC_DIR")
    )
    rclone_remote = _clean_value(
        os.environ.get("CV_DRIVE_RCLONE_REMOTE")
        or cfg.get("drive_rclone_remote")
        or cfg.get("CV_DRIVE_RCLONE_REMOTE")
    )
    return sync_dir, rclone_remote


def _validate_local_dest(dest: Path) -> str | None:
    """Return an error reason if dest is unsafe to mirror into, else None."""
    if dest == Path(dest.anchor):
        return f"refusing to mirror into drive root ({dest}); use a dedicated subfolder like G:\\My Drive\\cv-web-pack"
    if dest.name.lower() in UNSAFE_DEST_NAMES or dest == Path.home().resolve():
        return f"refusing to mirror directly into '{dest}'; point to a dedicated subfolder (e.g. ...\\cv-web-pack)"
    if any(part.lower() == "archive" for part in dest.parts):
        return f"refusing to mirror into an archive path ({dest})"
    if dest == ROOT or dest == WEB_PACK_DIR:
        return f"refusing to mirror into workspace/source directory ({dest})"
    try:
        ROOT.relative_to(dest)
        return f"refusing to mirror into an ancestor of the workspace ({dest})"
    except ValueError:
        pass
    try:
        dest.relative_to(WEB_PACK_DIR)
        return f"refusing to mirror inside web-pack/ itself ({dest})"
    except ValueError:
        pass
    return None


def _is_ignored(rel: Path) -> bool:
    for part in rel.parts:
        low = part.lower()
        if low == "archive" or low.startswith(".") or low in IGNORED_FILES:
            return True
    return False


def mirror_to_local_dir(dest_raw: str, dry_run: bool = False) -> bool:
    """Mirror ONLY web-pack/ to a local Google Drive folder. Returns True if mirrored."""
    if not WEB_PACK_DIR.exists():
        raise SystemExit(f"Source folder missing: {WEB_PACK_DIR}")

    dest = Path(dest_raw).expanduser().resolve()
    err = _validate_local_dest(dest)
    if err:
        raise SystemExit(f"Drive sync blocked: {err}")

    if dest.anchor and not Path(dest.anchor).exists():
        print(f"Drive sync skipped: drive '{dest.anchor}' is not mounted ({dest}).")
        return False

    src_files: dict[Path, Path] = {}
    for p in sorted(WEB_PACK_DIR.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(WEB_PACK_DIR)
        if _is_ignored(rel):
            continue
        src_files[rel] = p

    copied = 0
    unchanged = 0
    removed = 0

    if not dry_run:
        dest.mkdir(parents=True, exist_ok=True)

    for rel, src_path in src_files.items():
        dst_path = dest / rel
        needs_copy = not dst_path.exists() or src_path.read_bytes() != dst_path.read_bytes()
        if needs_copy:
            copied += 1
            if not dry_run:
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)
        else:
            unchanged += 1

    if dest.exists():
        for p in sorted(dest.rglob("*"), reverse=True):
            rel = p.relative_to(dest)
            if _is_ignored(rel):
                continue
            if p.is_file() and rel not in src_files:
                removed += 1
                if not dry_run:
                    p.unlink()
            elif p.is_dir() and not any(p.iterdir()):
                if not dry_run:
                    p.rmdir()

    tag = "[dry-run] " if dry_run else ""
    print(
        f"{tag}Synced web-pack/ -> {dest} "
        f"({copied} updated, {unchanged} unchanged, {removed} removed)"
    )
    return True


def mirror_via_rclone(remote: str, dry_run: bool = False) -> bool:
    """Mirror ONLY web-pack/ via rclone sync to a remote subfolder. Returns True if mirrored."""
    if ":" not in remote or not remote.split(":", 1)[1].strip("/\\"):
        raise SystemExit(
            f"Drive sync blocked: rclone remote '{remote}' must specify a subfolder "
            "(e.g. gdrive:cv-web-pack), never a remote root."
        )
    if "archive" in [p.lower() for p in remote.split(":", 1)[1].replace("\\", "/").split("/")]:
        raise SystemExit(f"Drive sync blocked: refusing rclone remote containing 'archive' ({remote}).")

    rclone = shutil.which("rclone")
    if not rclone:
        print(f"Drive sync skipped: rclone not found on PATH for remote '{remote}'.")
        return False

    cmd = [rclone, "sync", str(WEB_PACK_DIR), remote, "--exclude", ".*", "--exclude", "archive/**"]
    if dry_run:
        cmd.append("--dry-run")
    subprocess.run(cmd, check=True)
    tag = "[dry-run] " if dry_run else ""
    print(f"{tag}Synced web-pack/ -> {remote} (via rclone)")
    return True


def sync_web_pack_to_drive(dry_run: bool = False) -> bool:
    sync_dir, rclone_remote = load_sync_config()
    if sync_dir:
        try:
            if mirror_to_local_dir(sync_dir, dry_run=dry_run):
                return True
        except OSError as exc:
            print(f"Drive sync warning: could not write to '{sync_dir}' ({exc}).")
        if not rclone_remote:
            return False
    if rclone_remote:
        return mirror_via_rclone(rclone_remote, dry_run=dry_run)

    print(
        "Drive sync skipped: set CV_DRIVE_SYNC_DIR (or .sync-config.yaml) "
        "to mirror web-pack/ to Google Drive."
    )
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rebuild web-pack/ and portal/index.html, and mirror web-pack/ to Google Drive."
    )
    parser.add_argument("--portal-only", action="store_true", help="Only rebuild portal/index.html")
    parser.add_argument("--drive", action="store_true", help="Also mirror the generated web pack using your local Drive configuration")
    parser.add_argument("--dry-run", action="store_true", help="Preview Google Drive mirror without writing to Drive")
    args = parser.parse_args(argv)

    if args.portal_only:
        return build_portal.main()

    rc = build_web_pack.main()
    if rc != 0:
        return rc

    rc = build_portal.main()
    if rc != 0:
        return rc

    if args.drive:
        sync_web_pack_to_drive(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
