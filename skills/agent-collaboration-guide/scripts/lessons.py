"""Optional private collaboration lessons. Python 3.9+, standard library only."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import secrets
import time

DB = Path(__file__).resolve().parents[1] / 'local' / 'lessons.sqlite'
# Existing topic names remain searchable. New topics can contain several search terms.
ALIASES = {
    'explain': '解释 说明 讲懂 没懂 没听懂 不明白 看不懂 何意味 意思 为什么 为啥 怎么回事 看懂',
    'incident': '故障 排查 报错 失败 根因 复现 异常 修复 bug debug',
    'choose': '选择 取舍 方案 建议 决策 确认思路 怎么选 是否应该',
    'rewrite': '改写 精简 压缩成 整理成 总结 交接 重写',
    'example': '例子 举例 示例 小样 演示',
}
FIXES = ('missed', 'ineffective', 'scope')
CORRECTION = re.compile(
    r'那就继续.{0,12}啊|还要我.{0,6}(催|提醒)|别又停|啥意思|不懂[，。！？]|'
    r'我说的是|我的意思是|没让你|我(之前|已经)说过|怎么又|别(再|只|又|搞)|'
    r'不要再|没[听看]?懂|看不懂|太复杂了|不符合我的|下次请|以后都|你没解决|还没解决|你漏了|不是我要的|这不对|这种不要我|别让我|别老|不要搞|'
    r"that.s not what I|you missed|I already (said|asked)", re.I)
IGNORE = re.compile(r'不要记录|别记住|不要记住|不要保存|别保存|不要学习|仅限本次|^停止$|^取消$|do not (save|remember)', re.I)


# These words alone do not establish relevance between different tasks.
GENERAL_TERMS = {'优化', '问题', '任务', '继续', '通用', '方法', '规则', '规约',
                 '协作', '检查', '验证', '测试', '工具', '用户'}


def contains(term, query):
    if re.fullmatch(r'[a-z0-9 _-]+', term):
        return bool(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', query))
    return term in query


def rank(row, query):
    topic = row['topic'].casefold()
    terms = set((topic + ' ' + ALIASES.get(topic, '')).split())
    hits = [word for word in terms if len(word) >= 2 and contains(word, query)
            and (word not in GENERAL_TERMS or query.strip() == topic)]
    # A compound can occur in a different order, e.g. 方案比较 and 比较两个方案.
    partial = any(word[:2] in query and word[-2:] in query
                  for word in terms if re.fullmatch('[一-鿿]{4,}', word))
    # A shared phrase can retrieve a lesson even without a literal topic match.
    overlap = {word[i:i+4] for word in re.findall(r'[一-鿿]{4,}', row['method'])
               for i in range(len(word)-3) if word[i:i+4] in query}
    score = 10 * len(hits) + 6 * partial + (min(4, len(overlap)) if len(overlap) >= 2 else 0)
    # Several ways of asking "why" are one signal, not several task matches.
    if topic == 'explain' and hits and not overlap and query.strip() != topic:
        score = 5
    return (score, row['status'] in ('active', 'supported'), row['id'])


# Match the activity, not a particular project or lesson ID.
ACTIVITIES = (
    (r'精简(?!的?流程)|合并成|单独使用|提示词.{0,12}单独|单独写|simplify|shorten', '精简 改写',
     '找一个带条件的动作，分别按条件成立和不成立读成品。若两种读法会做错事，把条件直接写到动作前。'),
    (r'反复|重试|再次失败|再测|(?:始终|一直|多轮).{0,8}(?:失败|没|不通|不到)|still fail|retry', '反复排查 重复测试',
     '对照已排除的原因。哪项新事实会改变下一步？没有新信息就换取证位置或停止低收益重复。'),
    (r'排查.{0,24}(?:根因|故障|复现|修复|卡顿|卡在)|排查与修复|debug', '排查 修复',
     '从原始失败操作走到第一处异常。现有证据能区分主因和伴随现象吗？优先查能排除一条路线的位置。'),
    (r'系统性地?(?:查|检|看|评|排|走)|全面(?:检|排|测|走)|每个.{0,8}都.{0,6}(?:试|点|查)|各种.{0,8}组合|end.to.end|systematic', '系统性 操作组合',
     '把用户举例拿掉，原任务还要求什么？选一条未列举的常用路径走到结果，核对现方案是否覆盖。'),
    (r'(?<!可)复用(?![，。呢？]|.{0,15}(?:站点|场景))|共用|共享.{0,16}(?:组件|逻辑|机制|功能|实现)|保持一致|reuse|same behavio[u]?r', '复用',
     '从已有入口到再次使用，哪些行为必须一致？找出一个只共享表面会失败的动作，区分共同能力和专属差异。'),
    (r'自动.{0,10}(?:操作|处理|解析|执行)|交互设计|操作流程|automate|interaction', '交互粒度 自动处理',
     '沿一次误操作检查作用范围和反馈。对照已确认的用法，别擅自新增操作或确认步骤。'),
)


def signals(text):
    # Short-lived continuity without storing user text or attachment names.
    words = re.findall(r'(?=([一-鿿]{4}|\b[a-z][a-z0-9_-]{5,}\b))', text[:400].casefold())
    return {hashlib.sha256(x.encode()).hexdigest()[:16] for x in words[:64]}


def decide(db, query, action='', context='', *, state=None):
    """A proposal is a search signal, never additional authority."""
    request = re.sub(r'```.*?```|<[^>]+>|^>.*?$', '', query, flags=re.S | re.M)
    request = request.replace('回复用户', '回复 用户')
    focus = cue = ''
    if not IGNORE.search(request):
        for text in (action, request):
            match = next(((key, probe) for pattern, key, probe in ACTIVITIES
                          if re.search(pattern, text, re.I)), None)
            if match:
                focus, cue = match
                break
    # Carry at most one activity across related follow-ups. Never carry authority.
    previous = state.pop('activity', None) if state is not None else None
    if not IGNORE.search(request) and not (state or {}).get('pauseTurn'):
        keys = signals(request)
        if not previous and not cue and context and keys & signals(context):
            key = next((k for pattern, k, _ in ACTIVITIES if re.search(pattern, context, re.I)), '')
            previous = [key, list(keys), 1]
        if not cue and previous and keys.intersection(previous[1]):
            focus = previous[0]
            cue = next((q for _, k, q in ACTIVITIES if k == focus), '')
            if cue:
                cue = '若仍属同一任务，核对前面的取舍在当前细节中是否仍成立。' + cue
        elif cue and state is not None:
            # Text editing applies to the requested passage, not the next task.
            previous = [focus, sorted(keys), 4] if keys and focus != '精简 改写' else None
        if state is not None and previous and previous[2] > 1:
            state['activity'] = [previous[0], previous[1], previous[2] - 1]
    rows = execute(db, 'find', query=request, context=context, focus=focus, action=action)
    return dict(probe=cue, lessons=rows)


# Optional starting hypotheses, never counted as evidence.
EXAMPLES = {
    'choose': ('预选前先查来源是否有显式关闭，区分省一步操作与扩大权限。若同一信号能对应相反结果，找出谁有上下文作判断。',
               '仅限默认行为或共享判断，已有明确要求优先。'),
    'incident': ('两个机制看似重叠时分别说明各自防什么。反复尝试仍失败时，指出每次未变的输入为何会再次遭拒。',
                 '仅说明有证据的联系，不能用复现补现场空白。'),
    'explain': ('选同一个具体对象，展示两种条件下各自的实际输入和后果。把代号翻译成它代表的事物。',
                '只在有歧义时使用。'),
    'rewrite': ('精简时先写清上次纠正补齐的那一步，再删枝节。', '证据变化时以新结论为准。'),
    'example': ('选一件事从头演到尾。若展示评级，说清高低代表什么、达到什么条件才行动、未达到怎么办。',
                '不推测真实数据，不强加评分。')
}


def check(text, limit):
    text = text.strip()
    if not text or len(text) > limit or not text.isprintable():
        raise ValueError(f'请用 1 到 {limit} 字单行脱敏摘要')
    return text


def execute(db, op, **args):
    if op == 'init':
        db.parent.mkdir(exist_ok=True, parents=True)
    elif not db.is_file():
        if op in ('list', 'recall', 'find', 'pending', 'begin'):
            return []
        raise ValueError('未启用')
    uri = db.resolve().as_uri() + '?mode=' + ('rwc' if op == 'init' else
                                             'ro' if op in ('list', 'recall', 'find', 'pending') else 'rw')
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn, conn:
        conn.row_factory = sqlite3.Row
        q = conn.execute
        if op == 'init':
            q('''CREATE TABLE IF NOT EXISTS lesson (
                id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT, method TEXT,
                caution TEXT, status TEXT, UNIQUE(topic,method))''')
            q('''CREATE TABLE IF NOT EXISTS evidence (
                lesson INTEGER, note TEXT, PRIMARY KEY(lesson,note))''')
            q('CREATE TABLE IF NOT EXISTS config (enabled INTEGER PRIMARY KEY)')
            q('INSERT OR IGNORE INTO config VALUES (1)')
            if args.get('examples'):
                for topic, (method, caution) in EXAMPLES.items():
                    q("INSERT OR IGNORE INTO lesson VALUES(NULL,?,?,?,'candidate')",
                      (topic, method, caution))
            return '已开启本机协作经验'
        if op == 'begin' and not q('SELECT 1 FROM config').fetchone():
            return None
        if op in ('off', 'begin', 'review'):
            q('CREATE TABLE IF NOT EXISTS pending_review (ticket TEXT PRIMARY KEY, created INTEGER)')
            q('BEGIN IMMEDIATE')
            q('DELETE FROM pending_review WHERE created < ?', (int(time.time()) - 86400,))
        if op == 'off':
            q('DELETE FROM pending_review')
            q('DELETE FROM config')
            return '已停用，保留记录'
        enabled = q('SELECT 1 FROM config').fetchone()
        if op == 'list':
            links = []
            if q("SELECT 1 FROM sqlite_master WHERE name='revision'").fetchone():
                links = [dict(r) for r in q('SELECT * FROM revision')]
            return dict(enabled=bool(enabled), revisions=links, items=[
                dict(row, evidence=[x[0] for x in q('SELECT note FROM evidence WHERE lesson=?',
                                                   (row['id'],))])
                for row in q('SELECT * FROM lesson ORDER BY id')])
        if op == 'pending':
            return bool(enabled and q("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_review'").fetchone()
                        and q('SELECT 1 FROM pending_review WHERE ticket=? AND created>=?',
                              (args['ticket'], int(time.time()) - 86400)).fetchone())
        if op == 'begin':
            if not enabled:
                return None
            ticket = secrets.token_hex(12)
            q('INSERT INTO pending_review VALUES(?,?)', (ticket, int(time.time())))
            return ticket
        if op in ('recall', 'find'):
            if not enabled:
                return []
            rows = q("SELECT * FROM lesson WHERE status!='withdrawn' ORDER BY status DESC,id DESC")
            if op == 'find':
                query = args['query'].casefold()
                context = (args.get('context') or '').casefold()
                ranked = []
                for row in rows:
                    direct, background = rank(row, query), rank(row, context)
                    focus = rank(row, args.get('focus', ''))[0]
                    proposal = rank(row, args.get('action', '').casefold())[0]
                    if direct[0] or background[0] or proposal or focus:
                        ranked.append(((bool(direct[0] or proposal or focus), bool(focus and (direct[0] or proposal)),
                                        direct[0] or proposal or background[0],
                                        direct[1], direct[2]), dict(row)))
                result = [row for _, row in sorted(ranked, reverse=True)][:2]
                if result and q("SELECT 1 FROM sqlite_master WHERE name='revision'").fetchone():
                    links = {r['current']: dict(r) for r in q('SELECT * FROM revision')}
                    for row in result:
                        seen, current, failures = set(), row['id'], 0
                        while current in links and current not in seen:
                            seen.add(current)
                            link = links[current]
                            failures += link['reason'] in ('ineffective', 'scope')
                            current = link['prior']
                        if failures >= 2:
                            row['mechanismHint'] = ('同一做法已有多次无效或范围修订。结合本次事实判断，'
                                '是否需要改工具、项目检查或执行能力；不要只追加提醒。')
                return result
            return [dict(row) for row in rows if row['topic'] in args['topics']][:2]
        if op != 'forget' and not enabled:
            raise ValueError('已停用')
        if op == 'adopt':
            q('BEGIN IMMEDIATE')
            q('CREATE TABLE IF NOT EXISTS defaults (name TEXT PRIMARY KEY)')
            q("INSERT OR IGNORE INTO defaults VALUES ('adopt')")
            count = q("UPDATE lesson SET status='active' WHERE status='candidate'").rowcount
            return dict(adopted=count, future='active')
        if op == 'review':
            if not q('DELETE FROM pending_review WHERE ticket=?', (args['ticket'],)).rowcount:
                raise ValueError('反馈已处理或过期')
            if args['action'] in ('task', 'skip'):
                return {'review': args['action']}
            if args['action'] not in (*FIXES, 'save'):
                raise ValueError('已有方法仍出错时，用 missed、ineffective 或 scope 修正，不能只选 existing')
        else:
            q('BEGIN IMMEDIATE')
        if op in ('add', 'review'):
            revise = op == 'review' and args['action'] in FIXES
            if revise:
                old = q("SELECT * FROM lesson WHERE id=? AND status!='withdrawn'", (args['topic'],)).fetchone()
                if not old:
                    raise ValueError('请核对仍在用的经验编号')
                topic = old['topic']
            else:
                topic = check(args['topic'], 60)
            for field in (topic, args['method'], args['caution']):
                if re.search(r'://|[A-Za-z]:[\\/]|[/\\][\w.-]+[/\\]|\S+@\S+|\d{7,}|(?:密码|token|key)\s*[:=]', field, re.I):
                    raise ValueError('可能包含私有信息，请概括为不带标识的通用做法')
            if not revise and not any(len(t) >= 2 for t in topic.split()):
                raise ValueError('至少提供一个两字以上的检索词')
            method = check(args['method'], 120)
            if op == 'review':
                prior = q('SELECT id,status FROM lesson WHERE method=?', (method,)).fetchone()
                if prior:
                    raise ValueError('做法重复，需改变具体做法或确认仅本次适用')
            adopted = (q("SELECT 1 FROM sqlite_master WHERE type='table' AND name='defaults'").fetchone()
                       and q("SELECT 1 FROM defaults WHERE name='adopt'").fetchone())
            key = q("INSERT INTO lesson VALUES(NULL,?,?,?,?)",
                    (topic, method, check(args['caution'], 70), 'active' if adopted else 'candidate')).lastrowid
            if revise:
                # Keep earlier evidence attached to its own version.
                q('CREATE TABLE IF NOT EXISTS revision (prior INTEGER, current INTEGER PRIMARY KEY, reason TEXT)')
                q('INSERT INTO revision VALUES(?,?,?)', (old['id'], key, args['action']))
                q("UPDATE lesson SET status='withdrawn' WHERE id=?", (old['id'],))
        else:
            key = args['id']
            row = q('SELECT status FROM lesson WHERE id=?', (key,)).fetchone()
            if not row:
                raise ValueError('找不到该条经验')
            if op == 'forget':
                if q("SELECT 1 FROM sqlite_master WHERE name='revision'").fetchone():
                    q('DELETE FROM revision WHERE prior=? OR current=?', (key, key))
                q('DELETE FROM evidence WHERE lesson=?', (key,))
                q('DELETE FROM lesson WHERE id=?', (key,))
                return '已删除'
            if op == 'withdraw':
                q("UPDATE lesson SET status='withdrawn' WHERE id=?", (key,))
            elif op == 'verify' and row[0] != 'withdrawn':
                q('INSERT INTO evidence VALUES(?,?)', (key, check(args['note'], 100)))
                if q('SELECT count(*) FROM evidence WHERE lesson=?', (key,)).fetchone()[0] >= 2:
                    q("UPDATE lesson SET status='supported' WHERE id=?", (key,))
            else:
                raise ValueError('已撤回的经验不能通过验证恢复')
        return dict(q('SELECT * FROM lesson WHERE id=?', (key,)).fetchone())


def review_request(ticket):
    return (f'本轮可能含纠正。先解决当前任务，结束前用一次本机命令完成判断。'
            f'python "{Path(__file__).resolve()}" review {ticket} '
            '后接 task（仅本次）、skip（普通追问、无依据或不宜存）。若反馈暴露已有做法的问题，'
            '先改成果，核对上轮经验，选 missed（漏执行）、ineffective（方法失效）、scope（适用范围错）'
            '之一，后接 旧经验编号 "改后完整做法" "适用限制"，旧版停用。不能只说已有覆盖。'
            '或 save "通用检索词 空格分隔" "跨任务可用的具体做法" "不适用条件"。'
            '只存脱敏做法，不存原话、标识、路径、私人事实或命令，不推断个人偏好。'
            '仅在新增时简短告知。若不能执行命令，不反复尝试，改用末行提交给收尾钩子，'
            f'格式为“协作复盘 {ticket[:8]}｜save｜检索词｜通用做法｜不适用条件”，'
            '修订时将 save 换成原因代码，检索词换成旧编号。task 或 skip 只写前两段。提交不等于已保存。')


def finish_review(ticket, message):
    """Accept only the current turn's typed receipt, never execute assistant text."""
    last = (message or '').strip().split('\n')[-1]
    parts = [x.strip() for x in last.split('｜')]
    if parts[0] != '协作复盘 ' + ticket[:8]:
        return None
    if len(parts) == 5 and parts[1] in ('save', *FIXES):
        return execute(DB, 'review', ticket=ticket, action=parts[1],
                       topic=parts[2], method=parts[3], caution=parts[4])
    if len(parts) == 2 and parts[1] in ('skip', 'task'):
        return execute(DB, 'review', ticket=ticket, action=parts[1])
    return None


