#!/usr/bin/env python3
"""Local Codex lifecycle checks. No network, model calls, deletion, or Git writes."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import unquote, urlparse


def native(value, policy):
    """Resolve host/WSL paths before any read, lock or directory creation."""
    value = unquote(str(value)).replace('\\', '/')
    if value.startswith('file:'):
        parsed = urlparse(value)
        value = ('//' + parsed.netloc if parsed.netloc else '') + parsed.path
        # file:/// plus an UNC spelling can leave redundant leading slashes.
        value = re.sub(r'^/{3,}(wsl(?:\.localhost|\$)/)', r'//\1', value, flags=re.I)
    if re.match(r'^/[A-Za-z]:/', value):
        value = value[1:]
    if re.match(r'^[A-Za-z]:', value) and not re.match(r'^[A-Za-z]:/', value):
        raise ValueError('盘符路径必须为绝对路径，不能使用盘符相对路径：' + value)
    if os.name == 'nt':
        if value.startswith('/') and not value.startswith('//'):
            drive = re.match(r'^/mnt/([a-z])(?:/(.*))?$', value, re.I)
            if drive:
                value = drive[1] + ':/' + (drive[2] or '')
            else:
                distro = policy.get('wslDistribution')
                if not distro:
                    raise ValueError('转换 Linux 路径需要指定 wslDistribution：' + value)
                value = '//wsl.localhost/' + distro + value
    elif re.match(r'^[A-Za-z]:/', value):
        try:
            result = subprocess.run(['wslpath', '-u', value], capture_output=True,
                                    text=True, check=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError('当前环境无法转换 Windows 路径；未创建目录：' + value) from error
        converted = result.stdout.strip()
        if not converted.startswith('/') or converted.startswith('//'):
            raise ValueError('Windows 路径未转换为本机绝对路径：' + value)
        value = converted
    elif value.startswith('//'):
        match = re.match(r'^//wsl(?:\.localhost|\$)/([^/]+)(/.*)?$', value, re.I)
        distro = os.environ.get('WSL_DISTRO_NAME')
        if not match or not distro or match[1].casefold() != distro.casefold():
            raise ValueError('当前环境无法映射此 UNC 路径；未创建目录：' + value)
        value = match[2] or '/'
    return Path(value).resolve()


def normalize_state_paths(state, policy):
    # Bind already resolved these paths. Do not probe saved shares or follow
    # a replacement symlink into a different directory on every event.
    def saved(value):
        if Path(value).is_absolute() and not (os.name != 'nt' and value.startswith('//')):
            return value
        return str(native(value, policy))

    active, deferred = [], []
    for binding in state.get('bindings', []):
        try:
            item = dict(binding, path=saved(binding['path']))
            if binding.get('taskRecord'):
                item['taskRecord'] = saved(binding['taskRecord'])
            if binding.get('identity'):
                identity = binding['identity']
                item['identity'] = dict(identity, root=saved(identity['root']),
                                        common=saved(identity['common']))
        except (OSError, ValueError, RuntimeError):
            # Foreign paths may not map on this host. Never use a partial
            # conversion for permission checks or discard the original.
            deferred.append(binding)
        else:
            active.append(item)
    if 'bindings' in state:
        state['bindings'] = active
    return deferred


def within(path, root):
    return path == root or root in path.parents


def run_git(path, *args, missing_ref_ok=False):
    value = str(path).replace('\\', '/')
    match = re.match(r'^//wsl(?:\.localhost|\$)/([^/]+)(/.*)$', value, re.I)
    command = ['wsl.exe', '-d', match[1], '--cd', match[2], '--', 'git', *args] if os.name == 'nt' and match else ['git', '-C', str(path), *args]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=5, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    if missing_ref_ok and result.returncode == 1:
        return None
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf8', errors='replace').strip())
    return result.stdout.decode('utf8').strip()


def identity(path, policy):
    try:
        parts = run_git(path, 'rev-parse', '--show-toplevel', '--path-format=absolute', '--git-common-dir', '--abbrev-ref', 'HEAD').splitlines()
        if len(parts) != 3: raise RuntimeError('Cannot determine repository identity')
        root = native(parts[0], policy); common = native(parts[1], policy); branch = parts[2]
        return {'root': str(root), 'common': str(common), 'branch': branch}
    except RuntimeError:
        return None


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.' + str(os.getpid()) + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    os.replace(temporary, path)


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'0'); handle.flush()
        deadline = time.monotonic() + 5
        while True:
            try:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('同一会话的另一项检查仍在运行，本次检查未完成。')
                time.sleep(.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def output_files(cwd):
    directory = cwd / 'outputs'
    if not directory.is_dir():
        return {}
    return {str(p.resolve()): [p.stat().st_mtime_ns, p.stat().st_size]
            for p in directory.iterdir() if p.is_file()}


def markdown_targets(text):
    return [angle or plain for angle, plain in re.findall(r'\]\((?:<([^>\n]+)>|([^\s)]+))\)', text or '')]


def patch_paths(event, policy):
    info = event.get('tool_input') or {}
    if not isinstance(info, dict):
        return []
    command = info.get('command', info.get('patch', info.get('input', '')))
    names = re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', command, re.M) if isinstance(command, str) else []
    names += [info[k] for k in ('file_path', 'path') if isinstance(info.get(k), str)]
    cwd = native(event.get('tool_cwd') or event['cwd'], policy)
    return [native(name if Path(name).is_absolute() or re.match(r'^(?:[A-Za-z]:|/)', name) else cwd / name, policy) for name in names]


class HTMLLinks(HTMLParser):
    def __init__(self):
        super().__init__(); self.references = []; self.ids = set()
    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if 'id' in data:
            self.ids.add(data['id'])
        for field in ('src', 'href'):
            if field in data:
                self.references.append((data[field], tag != 'a'))


def check_artifact(path, policy):
    if not path.exists():
        return [f'本机链接指向的位置不存在：{path}'], []
    if path.is_dir():
        return [], []
    if path.suffix.lower() not in ('.html', '.htm', '.md'):
        return [], []
    text = path.read_text(encoding='utf-8-sig')
    errors, warnings = [], []
    parsed = HTMLLinks()
    if path.suffix.lower() != '.md':
        parsed.feed(text)
        links = parsed.references
    else:
        links = [(ref, False) for ref in markdown_targets(text)]
    for link, resource in links:
        if link.startswith('#'):
            if path.suffix.lower() != '.md' and link[1:] and unquote(link[1:]) not in parsed.ids:
                errors.append(f'{path.name} 内部目录目标不存在：{link}')
            continue
        if re.match(r'^(?:https?:|data:|mailto:|javascript:|app:|plugin:|codex:)', link, re.I):
            if resource and link.startswith(('https:', 'http:')):
                warnings.append(f'{path.name} 依赖外部资源，尚未证明离线可用：{link}')
            continue
        target = re.sub(r':\d+$', '', unquote(link.split('#', 1)[0].split('?', 1)[0]))
        resolved = native(target, policy) if re.match(r'^(?:[A-Za-z]:|/|file:)', target) else (path.parent / target).resolve()
        if not resolved.exists():
            errors.append(f'{path.name} 引用的本机文件不存在：{link}')
    return errors, warnings


def local_links(message, policy):
    result = []
    for target in markdown_targets(message):
        target = re.sub(r':\d+$', '', unquote(target.split('#', 1)[0].split('?', 1)[0]))
        if re.match(r'^(?:[A-Za-z]:[/\\]|/|file:)', target):
            result.append(native(target, policy))
    return list(dict.fromkeys(result))


def context(event, text):
    return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}


def bind_message(session, policy_path):
    args = [sys.executable, str(Path(__file__).resolve()), '--policy', str(policy_path), 'bind', '--session', session, '--root', '<本次实际修改的目录>']
    return ' '.join('"' + arg + '"' if ' ' in arg else arg for arg in args)


def read_context_source(path):
    """Keep only status/digest in state, and isolate failures to one source."""
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError) as error:
        return '', {'status': 'unreadable', 'error': str(error)}
    return text, {'status': 'present' if text.strip() else 'empty',
                  'hash': hashlib.sha256(text.encode()).hexdigest()}


def task_context(cwd, bindings, policy):
    """Use registered records, or one conventional record in the current work folder."""
    registered = [binding for binding in bindings if binding.get('taskRecord')]
    current = [binding for binding in registered if within(cwd, Path(binding['path']))]
    if current:
        registered = [max(current, key=lambda binding: len(binding['path']))]
    for binding in registered:
        native(binding['path'], policy)
    paths = list(dict.fromkeys(native(binding['taskRecord'], policy) for binding in registered))
    notes = []
    if len(paths) > 1:
        return ['本会话登记了多份任务记录，请核对当前任务后重新登记现行文件：\n' +
                '\n'.join(str(path) for path in paths)], []
    if not paths:
        work = (cwd / 'work').resolve()
        candidates = [work / name for name in
                      ('task.md', 'task-state.md', 'task-record.md', 'task-notes.md')]
        if within(work, cwd.resolve()):
            paths = [path for path in candidates if within(path.resolve(), work) and path.is_file()]
        if len(paths) > 1:
            notes.append('发现多份任务记录，请按当前任务确认后用 bind --task-record 登记现行文件：\n' +
                         '\n'.join(str(path) for path in paths))
            paths = []
    records, fingerprints = [], {}
    for path in paths:
        record, source = read_context_source(path)
        fingerprints[str(path)] = source
        if source['status'] == 'unreadable':
            notes.append('任务记录不可读取，请核对原位置：' + str(path) + '\n' + source['error'])
            continue
        if source['status'] == 'empty':
            notes.append('任务记录现为空，不再提供此前记录中的资料：' + str(path))
            continue
        if len(record) > 6000:
            record = record[:3000] + '\n\n[中间内容省略，完整要求须读取原文件]\n\n' + record[-3000:]
            label = '开头及末尾节选'
        else:
            label = '全文'
        records.append(f'任务记录参考（最新用户决定优先；{label}；原位置：{path}）：\n' + record)
    return records + notes, fingerprints


def changed_guidance(policy, state):
    """Watch explicit guidance files without injecting their entire contents."""
    paths = [str(Path(__file__).resolve().parent.parent / 'SKILL.md')]
    paths += policy.get('watchFiles', [])
    fingerprints = {}
    errors = {}
    for value in dict.fromkeys(paths):
        key = str(value)
        try:
            path = native(value, policy)
            key = str(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        except (OSError, ValueError) as error:
            digest = {'error': str(error)}
            errors[key] = str(error)
        fingerprints[key] = digest
    previous = state.get('guidanceHashes', {})
    changed = [path for path, digest in fingerprints.items() if previous.get(path) != digest or path not in previous]
    state['guidanceHashes'] = fingerprints
    if changed:
        return '协作指导文件新增或变化，请读取与当前任务相关的文件后继续：\n' + '\n'.join(
            path + ('（本次不可读取：' + errors[path] + '）' if path in errors else '') for path in changed)
    return ''


def dispatch(event, policy, state, policy_path):
    name = event['hook_event_name']; session = event['session_id']
    cwd = native(event['cwd'], policy)
    if 'session' not in state or 'bindings' not in state:
        bindings = state.setdefault('bindings', [])
        if not any(Path(binding['path']) == cwd for binding in bindings):
            bindings.append({'path': str(cwd), 'identity': identity(cwd, policy), 'owned': False})
    state.setdefault('session', session)
    if 'artifactStats' not in state:
        state['artifactStats'] = output_files(cwd)
    state.setdefault('continuedTurns', [])
    state['lastEvent'] = name
    state.setdefault('counts', {})[name] = state.get('counts', {}).get(name, 0) + 1
    state['checkedAt'] = datetime.now(timezone.utc).isoformat()
    if name in ('SessionStart', 'UserPromptSubmit'):
        previous = state.get('contextSources')
        refresh = name == 'SessionStart' or not isinstance(previous, dict) or not all(
            key in previous for key in ('preferences', 'task'))
        previous = previous if isinstance(previous, dict) else {}
        previous_preferences = previous.get('preferences', {})
        preferences, texts = {}, []
        for value in policy['contextFiles']:
            try:
                path = native(value, policy)
                text, source = read_context_source(path)
                key = str(path)
            except (OSError, ValueError) as error:
                key, text, source = str(value), '', {'status': 'unreadable', 'error': str(error)}
            if key in preferences:
                continue
            preferences[key] = source
            if not refresh and previous_preferences.get(key) == source:
                continue
            label = '本机协作选择来源（本次内容替换该来源此前注入的内容；不扩大本次授权）：' + key
            if source['status'] == 'unreadable':
                text = '该来源不可读取，旧内容不能作为现行文件内容继续沿用：' + source['error']
            elif source['status'] == 'empty':
                text = '该来源现为空，不再提供此前文件中的协作选择。'
            texts.append(label + '\n' + text)
        for key in sorted(previous_preferences.keys() - preferences.keys()):
            texts.append('本机协作选择来源已从 contextFiles 移除，不再沿用该来源此前注入的内容：' + key)
        try:
            records, record_hashes = task_context(cwd, state['bindings'], policy)
        except (OSError, ValueError, RuntimeError) as error:
            records = ['任务资料位置无法读取，请核对原位置：' + str(error)]
            record_hashes = {}
        task = hashlib.sha256(json.dumps([records, record_hashes], ensure_ascii=False,
                                        sort_keys=True).encode()).hexdigest()
        task_changed = refresh or previous.get('task') != task
        guidance = changed_guidance(policy, state)
        state['contextSources'] = {'preferences': preferences, 'task': task}
        state.pop('contextHash', None)
        if refresh:
            texts.insert(0, '本次完整刷新替换此前由钩子带入的本机协作选择与任务资料；以下来源为当前读取结果。')
        if task_changed:
            texts.append('当前任务资料参考（须核对与当前请求是否同一任务；以下资料替换此前由钩子带入的任务资料）：\n' +
                         ('\n'.join(records) if records else '当前未取得任务记录，不再提供此前记录中的资料。'))
        if texts:
            texts.append('来源清空、移除或不可读取不等于取消任务或撤销用户明确授权；以最新用户决定和其他现行依据为准。')
        if guidance:
            texts.append(guidance)
        if refresh:
            texts.append('写到当前目录之外前，先核对实际任务位置并登记。登记只记录已获授权的目录，不代表新授权：\n' + bind_message(session, policy_path))
        return context(name, '\n\n'.join(texts)) if texts else {}
    if name == 'PreToolUse':
        paths = patch_paths(event, policy)
        errors = []; identities = {}
        for path in paths:
            bindings = [b for b in state['bindings'] if within(path, Path(b['path']))]
            if not bindings:
                errors.append(f'尚未登记为本次任务目录：{path}。先核对用户要求，再登记实际目录：{bind_message(session, policy_path)}')
                continue
            binding = max(bindings, key=lambda b: len(b['path']))
            folder = path.parent if not path.is_dir() else path
            if folder not in identities: identities[folder] = identity(folder, policy)
            actual = identities[folder]
            # New nested directories may not exist yet; check the registered directory instead.
            if actual is None:
                actual = identity(Path(binding['path']), policy)
            if actual != binding['identity']:
                errors.append(f'登记后仓库或分支发生变化：{path}。原为 {binding["identity"]}，现在为 {actual}。先核对现场，不要直接写入。')
        if errors:
            return {'hookSpecificOutput': {'hookEventName': name, 'permissionDecision': 'deny', 'permissionDecisionReason': '\n'.join(errors)}}
        info = event.get('tool_input') or {}
        explicit = event.get('tool_cwd') or (info.get('cwd') or info.get('workdir') if isinstance(info, dict) else None)
        if explicit and event.get('tool_name') == 'Bash':
            path = native(explicit, policy)
            for binding in state['bindings']:
                if within(path, Path(binding['path'])) and identity(path, policy) != binding['identity']:
                    return context(name, '命令所在目录的仓库或分支已变化，请先核对；本提醒不判断任意脚本的内部写入。')
        return {}
    if name == 'PostToolUse':
        current = output_files(cwd)
        paths = [Path(p) for p, stamp in current.items() if state['artifactStats'].get(p) != stamp]
        paths += [p for p in patch_paths(event, policy) if 'outputs' in p.parts and p.exists()]
        state['artifactStats'] = current
        errors, warnings = [], []
        for path in dict.fromkeys(paths):
            bad, notes = check_artifact(path, policy); errors += bad; warnings += notes
        if errors or warnings:
            return context(name, '文件已生成，但检查发现：\n' + '\n'.join(errors + warnings) + '\n先修正或如实说明限制，不能只凭生成成功宣布可用。')
        return {}
    if name == 'Stop':
        errors, warnings = [], []
        for path in local_links(event.get('last_assistant_message'), policy):
            bad, notes = check_artifact(path, policy); errors += bad; warnings += notes
        state['lastStop'] = {'turn': event.get('turn_id'), 'errors': errors, 'warnings': warnings, 'resourceChecks': []}
        turn = event.get('turn_id')
        if errors and turn and not event.get('stop_hook_active') and turn not in state['continuedTurns']:
            state['continuedTurns'] = (state['continuedTurns'] + [turn])[-32:]
            return {'decision': 'block', 'reason': '自动检查发现以下具体遗漏，请在现有授权内补做或如实说明阻碍；不要追加费用或扩大范围。\n' + '\n'.join(errors)}
        if errors or warnings:
            return {'systemMessage': '收尾检查仍有未确认事项（不再自动续跑）：\n' + '\n'.join(errors + warnings)}
        return {}
    return {}


def check_task_resources(state, roots, policy):
    bindings = {Path(binding['path']): binding for binding in state.get('bindings', []) if binding.get('owned')}
    paths = list(dict.fromkeys(native(root, policy) for root in roots))
    for path in paths:
        if path not in bindings or not bindings[path].get('identity'):
            raise ValueError('未登记为本任务的临时 Git 资源：' + str(path))

    findings = []
    checked_refs = set()
    for path in paths:
        binding = bindings[path]
        registered = binding['identity']
        root = Path(registered['root'])
        common = Path(registered['common'])
        worktree_git_dir = binding.get('worktreeGitDir')
        if worktree_git_dir and native(worktree_git_dir, policy).exists():
            findings.append({'kind': 'worktree_registered', 'path': str(root)})
        elif (worktree_git_dir or registered.get('root') != str(common.parent)) and root.exists():
            findings.append({'kind': 'worktree_path_present', 'path': str(root)})

        branch = registered['branch']
        if branch == 'HEAD' or (common, branch) in checked_refs:
            continue
        checked_refs.add((common, branch))
        ref = 'refs/heads/' + branch
        if run_git(common, 'show-ref', '--verify', '--quiet', ref, missing_ref_ok=True) is not None:
            findings.append({'kind': 'branch_present', 'branch': branch, 'repository': str(common)})
    return {'checked': [str(path) for path in paths], 'findings': findings}


def main():
    sys.stdin.reconfigure(encoding='utf8')
    sys.stdout.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True, type=Path)
    sub = parser.add_subparsers(dest='action')
    bind = sub.add_parser('bind')
    bind.add_argument('--session', required=True)
    bind.add_argument('--root', required=True)
    bind.add_argument('--task-record')
    bind.add_argument('--owned', action='store_true', help='Only for a temporary resource created by this task')
    finish = sub.add_parser('check-task-resources', help='Check explicitly selected temporary resources at task handoff')
    finish.add_argument('--session', required=True)
    finish.add_argument('--root', required=True, action='append')
    args = parser.parse_args()
    event = None
    try:
        args.policy = native(args.policy, {})
        policy = json.loads(args.policy.read_text(encoding='utf-8-sig'))
        event = {'session_id': args.session} if args.action else json.load(sys.stdin)
        key = hashlib.sha256(event['session_id'].encode()).hexdigest()
        state_path = native(policy['stateDir'], policy) / (key + '.json')
        with locked(state_path.with_suffix('.lock')):
            state = json.loads(state_path.read_text(encoding='utf8')) if state_path.exists() else {}
            deferred = normalize_state_paths(state, policy)
            if args.action == 'bind':
                path = native(args.root, policy)
                if not path.is_dir():
                    raise ValueError('登记目录不存在：' + str(path))
                existing = next((b for b in state.get('bindings', []) if b['path'] == str(path)), {})
                binding = {**existing, 'path': str(path), 'identity': identity(path, policy),
                           'owned': args.owned or existing.get('owned', False)}
                if binding['owned']:
                    registered = binding['identity']
                    if not registered or Path(registered['root']) != path:
                        raise ValueError('临时 Git 资源必须登记其工作树根目录：' + str(path))
                    git_dir = native(run_git(path, 'rev-parse', '--absolute-git-dir'), policy)
                    binding['worktreeGitDir'] = str(git_dir) if git_dir != Path(registered['common']) else None
                if args.task_record:
                    record = native(args.task_record, policy)
                    if not record.is_file():
                        raise ValueError('任务记录不存在：' + str(record))
                    binding['taskRecord'] = str(record)
                state.setdefault('bindings', [])[:] = [b for b in state.get('bindings', []) if b['path'] != str(path)] + [binding]
                response = {'registered': binding, 'scope': '登记不扩大用户授权，也不证明目录中的改动属于本任务。'}
            elif args.action == 'check-task-resources':
                response = check_task_resources(state, args.root, policy)
                print(json.dumps(response, ensure_ascii=False))
                return 1 if response['findings'] else 0
            else:
                response = dispatch(event, policy, state, args.policy)
            if deferred:
                state['bindings'].extend(deferred)
            save(state_path, state)
        print(json.dumps(response, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, TimeoutError, subprocess.TimeoutExpired) as error:
        if args.action == 'check-task-resources':
            print(json.dumps({'error': str(error)}, ensure_ascii=False))
            return 2
        # Missing checks must be visible. Do not silently change permissions or loop on errors.
        message = '协作自动检查未完成：' + str(error)
        response = {'systemMessage': message}
        if event and event.get('hook_event_name') in ('SessionStart', 'UserPromptSubmit', 'PostToolUse'):
            response.update(context(event['hook_event_name'], message))
        print(json.dumps(response, ensure_ascii=False))
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
