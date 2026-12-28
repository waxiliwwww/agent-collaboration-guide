"""Small shared task record. No model, shell commands, server or chat transcripts."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import time


DEFAULT_STORE = Path(__file__).resolve().parents[1] / 'local' / 'codex-hook-state'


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


def artifact_digest(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f'请重新核对文件：{path.name}')
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def stale_proofs(g, only=None):
    """Recheck only files linked to the supplied evidence, including external edits."""
    stale = []
    for key, files in g.get('artifacts', {}).items():
        if key not in g['proof']:
            continue
        for path, previous in files.items():
            if only is not None and path not in only:
                continue
            try:
                if artifact_digest(path) == previous:
                    continue
            except (OSError, ValueError):
                pass
            stale.append(key)
            del g['proof'][key]
            g.pop('reviewing', None)
            g.pop('reminded', None)
            break
    return stale


# Only inspect observations from the executor, never raw tool output or
# user prompts. A match can require review, never trigger an external action.
_UNSETTLED = re.compile(
    r'(?:没有|没能|未能|还没|未)(?:找到|达到|通过|生效|成功|解决)'
    r'|(?:仍然?|依然|实际|但|却|结果|还是).{0,40}(?:不一致|不符|缺失|未完成|不可用|失败|报错|无法|未解决|不满足|不支持)'
    r'|(?:无法|未能)(?:直接|正常|独立)?(?:打开|访问|恢复|读取|连接|运行|启动|获取)'
    r'|\b(?:not found|does not match|(?:still |remains? )(?:missing|unverified|unresolved|blocked|broken|unavailable)'
    r'|cannot (?:access|open|verify|read))\b', re.I)
_PRIVATE = re.compile(r'(?:密码|凭据|口令|密钥|令牌|手机号|身份证|[\\/@]|://|[A-Za-z0-9_+=-]{24}|'
                      r'\b(?:api[_-]?key|authorization|token|secret|password|cookie|bearer)\b|\d{9})', re.I)


def observe(g, text, *, explicit=False, when=None):
    """Return observations in this statement, including repeats of open facts."""
    if not text or not text.strip():
        if explicit:
            raise ValueError('请描述需跟进的实际发现')
        return []
    records = g.setdefault('findings', {})
    known = {' '.join(row['text'].split()).casefold(): k for k, row in records.items()
             if not row.get('reason') or (not explicit and row.get('disposition') == 'exclude')}
    mentioned = []
    parts = [text] if explicit else re.split(r'[。！\n；]|(?<=[?？])|(?<=\.)\s+', re.sub(r'(?s)\x60{3}.*?\x60{3}', '', text))
    for part in parts:
        item = ' '.join(part.replace('**', '').strip(' \t-*').split())
        if not explicit:
            if item.startswith(('>', '#', '如果', '假如', '若', '例如', '样例', '图例')):
                continue
            if _PRIVATE.search(item) or re.search(r'[?？]|是否|假设|举例', item):
                continue
            issue = _UNSETTLED.search(item)
            if not issue or re.search(r'(?:现已|已(?:经)?(?:修复|解决|恢复|能))|now (?:works|resolved)', item[issue.end():], re.I):
                continue
            # Check the entire sentence for secrets and resolutions before excerpting.
            if len(item) > 200:
                start = max(0, min(issue.start() - 72, len(item) - 198))
                item = ('…' if start else '') + item[start:start + 198] + ('…' if start + 198 < len(item) else '')
        if not item:
            continue
        match = item.casefold()
        if match in known:
            key = known[match]
            if when:
                records[key]['when'] = when
            if not records[key].get('reason'):
                mentioned.append(key)
            continue
        key = 'F' + str(len(records) + 1)
        row = records[key] = dict(text=item, source='executor' if explicit else 'observation')
        if when:
            row['when'] = when
        else:
            row['fresh'] = True
        known[match] = key
        mentioned.append(key)
    return mentioned


def pending(g):
    return {k: v['text'] for k, v in g.get('findings', {}).items() if not v.get('reason')}


def scope_of(text):
    """Keep a stated place of failure when comparing with a later success."""
    problem = re.split(r'但是?|然而|却|\bbut\b', text, flags=re.I)[-1]
    if not _UNSETTLED.search(problem):
        return ''
    match = re.search(r'在([^，。；、\s]{2,22}?)(?:中|上|里|内|下)?(?:仍然?|依然)?(?:没有|没能|未|无法|不能|找不到)', problem)
    if not match:
        match = re.search(r'\b(?:in|on|at|for) (?:the )?([\w.-]+)(?:[., ]|$)', problem, re.I)
    return match[1].rstrip('.') if match else ''


def terms(text):
    return set(re.findall(r'[a-z0-9][a-z0-9_-]{2,}', text.casefold()) + re.findall(r'(?=([一-鿿]{2}))', text))


def focus(g, topic=''):
    """Rank cues for this decision only. They never become requirements by matching."""
    view = []
    purpose = terms(' '.join([g['outcome'], *g['needs'][:g.get('originalCount')], *g.get('scenarios', [])]))
    for key, text in reversed(pending(g).items()):
        row = g['findings'][key]
        scope = scope_of(text)
        if row.get('conflict'):
            priority = -1
        elif row.get('when'):
            if not any(term.casefold() in topic.casefold() for term in row['when'].split()):
                continue
            priority = 0
        elif scope and (not row.get('notified') or terms(scope) & purpose):
            priority = 1
        elif row.get('fresh'):
            priority = 2
        else:
            continue
        view.append((priority, key))
    return [k for _, k in sorted(view, key=lambda pair: pair[0])[:3]]


_UNUSABLE = re.compile(r'(?:无法|未能)(?:直接|正常|独立)?(?:打开|访问|恢复|读取|连接|运行|启动|获取)|cannot (?:access|open|read)', re.I)


def contrary(g, keys):
    # Only a concrete failure in a claimed result, not every observation.
    found = False
    for key in keys:
        row = g['findings'][key]
        if _UNUSABLE.search(row['text']):
            g.pop('reviewing', None)
            row['conflict'] = found = True
    return found


def contradicts(text, result):
    # An unrelated success cannot by itself settle the original failure.
    scope = scope_of(text)
    return bool((scope or _UNUSABLE.search(text)) and (
        scope.casefold() not in result.casefold() or not terms(text).intersection(terms(result))
        or re.search(r'仍未|尚未|未(?:核对|验证|解决|完成)|仍然?无法|not (?:verified|tested|resolved)', result, re.I)))


def follow_up(g, args):
    stage, finished = getattr(args, 'stage', None), getattr(args, 'stage_done', None)
    if stage is not None and not stage.strip():
        raise ValueError('请指定当前阶段')
    if finished is not None:
        if not g.get('stage') or not finished.strip():
            raise ValueError('结束阶段需要当前阶段和实际结果')
        g['lastStage'] = g.pop('stage') + ' · ' + finished.strip()
        for row in g.get('findings', {}).values():
            row.pop('fresh', None)
        contrary(g, observe(g, finished))
    if stage:
        g['stage'] = stage.strip()
    # A partial step (proof plus gap on the same condition) is not a new outcome.
    open_ids = dict(getattr(args, 'gap', None) or [])
    results = [v for k, v in dict(args.proof or []).items()
               if k not in open_ids and k not in g.get('checks', {}) and v.strip()]
    for kind in ('resolve', 'exclude'):
        for key, why in getattr(args, kind, None) or []:
            if key not in pending(g) or not why.strip() or why.strip() == pending(g)[key]:
                raise ValueError('请对待跟进编号说明核实依据或不影响目标的原因')
            row = g['findings'][key]
            replacement = any(terms(v) & terms(row['text']) for v in results)
            if kind == 'resolve' and not replacement and contradicts(row['text'], why):
                row.update(partial=why.strip(), conflict=True)
                continue
            row.pop('conflict', None)
            row.pop('partial', None)
            row.update(disposition=kind, reason=why.strip())
    for text in getattr(args, 'finding', None) or []:
        observe(g, text, explicit=True)
    for text in getattr(args, 'observe', None) or []:
        observe(g, text)
    for trigger, text in getattr(args, 'watch', None) or []:
        if not trigger.strip():
            raise ValueError('请给出会改变决策的触发词')
        observe(g, text, explicit=True, when=trigger.strip())


def goal_view(state, brief=False, *, topic=None, history=False):
    g = state.get('goal')
    if not g:
        return ''
    lines = [f"原目标（用户新决定优先）：{g['outcome']}"]
    rounds = g.get('rounds', [])
    if history:
        for key, verdict, actual in g.get('effects', []):
            lines.append(f'上轮实效 {key} · {verdict} · {actual}')
    for item in (rounds if history else rounds[-1:]):
        lines.append('接续目标 · ' + item)
    if g.get('route'):
        lines.append('重估后 · ' + g['route'])
    if g.get('rethink'):
        lines.append('需要重新评估 · ' + g['rethink'] + '。先查原假设，用 --rethink 写出改变判断的依据和下一步。')
    if g.get('effect'):
        lines.append('整体结果 · ' + g['effect'][1] + ' · ' + g['effect'][2])
    elif needs_effect(g):
        lines.append('用 --effect N met|partial|flat "原目标实际变化" 关联实证。局部进展用 partial，整体无改善用 flat。')
    if g.get('stage'):
        lines.append('当前阶段 · ' + g['stage'])
    elif g.get('lastStage'):
        lines.append('上阶段 · ' + g['lastStage'])
    if history:
        for key, row in g.get('findings', {}).items():
            note = row.get('reason') or row.get('partial') or row.get('when', '')
            lines.append(f"{key} · {row['text']}" + (f' → {note}' if note else ''))
    else:
        keys = focus(g, g.get('stage', '') if topic is None else topic)
        if keys:
            lines.append('线索只作参考。哪项会让用户拿不到原定结果？用 --gap 条件编号 影响 保留关键缺口，背景不追查。')
        for key in keys:
            row = g['findings'][key]
            scope = scope_of(row['text'])
            lines.append(f"{key} · {row['text']}")
            if row.get('partial'):
                lines.append('已有进展 · ' + row['partial'])
            if row.get('conflict'):
                lines.append('仍缺原用途的结果，先说明对下一步的影响。替代路径达标可同时给 --resolve 和相应 --proof，范围外用 --exclude 说明。')
            elif scope:
                lines.append(f'交付时说清「{scope}」能否实现原用途。阶段完成后仍要交代差距，替代结果须满足总目标。')
    for key, label in [('scenarios', '真实用法'), ('decisions', '后续决定')]:
        values = g.get(key, [])
        lines.extend(label + ' · ' + text for text in (values[-2:] if brief and key == 'decisions' else values))
    if brief and g['proof']:
        lines.append(f"已留证 {len(g['proof'])}/{len(g['needs'])}，仍需判断能否支持结论。历史观察用 --history。")
    for i, need in enumerate(g['needs'], 1):
        k = str(i)
        agreement = g.get('agreements', {}).get(k)
        if agreement:
            if history:
                for old in g.get('revisions', {}).get(k, []):
                    lines.append(f"旧约定 {k} · {old['source']} · {old['expected']} → {old['reason']}")
            lines.append(f"现行约定 {k} 依据 {agreement['source']} · {agreement['expected']}")
            if k in g.get('revisions', {}):
                need = '原条件（冲突处按现行约定）' + need
            if k not in g['proof']:
                lines.append(f"对照实际交付用 --compare {k} 实际结果 并附同号 --artifact 或 --basis，差异用 --gap。")
        if brief and k in g['proof'] and not agreement:
            if i <= g.get('originalCount', len(g['needs'])) and k not in g.get('checks', {}):
                lines.append(f"{k}. {need} — 已有人工依据，复核时对照原要求")
            continue
        files = g.get('artifacts', {}).get(k, {})
        label = ' · ' + '、'.join(Path(x).name for x in files) if files else ''
        if k in g.get('gaps', {}):
            progress = g.get('progress', {}).get(k)
            result = ('阶段观察 ' + progress + ' · ' if progress else '') + '仍缺 ' + g['gaps'][k]
        else:
            result = g.get('failures', {}).get(k) or g['proof'].get(k, '待核实')
        if k in g.get('checks', {}):
            path, field, value = g['checks'][k]
            label += f' · 核对 {Path(path).name} {field} = {value}'
        elif g.get('basis', {}).get(k):
            label += ' · ' + g['basis'][k]
        lines.append(f"{k}. {need} — {result}{label}")
    if g.get('hold'):
        lines.append('已暂停，阻碍解除后用 --resume 接续。' + g['hold'])
    elif not g['proof']:
        lines.append('从项目现有入口到下游实际使用，先查最能区分成败的一处。')
    else:
        lines.append('局部有改善但整体没变，就换路。优先补上还会改变结论的缺口。')
    return '\n'.join(lines)


def read_result(path, field):
    """Read a small existing result, never execute a checker from a record."""
    if not Path(path).is_file():
        raise ValueError('缺少可读的结果文件')
    with Path(path).open('rb') as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError('请使用小于 4 MiB 的结果摘要')
    obj = json.loads(data.decode('utf-8-sig'))
    for key in field.split('.'):
        if isinstance(obj, list) and key.isdecimal():
            obj = obj[int(key)]
        elif isinstance(obj, dict):
            obj = obj[key]
        else:
            raise ValueError('无法读取字段')
    return obj, hashlib.sha256(data).hexdigest()


def verify(g):
    failures = {}
    for k, (path, field, expected) in g.get('checks', {}).items():
        if k in g.get('gaps', {}):
            continue
        try:
            actual, digest = read_result(path, field)
            if type(actual) is not type(expected) or actual != expected:
                failures[k] = f'{field} 与约定值不符'
            else:
                if g.get('artifacts', {}).get(k, {}).get(path) != digest:
                    g.pop('reviewing', None)
                g.setdefault('artifacts', {})[k] = {path: digest}
                g['proof'][k] = f'实测字段 {field} = {expected}'
        except (OSError, ValueError, KeyError, IndexError, RecursionError):
            failures[k] = f'不能读取 {Path(path).name} 的 {field}'
        if k in failures:
            g['proof'].pop(k, None)
            g.pop('reviewing', None)
    g['failures'] = failures
    return failures


def needs_effect(g):
    return bool(g.get('rounds') or g.get('effect') or
                len(g['needs']) > 1 and len(g.get('checks', {})) < len(g['needs']))


def source_pointers(g):
    """Flag standalone referrals in manual results, not citations in the basis."""
    pointer = re.compile(r'(?:详见|参见|见|列入|记录在|收录在|包含在|已写入|已纳入)'
                         r'[^，。；,;\n]{0,12}(?:报告|附件|记录|清单|日志|文档|表格|图表)(?:中|内)?$'
                         r'|\b(?:see|refer to|included in|recorded in) (?:the )?(?:report|appendix|logs?)$', re.I)
    refs = {}
    for k, text in g['proof'].items():
        if k in g.get('checks', {}):
            continue
        for part in re.split(r'[，。；,;\n]|(?<=\.)\s+', text):
            if pointer.search(part.strip().rstrip('.')):
                refs[k] = part.strip()
                break
    return refs


def review_focus(g):
    """Surface original wording far from submitted evidence. Never infer failure."""
    if not needs_effect(g):
        return ''
    evidence = terms(' '.join(g['proof'].values()))
    sources = [g['outcome'], *g.get('rounds', [])[-1:]]
    clauses = [part.strip() for source in sources
               for part in re.split(r'[。；！？;!?\n]|(?<=\.)\s+', source)]
    def distance(part):
        return len(terms(part) - evidence)
    cues = sorted(dict.fromkeys(clauses), key=distance, reverse=True)[:2]
    return ' / '.join(part[:240] for part in cues if distance(part) >= 4)


def snapshot(state, brief=False, history=False):
    g = state.get('goal')
    if history and not g and state.get('lastGoal'):
        result = snapshot({'goal': state['lastGoal']}, history=True)
        result.update(status='closed', openFindings=[])
        return result
    if not g:
        return dict(status='closed' if state.get('lastGoal') else 'none', record='', ready=False)
    ids = [str(i) for i in range(1, len(g['needs']) + 1)]
    missing = [int(k) for k in ids if k not in g['proof']]
    manual = [int(k) for k in ids if k in g['proof'] and k not in g.get('checks', {})]
    conflicts = [k for k in pending(g) if g['findings'][k].get('conflict')]
    outstanding = needs_effect(g) and (g.get('effect') or [None, None])[1] != 'met'
    status = 'waiting' if g.get('hold') else ('working' if missing or conflicts or g.get('stage') or
                                           outstanding or g.get('rethink') else 'review')
    return dict(status=status, record=goal_view(state, brief=brief, history=history),
                missing=missing, manual=manual, ready=False,
                effectPending=outstanding, reassess=g.get('rethink'),
                openFindings=list(pending(g)) if history else focus(g, g.get('stage', '')),
                conflicts=conflicts, partial=[k for k in conflicts if g['findings'][k].get('partial')],
                observationCount=len(g.get('findings', {})))


def bind_agreements(g, args, ids, proof, gaps, new_decision):
    """Bind confirmed outcomes to stable condition numbers. No new task list."""
    choices = getattr(args, 'agree', None) or []
    compares = dict(getattr(args, 'compare', None) or [])
    checked = set(g.get('checks', {})) | {v[0] for v in getattr(args, 'expect', None) or []}
    for k, source, expected in choices:
        if k not in ids or not source.strip() or not expected.strip():
            raise ValueError('约定需要已有条件编号、确认来源和可观察的结果')
        current = dict(source=source.strip(), expected=expected.strip())
        if current['source'].startswith('@'):
            path = str(Path(current['source'][1:]).resolve())
            current.update(source='@' + path, digest=artifact_digest(path))
        old = g.get('agreements', {}).get(k)
        if old == current:
            continue
        if old:
            if not new_decision:
                raise ValueError('替换约定需同时用 --decision 说明新决定及原因')
            g.setdefault('revisions', {}).setdefault(k, []).append(dict(old, reason=new_decision))
        g.setdefault('agreements', {})[k] = current
        for group in ('proof', 'artifacts', 'basis', 'progress'):
            g.get(group, {}).pop(k, None)
        if old:
            g.get('gaps', {}).pop(k, None)
        g.pop('reminded', None)
    agreements = g.get('agreements', {})
    if checked.intersection(agreements):
        raise ValueError('自动字段保留原判据。另用 --need 添加需要对照的使用结果')
    if set(proof).intersection(agreements) - set(gaps):
        raise ValueError('此项有确认依据，请用 --compare 代替 --proof，说明实际交付与约定的对照结果')
    for k, actual in compares.items():
        if k not in agreements or not actual.strip() or actual.strip() in (
                agreements[k]['expected'], agreements[k]['source'], g['needs'][int(k)-1]):
            raise ValueError('请对已有约定记录实际观察，不可照抄预期')
        proof[k] = actual.strip()


def assess(g, effects, rethink, changed):
    previous = g.get('effect')
    if previous and previous[1] == 'met' and changed:
        g.pop('effect')
    for key, verdict, actual in effects or []:
        if key not in {str(i+1) for i in range(len(g['needs']))} or verdict not in ('met','partial','flat') or not actual.strip():
            raise ValueError('用 --effect 条件编号 met|partial|flat 原目标实际变化')
    if effects:
        # Later delivery evidence cannot overwrite an earlier unmet outcome.
        key, verdict, actual = min(effects, key=lambda row: ('flat', 'partial', 'met').index(row[1]))
        if verdict == 'met':
            if key in g.get('carried', []):
                raise ValueError('整体结果仍引用上轮证据，请补本轮实际对照，其他条件无需重验')
            if key not in g['proof'] or actual.strip() in (g['outcome'], g['needs'][int(key)-1]):
                raise ValueError('达标需关联已有实证的条件，说明实际效果，不能复写目标')
            if g.get('rethink') and not rethink:
                raise ValueError('上次整体效果不足，先用 --rethink 说明重估后的依据')
        elif verdict == 'flat' or (previous and previous[1] == 'partial'):
            g['rethink'] = actual.strip()
        g['effect'] = [key, verdict, actual.strip()]
        g.pop('reminded', None)
    if rethink is not None:
        if not rethink.strip() or rethink.strip() in (g.get('rethink'), g.get('route')):
            raise ValueError('写明重估后的依据和下一步')
        g['route'] = rethink.strip()
        g.pop('rethink', None)


def check_evidence(state):
    # Stop and explicit review share the checks, but only --check issues a ticket.
    g = state['goal']
    for k in list(g['proof']):
        if not any(g.get(group, {}).get(k) for group in ('artifacts', 'checks', 'basis')):
            del g['proof'][k]
            g.pop('reviewing', None)
            g.setdefault('gaps', {})[k] = '旧记录仅有结论，需补核对来源'
    stale = stale_proofs(g)
    failures = verify(g)
    result = snapshot(state)
    if result.get('reassess'):
        result['error'] = result['reassess'] + '。用 --rethink 交代依据和行动，缺证时用 --gap 保留。'
    elif result.get('effectPending') and not result['missing']:
        result['error'] = '用 --effect N met|partial|flat 对照原目标说明实际结果'
    if failures:
        result['failures'] = failures
    if stale:
        result['error'] = '结果文件变化或不可读，旧复核作废。请重验受影响的条件：' + '、'.join(stale)
    if g.get('stage'):
        result['error'] = '总目标保留中。阶段结束用 --stage-done "阶段实际成果"。'
    if stale or failures or result['status'] != 'review':
        return result
    refs = source_pointers(g) if needs_effect(g) else {}
    if refs:
        g.pop('reviewing', None)
        result.update(status='working', references=refs, error=(
            '结果中有资料指引。请用原编号 --compare 或 --proof 写明实际读到的结果或不影响结论的依据，'
            '出处放 --basis，影响达标且未核实的用 --gap。'))
    return result


def goal_command(state, args, *, hooked=True):
    g = state.get('goal')
    audit = getattr(args, 'audit', False)
    continuation = getattr(args, 'next', None)
    if getattr(args, 'separate', False) and args.start is None:
        raise ValueError('--separate 仅用于 --start 开始无关任务')
    changes = any(getattr(args, name, None) for name in
                  ('need', 'scenario', 'decision', 'agree', 'compare', 'gap', 'proof', 'basis', 'artifact', 'expect',
                   'stage', 'stage_done', 'watch', 'observe', 'finding', 'resolve', 'exclude',
                   'next', 'effect', 'rethink'))
    reading = audit or getattr(args, 'status', False) or getattr(args, 'history', False) or args.check or args.close
    if changes and (reading or args.cancel is not None):
        raise ValueError('更新、检查、结案请分开执行')
    if not changes and not reading and not args.resume and all(
            x is None for x in (args.start, args.cancel, args.hold)):
        raise ValueError('请用 --status 查看任务，或指定要执行的操作')
    if audit:
        source = g or state.get('lastGoal') or {}
        return {k: source[k] for k in ('outcome', 'rounds', 'scenarios', 'decisions',
                'agreements', 'proof', 'basis', 'artifacts', 'checks', 'progress', 'carried')
                if k in source}, 0
    if getattr(args, 'status', False) or getattr(args, 'history', False):
        return snapshot(state, history=getattr(args, 'history', False)), 0
    proof = dict(args.proof or [])
    basis = dict(getattr(args, 'basis', None) or [])
    links = {}
    for key, name in getattr(args, 'artifact', None) or []:
        links.setdefault(key, []).append(str(Path(name).absolute()))
    gaps = dict(getattr(args, 'gap', None) or [])
    if continuation is not None:
        if not continuation.strip() or not (g or state.get('lastGoal')):
            raise ValueError('同任务接续需要原记录和本轮目标')
        if not g:
            g = state['goal'] = state.pop('lastGoal')
            state.pop('justClosed', None)
        if g.get('observed') and not g.get('effect'):
            g.setdefault('effects', []).append(['-', '旧结论', g['observed']])
        for field in ('review', 'observed', 'reminded', 'reviewing'):
            g.pop(field, None)
        previous = g.pop('effect', None)
        if previous:
            g.setdefault('effects', []).append(previous)
            if previous[1] == 'met':
                g['proof'].pop(previous[0], None)
        g.setdefault('rounds', []).append(continuation.strip())
        g['carried'] = sorted(set(g['proof']) - set(g.get('checks', {})))
        g.pop('route', None)
        g['rethink'] = (previous[2] if previous else '切换目标，核对原始用途和仍缺的结果')
        g['kickoff'] = True
    if args.start is not None:
        if g:
            raise ValueError('总目标仍在。同任务换 Goal 用 --next，阶段用 --stage，用户实际换任务才用 --cancel。')
        if state.get('lastGoal') and not getattr(args, 'separate', False):
            raise ValueError('已有上轮记录。先 --history，同任务用 --next 跟进，无关任务才用 --start 加 --separate。')
        needs = [v.strip() for v in args.need]
        if not args.start.strip() or not needs or not all(needs) or len(set(needs)) != len(needs):
            raise ValueError('需要目标和不重复的完成条件')
        if getattr(args, 'separate', False):
            state.pop('activity', None)
        state.pop('lastGoal', None)
        state.pop('justClosed', None)
        g = state['goal'] = dict(outcome=args.start.strip(), needs=needs, originalCount=len(needs),
                                 proof={}, kickoff=True)
    elif args.resume and not g and state.get('lastGoal'):
        state.pop('justClosed', None)
        g = state['goal'] = state.pop('lastGoal')
        prior = g.pop('effect', None)
        if prior:
            g.setdefault('effects', []).append(prior)
            g['proof'].pop(prior[0], None)
            g['rethink'] = '原结论重开，请复核受影响的结果'
        else:
            g['proof'] = {}
        g.pop('review', None)
        g.pop('observed', None)
    elif not g:
        raise ValueError('先用 --start 和 --need 登记当前目标')
    elif args.need:
        for need in args.need:
            if not need.strip() or need.strip() in g['needs']:
                raise ValueError('新增条件不能为空或重复')
            g['needs'].append(need.strip())
    if args.hold is not None or args.cancel is not None:
        reason = (args.hold or args.cancel or '').strip()
        if not reason:
            raise ValueError('需要说明暂停或取消原因')
        if args.cancel:
            state.pop('activity', None)
            del state['goal']
            return {'cancelled': reason}, 0
        g['hold'] = reason
    elif args.resume:
        g.pop('hold', None)
    if not (args.check or args.close):
        follow_up(g, args)
        ids = {str(i) for i in range(1, len(g['needs']) + 1)}
        new_decision = ' / '.join(t.strip() for t in getattr(args, 'decision', None) or []
                                  if t.strip() and t.strip() not in g.get('decisions', []))
        bind_agreements(g, args, ids, proof, gaps, new_decision)
        if (set(links) | set(basis)) - {k for k, v in proof.items() if v.strip()}:
            raise ValueError('--artifact 和 --basis 必须与同编号的 --proof 或 --compare 一起使用')
        for key, option in [('scenarios', 'scenario'), ('decisions', 'decision')]:
            for text in getattr(args, option, None) or []:
                if text.strip() and text.strip() not in g.get(key, []):
                    g.setdefault(key, []).append(text.strip())
        for k, path, field, expected in getattr(args, 'expect', None) or []:
            if k not in ids or not field.strip():
                raise ValueError('核对字段需对应现有条件')
            if k in g.get('checks', {}) and not new_decision:
                raise ValueError('只有用户改变要求时才能修订判据。同次以 --decision 记录新决定。')
            try:
                value = json.loads(expected)
            except ValueError:
                value = expected
            if isinstance(value, (list, dict)):
                raise ValueError('请指定一个能区分成败的字段值')
            g.setdefault('checks', {})[k] = [str(Path(path).absolute()), field, value]
            g['proof'].pop(k, None)
            g.get('artifacts', {}).pop(k, None)
            g.get('basis', {}).pop(k, None)
        if (set(proof) | set(gaps)) - ids:
            raise ValueError('条件编号不存在')
        for k, reason in gaps.items():
            if k in g.get('gaps', {}) and reason.strip() == g['gaps'][k]:
                g['rethink'] = reason.strip()
            if not reason.strip():
                raise ValueError('请写清新发现的缺口')
            # A partial observation can explain a gap, never satisfy the condition.
            progress = proof.pop(k, '').strip()
            if progress:
                g.setdefault('progress', {})[k] = progress
            g.setdefault('gaps', {})[k] = reason.strip()
            g['proof'].pop(k, None)
            g.get('basis', {}).pop(k, None)
        for k, evidence in proof.items():
            if not evidence.strip():
                g['proof'].pop(k, None)
                g.get('basis', {}).pop(k, None)
                g.setdefault('gaps', {})[k] = '已撤回，待重验'
                continue
            g.get('gaps', {}).pop(k, None)
            g.get('progress', {}).pop(k, None)
            if k in g.get('checks', {}):
                if k in links or k in basis:
                    raise ValueError('该条件按已登记的结果字段核对，不接受替代材料')
                continue
            if k not in links and basis.get(k, '').strip():
                g.get('artifacts', {}).pop(k, None)
            agreement = g.get('agreements', {}).get(k, {})
            paths = links.get(k) or ([] if agreement else list(g.get('artifacts', {}).get(k, {})))
            if not paths and not basis.get(k, '').strip():
                raise ValueError('单独陈述不能结案。指定 --artifact N 文件或 --basis N 实际操作与核对来源。可读结果用 --expect。')
            if agreement.get('digest'):
                source = agreement['source'][1:]
                if not basis.get(k, '').strip() and all(Path(x).resolve() == Path(source) for x in paths):
                    raise ValueError('只有原件。还需实际交付物或操作依据')
                paths = [*paths, source]
            if paths:
                g.setdefault('artifacts', {})[k] = {p: artifact_digest(p) for p in paths}
                if agreement.get('digest') and g['artifacts'][k][source] != agreement['digest']:
                    raise ValueError('确认原件已变化，请核对版本，恢复原件或按新决定更新约定')
            g.setdefault('basis', {})[k] = basis.get(k, '').strip()
            g['proof'][k] = evidence.strip()
            if k in g.get('carried', []):
                g['carried'].remove(k)
        g.pop('reviewing', None)
        if args.resume or gaps or args.need or new_decision:
            g.pop('reminded', None)
        if getattr(args, 'expect', None):
            verify(g)
        assess(g, getattr(args, 'effect', None), getattr(args, 'rethink', None),
               proof or gaps or args.need or new_decision or getattr(args,'agree',None) or getattr(args,'expect',None))
        if (needs_effect(g) and not g.get('route') and len(g['proof']) == len(g['needs'])
                and (not g.get('effect') or g['effect'][1] == 'met')):
            g.setdefault('rethink', '对照原委托找证据最弱的一项，判断它会不会推翻整体结论')
        result = snapshot(state, brief=not (args.resume or continuation))
        if getattr(args, 'stage', None) and not g.get('hold'):
            # The proposed action can differ from the user's wording. Reuse the
            # existing stage transition, without saving hints as commitments.
            import sqlite3
            try:
                from lessons import DB, decide
                plan = decide(DB, '', action=g['stage'], context=g['outcome'])
                if plan['probe']:
                    result['decision'] = plan
                    if plan['probe'] == state.get('decisionCue'):
                        state.pop('decisionCue')
            except (ImportError, sqlite3.Error, OSError):
                result['notice'] = '未能读取可选经验，按原始约定判断。'
        return result, 0

    result = check_evidence(state)
    if result['status'] != 'review' or result.get('error') or result.get('failures'):
        return result, 1
    if args.check:
        import secrets
        cue = review_focus(g)
        if cue:
            result['reviewFocus'] = cue
        ticket = secrets.token_hex(8)
        pending = g['reviewing'] = {'ticket': ticket}
        if hooked and state.get('lastEvent') == 'PreToolUse':
            pending['post'] = state['counts'].get('PostToolUse', 0)
        result.update(ticket=ticket, review=(
            ('用 --audit 从原文反查 reviewFocus，容易自证且已获授权时独立复核。引用报告要读出实际结果，措辞不同不必补测。' if cue else '') +
            '对照原委托与仍有效的约定。manual 列出的条件仍靠判断，文件存在或页面可见能证明用户做成了吗？'
            '从真实下游或不同入口核查最可能推翻结论的情况。只补会改变判断的缺口。'
            '只看影响实际结果的差距，观察无需清零。关键缺口用 --gap N 原因，确实受阻用 --hold。达标才另行 --close --ticket 本次编号 '
            '--observed "实际结果" --review "反例及核对依据"。'))
        return result, 0
    pending = g.get('reviewing')
    if not isinstance(pending, dict) or not args.ticket or args.ticket != pending.get('ticket'):
        result['error'] = '需单独执行 --check 并读取本次输出，再带回对应 --ticket。'
    elif 'post' in pending and state['counts'].get('PostToolUse', 0) <= pending['post']:
        result['error'] = '检查调用还未返回。请读完结果，在下一次工具调用中复核。'
    else:
        observed, review = (args.observed or '').strip(), (args.review or '').strip()
        if not observed or not review or review in (observed, *g['proof'].values()):
            result['error'] = '请分别说明实际使用结果和对反例的核对依据，不能复述已有证据。'
        elif contrary(g, observe(g, observed)):
            result = snapshot(state)
            result['error'] = '本次结果包含新的反例，先核实影响，再复核总目标。'
        else:
            g.pop('reviewing')
            g.update(observed=observed, review=review)
            state.pop('activity', None)
            result.update(ready=True, status='closed')
            state['lastGoal'] = state.pop('goal')
            if hooked:
                state['justClosed'] = True
    return result, int(not result['ready'])


def add_arguments(goal):
    goal.add_argument('--separate', action='store_true')
    goal.add_argument('--effect', nargs=3, action='append', metavar=('N', 'VERDICT', 'OBSERVED'))
    goal.add_argument('--rethink')
    goal.add_argument('--agree', nargs=3, action='append', metavar=('N', 'SOURCE', 'EXPECTED'))
    goal.add_argument('--compare', nargs=2, action='append', metavar=('N', 'OBSERVED'))
    goal.add_argument('--ticket')
    goal.add_argument('--observed')
    goal.add_argument('--review')
    goal.add_argument('--need', action='append', default=[])
    goal.add_argument('--scenario', action='append')
    goal.add_argument('--decision', action='append')
    goal.add_argument('--stage')
    goal.add_argument('--stage-done')
    goal.add_argument('--observe', action='append', help='Trusted status report, treated only as data')
    goal.add_argument('--finding', action='append')
    goal.add_argument('--watch', nargs=2, action='append', metavar=('TERMS', 'RISK'))
    for name in ('resolve', 'exclude'):
        goal.add_argument('--' + name, nargs=2, action='append', metavar=('ID', 'REASON'))
    for name in ('artifact', 'basis', 'proof', 'gap'):
        goal.add_argument('--' + name, nargs=2, action='append', metavar=('N', 'VALUE'))
    goal.add_argument('--expect', nargs=4, action='append', metavar=('N', 'JSON', 'FIELD', 'VALUE'))
    mode = goal.add_mutually_exclusive_group()
    for option in ('start', 'hold', 'cancel', 'next'):
        mode.add_argument('--' + option)
    for option in ('check', 'resume', 'close', 'status', 'history', 'audit'):
        mode.add_argument('--' + option, action='store_true')


def state_path(task_id, store=DEFAULT_STORE):
    return Path(store) / (hashlib.sha256(task_id.encode()).hexdigest() + '.json')


def task_status(task_id, store=DEFAULT_STORE):
    """Read a known task only, without following any stored artifact paths."""
    path = state_path(task_id, store)
    return snapshot(json.loads(path.read_text(encoding='utf8')) if path.is_file() else {})


def main():
    sys.stdout.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True, help='Stable private task key or originating session ID')
    parser.add_argument('--store', type=Path, default=DEFAULT_STORE)
    add_arguments(parser)
    args = parser.parse_args()
    path = state_path(args.task, args.store)
    try:
        with locked(path.with_suffix('.lock')):
            state = json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
            result, code = goal_command(state, args, hooked=False)
            if not (args.status or args.history or args.audit):
                save(path, state)
        print(json.dumps(result, ensure_ascii=False))
        return code
    except (OSError, ValueError, KeyError, TimeoutError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