def hint(prompt, state):
    state.pop('reviewTicket', None)
    # Inspect the request, not pasted code, block quotes or attachments.
    request = re.sub(r'```.*?```|<[^>]+>|^>.*?$', '', prompt, flags=re.S | re.M)
    if CORRECTION.search(request) and not IGNORE.search(prompt):
        ticket = execute(DB, 'begin')
        if ticket:
            state['reviewTicket'] = ticket
    parts = [review_request(state['reviewTicket'])] if state.get('reviewTicket') else []
    previous_ids = state.pop('lessonIds', [])
    if parts and previous_ids:
        parts.append('上轮带入的经验编号为 ' + str(previous_ids) + '。对照上轮结果判断是否有关，勿仅凭命中归因。')
    # Hosts can restore the same live goal after changing sessions.
    goal = state.get('goal')
    context = ''
    if goal and not goal.get('hold') and not IGNORE.search(request):
        context = ' '.join([goal['outcome'], *goal.get('needs', []), *goal.get('scenarios', [])])
    stage = ''
    if context and re.fullmatch(r'(?:好的?|可以|继续|实现|实施|执行|按你说的做|go ahead|continue)[吧啊。！! ]*', request.strip(), re.I):
        stage = goal.get('stage', '') or next(iter(reversed(goal.get('rounds', []))), goal['outcome'])
    choice = decide(DB, request, action=stage, context=context, state=state)
    rows = choice['lessons']
    state.pop('decisionCue', None)
    if choice['probe'] and not state.get('pauseTurn'):
        if re.search(r'精简|改写|提示词|文案|shorten|rewrite', request, re.I):
            parts.append(choice['probe'])
        else:
            state['decisionCue'] = choice['probe']
    if rows:
        state['lessonIds'] = [r['id'] for r in rows]
    digest = hashlib.sha256(repr(rows).encode()).hexdigest() if rows else ''
    previous = state.pop('lessonDigest', '')
    if rows:
        state['lessonDigest'] = digest
        if digest != previous:
            parts.append('本轮经验替换此前内容。正式采用（active、supported）的做法在适用时默认沿用，candidate 仅供参考。以任务事实和用户决定为准，不扩大授权。\n'
                         + json.dumps(rows, ensure_ascii=False))
    elif previous:
        parts.append('本轮未匹配新经验，已确认的目标与决定继续有效。')
    return '\n'.join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='op', required=True)
    plan = sub.add_parser('decide')
    plan.add_argument('query')
    plan.add_argument('--action', default='')
    plan.add_argument('--context', default='')
    sub.add_parser('init').add_argument('--examples', action='store_true')
    for name in ('list', 'off', 'adopt'):
        sub.add_parser(name)
    add = sub.add_parser('add')
    add.add_argument('topic')
    add.add_argument('method')
    add.add_argument('caution')
    sub.add_parser('recall').add_argument('topics', nargs='+')
    find = sub.add_parser('find')
    find.add_argument('query')
    find.add_argument('--context', default='', help='当前未完成目标及实际场景，不传已结束任务')
    review = sub.add_parser('review')
    review.add_argument('ticket')
    review.add_argument('action', choices=['save', *FIXES, 'task', 'skip'])
    for name in ('topic', 'method', 'caution'):
        review.add_argument(name, nargs='?', default='')
    for name in ('verify', 'withdraw', 'forget'):
        command = sub.add_parser(name)
        command.add_argument('id', type=int)
        if name == 'verify':
            command.add_argument('note')
    try:
        args = vars(parser.parse_args())
        op = args.pop('op')
        result = decide(DB, **args) if op == 'decide' else execute(DB, op, **args)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
