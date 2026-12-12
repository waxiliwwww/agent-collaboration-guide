#!/usr/bin/env python3
"""Copy public skill files without reading, exporting, or replacing local/ data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

EXCLUDED = {"local", ".git", "__pycache__", ".installation.json"}


def public_files(source):
    source = Path(source).absolute()
    for component in [source, *source.parents]:
        if component.is_symlink():
            raise ValueError(f"source path must not contain a symlink: {component}")
    source = source.resolve()
    if not (source / "SKILL.md").is_file():
        raise ValueError("source must contain SKILL.md")
    files = []
    def scan_failed(error):
        raise error

    for directory, dirs, names in os.walk(source, followlinks=False, onerror=scan_failed):
        # Prune local/ before reading its contents, including a linked private root.
        dirs[:] = [d for d in dirs if d not in EXCLUDED]
        for name in dirs + names:
            path = Path(directory) / name
            if name in EXCLUDED or name.endswith(".pyc"):
                continue
            if path.is_symlink():
                raise ValueError(f"public symlink unsupported: {path.relative_to(source)}")
        for name in names:
            if name in EXCLUDED or name.endswith(".pyc"):
                continue
            path = Path(directory) / name
            files.append(path.relative_to(source))
    return source, sorted(files)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _update(source, target, init_local=False, dry_run=False, previous_source=None):
    source, files = public_files(source)
    raw_target = Path(target).absolute()
    for component in [raw_target, *raw_target.parents]:
        if component.is_symlink():
            raise ValueError(f"target path must not contain a symlink: {component}")
    target = raw_target.resolve()
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("source and target must be separate directories")
    retired = []
    if previous_source is not None:
        previous_source, previous_files = public_files(previous_source)
        if previous_source == target or target in previous_source.parents or previous_source in target.parents:
            raise ValueError("previous source must be a separate public release")
        retired = sorted(set(previous_files) - set(files))
    # Validate all destinations before changing any public file.
    for relative in files + retired:
        for component in [target / relative, *(target / relative).parents]:
            if component.is_symlink():
                raise ValueError(f"destination symlink unsupported: {component}")
            if component != target / relative and component.exists() and not component.is_dir():
                raise ValueError(f"destination parent is not a directory: {component}")
            if component == target:
                break
        destination = target / relative
        if destination.exists() and not destination.is_file():
            raise ValueError(f"public file destination is not a file: {relative}")
    for relative in retired:
        destination = target / relative
        if destination.exists() and digest(destination) != digest(previous_source / relative):
            raise ValueError(f"retired file has local changes; review before updating: {relative}")
    preference = target / "local" / "preferences.md"
    if init_local and not preference.exists():
        private = target / "local"
        if private.is_symlink() or preference.is_symlink():
            raise ValueError("refusing to initialize through a private symlink")
        if private.exists() and not private.is_dir():
            raise ValueError("local must be a directory")
    if dry_run:
        return {"public_files": len(files), "retired": [p.as_posix() for p in retired],
                "local": "untouched", "dry_run": True}
    expected = {relative: digest(source / relative) for relative in files}
    # Stage the complete input before replacing files. Never delete the target tree.
    with tempfile.TemporaryDirectory(prefix="skill-public-") as staging:
        staging = Path(staging)
        for relative in files:
            staged = staging / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, staged)
        # Compare both the staged bytes and the current source before any replacement.
        # A changed input must not silently produce a release assembled from two versions.
        _, current_files = public_files(source)
        if current_files != files or any(
            digest(staging / relative) != expected[relative]
            or digest(source / relative) != expected[relative] for relative in files
        ):
            raise ValueError("public source changed during staging; retry from a stable release")
        target.mkdir(parents=True, exist_ok=True)
        for relative in files:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                shutil.copy2(staging / relative, temporary)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
    # Optional first-use creation; existing preferences, including linked roots, stay intact.
    if init_local and not (target / "local" / "preferences.md").exists():
        private = target / "local"
        private.mkdir(exist_ok=True)
        (private / "preferences.md").write_text(
            "# 本地用户偏好\n\n仅记录用户已确认的选择、范围和来源；"
            "本次任务细节留任务记录。暂无已记录的长期偏好。\n", encoding="utf-8"
        )
    hashes = {}
    for relative in files:
        actual = digest(target / relative)
        if actual != expected[relative]:
            raise ValueError(f"installed file differs from staged release: {relative}")
        hashes[relative.as_posix()] = actual
    for relative in retired:
        destination = target / relative
        if destination.exists():
            if digest(destination) != digest(previous_source / relative):
                raise ValueError(f"retired file changed during update: {relative}")
            destination.unlink()
    return {"public_files": len(files), "sha256": hashes, "local": "preserved"}


def update(source, target, init_local=False, dry_run=False, previous_source=None):
    # Preview catches invalid inputs without creating a target or lock directory.
    preview = _update(source, target, init_local, True, previous_source)
    if dry_run:
        return preview
    target = Path(target).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_name("." + target.name + ".updating")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError(
            f"another update may be active: {lock}; retry after it finishes; "
            "remove a stale lock only after verifying no updater is running"
        ) from None
    try:
        # Recheck inside the lock: the previous writer may have changed the target.
        return _update(source, target, init_local, False, previous_source)
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="public source skill folder")
    parser.add_argument("target", type=Path, help="installation or export folder")
    parser.add_argument("--init-local", action="store_true", help="create missing private preference entry")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--previous-source", type=Path,
                        help="verified prior public release, for retiring its unchanged obsolete files")
    args = parser.parse_args()
    try:
        print(json.dumps(update(args.source, args.target, args.init_local, args.dry_run, args.previous_source),
                         ensure_ascii=False))
    except (OSError, ValueError) as error:
        parser.exit(1, f"skill update failed: {error}\n")


if __name__ == "__main__":
    main()
