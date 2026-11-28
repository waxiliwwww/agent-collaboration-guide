#!/usr/bin/env python3
"""Register the lifecycle script in one Codex home, preserving other hooks."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
from codex_hooks import native

EVENTS = {'SessionStart': None, 'UserPromptSubmit': None,
          'PreToolUse': 'Bash|apply_patch|Edit|Write', 'PostToolUse': 'Bash|apply_patch|Edit|Write', 'Stop': None}


def install(codex_home, skill, policy, python, dry_run=False):
    policy = native(policy, {})
    path_policy = json.loads(policy.read_text(encoding='utf-8-sig'))
    codex_home, skill = (native(p, path_policy) for p in (codex_home, skill))
    if not policy.is_file() or not (skill / 'scripts/codex_hooks.py').is_file():
        raise ValueError('Policy and installed lifecycle script must exist first')
    command = subprocess.list2cmdline([str(python), str(skill / 'scripts/codex_hooks.py'), '--policy', str(policy)]) if sys.platform == 'win32' else __import__('shlex').join([str(python), str(skill / 'scripts/codex_hooks.py'), '--policy', str(policy)])
    target = codex_home / 'hooks.json'
    before = target.read_bytes() if target.exists() else None
    document = json.loads(before.decode('utf-8-sig')) if before else {}
    hooks = document.setdefault('hooks', {})
    # Exact command identity makes rerunning this installer idempotent without replacing another hook.
    for event, matcher in EVENTS.items():
        groups = hooks.setdefault(event, [])
        same = [handler for group in groups for handler in group.get('hooks', []) if handler.get('command') == command]
        if same:
            if event == 'Stop':
                for handler in same: handler.pop('additionalContextLimit', None)
            continue
        handler = {'type': 'command', 'command': command, 'timeout': 20}
        if event != 'Stop': handler['additionalContextLimit'] = 0
        group = {'hooks': [handler]}
        if matcher: group['matcher'] = matcher
        groups.append(group)
    if dry_run:
        return {'events': list(EVENTS), 'command': command, 'write': False, 'trust': 'Review exact discovered hashes through normal Codex hook trust'}
    codex_home.mkdir(parents=True, exist_ok=True)
    if (target.read_bytes() if target.exists() else None) != before:
        raise ValueError('hooks.json changed during preparation')
    backup = None
    if before:
        backup = skill / 'local/history' / ('hooks-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
        backup.parent.mkdir(parents=True, exist_ok=True); backup.write_bytes(before)
    temporary = target.with_suffix('.collaboration.tmp')
    if temporary.exists(): raise ValueError('Another installation is in progress')
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    __import__('os').replace(temporary, target)
    return {'events': list(EVENTS), 'command': command, 'path': str(target), 'backup': str(backup) if backup else None, 'trust': 'not changed by installer'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex-home', required=True)
    parser.add_argument('--skill', required=True)
    parser.add_argument('--policy', required=True)
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    print(json.dumps(install(args.codex_home, args.skill, args.policy, args.python, args.dry_run), ensure_ascii=True))


if __name__ == '__main__': main()
