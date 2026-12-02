#!/usr/bin/env python3
"""Save an Agent-prepared preference draft without overwriting concurrent edits."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from codex_hooks import native, within


@contextmanager
def saving(lock):
    # Atomic directory creation also coordinates Windows and WSL writers.
    deadline = time.monotonic() + 5
    while True:
        try:
            lock.mkdir()
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise TimeoutError('偏好保存仍被占用；若上次保存中断，核实没有写入进程后移除锁目录：' + str(lock))
            time.sleep(.05)
    try:
        yield
    finally:
        lock.rmdir()


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'missing'


def resolve_target(target, root):
    target = native(target, {})
    root = native(root, {}) if root is not None else Path(__file__).resolve().parent.parent / 'local'
    if target == root or not within(target, root):
        raise ValueError('目标不在已指定的私有目录内；核对实际位置后用 --root 指定已授权目录。')
    return target


def read(target, root=None):
    target = resolve_target(target, root)
    if not target.exists():
        return {'path': str(target), 'sha256': 'missing', 'content': ''}
    content = target.read_bytes()
    return {'path': str(target), 'sha256': hashlib.sha256(content).hexdigest(),
            'content': content.decode('utf-8-sig')}


def update(target, draft, expected, root=None):
    target = resolve_target(target, root)
    content = native(draft, {}).read_bytes()
    if not content.decode('utf-8-sig').strip():
        raise ValueError('偏好草稿为空，未写入。')
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_name('.' + target.name + '.saving')
    with saving(lock):
        if fingerprint(target) != expected.lower():
            raise ValueError('偏好文件已有新修改；先重读并合并，再使用新指纹保存。')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        actual = fingerprint(target)
        if actual != hashlib.sha256(content).hexdigest():
            raise RuntimeError('写入后的偏好与草稿不一致，请重读核对。')
        return {'path': str(target), 'sha256': actual, 'readback': 'matched'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--read', action='store_true', help='Read content and SHA256 from one snapshot')
    parser.add_argument('--expected-sha256',
                        help='SHA256 of the file used to prepare the draft, or missing')
    parser.add_argument('--draft', type=Path,
                        help='UTF-8 draft containing all current effective preferences')
    parser.add_argument('--root', type=Path,
                        help='Explicitly authorized private directory, defaults to installed local/')
    args = parser.parse_args()
    if args.read and (args.draft or args.expected_sha256):
        parser.error('--read cannot be combined with save arguments')
    if not args.read and (args.draft is None or args.expected_sha256 is None):
        parser.error('saving requires --draft and --expected-sha256')
    try:
        receipt = read(args.target, args.root) if args.read else update(
            args.target, args.draft, args.expected_sha256, args.root)
        print(json.dumps(receipt))
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
