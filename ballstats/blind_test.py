"""One-off paired replays. No game results, current rosters or official picks enter the test."""
import json
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import replace

from psycopg.types.json import Jsonb

from ballstats import ai_arena as arena

CAP = 3.0


def prompts(brief, hide_history=False):
    b = deepcopy(brief)
    aliases, reverse = {}, {}
    for side, code in [('away', 'TMA'), ('home', 'TMB')]:
        t = b[side]
        aliases[t['team']] = aliases[t['name']] = code
        reverse[code] = t['team']
        # Free text can mention other teams, initials and non-rotation players.
        for p in t['injuries']:
            p['note'] = None
        if 'context_names' not in t:    # briefs before v13 don't say whom these lines name, so nothing could hide them
            t['context'] = [line for line in t.get('context', [])
                            if not line.startswith(('Five as of ', 'Defender play samples', 'Inside 6 ft defended by'))]
        names = [p['name'] for p in t['rotation'] + t['injuries']]
        names += [s.split(' [')[0] for s in t['projected']]
        sit = t.get('if_sit') or dict(names=[], rows=[])
        names += sit['names']
        for r in t.get('opportunities', []) + sit['rows']:
            names.append(r['name'])
            if r['evidence']:
                names.append(r['evidence']['name'])
        for g in b.get('head_to_head', []):
            names += sum(((g.get('changes') or {}).get(t['team']) or {}).values(), [])
        names += t.get('context_names', [])
        names += (t.get('history') or {}).get('names', [])
        ids = {}
        for name in names:
            if not name or name == '?':
                continue
            key = arena.live.norm(name)
            tag = ids.setdefault(key, f'{code[-1]}{len(ids)+1:02d}')
            aliases[name] = tag
            reverse.setdefault(tag, name)
    if hide_history:    # what_if.py: the brief without these lines, with the same labels as the one with them
        for side in ('away', 'home'):
            b[side].pop('history', None)
    named = arena.render_prompt(b)
    pattern = r'(?<![a-zA-Z0-9])(?:' + '|'.join(map(re.escape, sorted(aliases, key=len, reverse=True))) + r')(?![a-zA-Z0-9])'
    blind = re.sub(pattern, lambda m: aliases[m[0]], named)
    if any(len(n)>3 and n in blind for n in aliases):
        raise ValueError('unmasked name')
    instruction = ('\nWrite reason in English in 2 short sentences. Cite the decisive numbers. '
                   'Use the exact team codes and player labels from the brief without translating or guessing names.')
    return named+instruction, blind+instruction, reverse


def restore(text, mapping):
    return re.sub(r'(?<![a-zA-Z0-9])(TM[AB]|[AB]\d{2})(?![a-zA-Z0-9])',
                  lambda m: mapping.get(m[0].upper(), m[0]), text, flags=re.I)


def emit(kind, payload):
    print('PAIR1', kind, json.dumps(payload, ensure_ascii=False, separators=(',', ':')), flush=True)


def run(conn, day):
    # A dated opt-in and a persistent per-arm key make manual cron retries idempotent.
    conn.execute("""CREATE TABLE IF NOT EXISTS live.ai_blind_test (
        game_day date, game_id text, model text, arm text, answer jsonb,
        PRIMARY KEY (game_day, game_id, model, arm))""")
    if not conn.execute("SELECT pg_try_advisory_lock(74210516)").fetchone()[0]:
        return
    briefs = conn.execute("""SELECT g.game_id, coalesce(r.brief,b.brief)
        FROM live.game g JOIN live.ai_brief b ON b.game_id=g.game_id AND b.built_at < g.tipoff
        LEFT JOIN live.ai_rebrief r ON r.game_id=g.game_id AND r.built_at < g.tipoff
        WHERE g.home AND g.game_date=%s AND g.tipoff < now() ORDER BY g.game_id""", (day,)).fetchall()
    previous = conn.execute("SELECT game_id,model,arm,answer FROM live.ai_blind_test WHERE game_day=%s", (day,)).fetchall()
    done = {(gid,m,arm): a for gid,m,arm,a in previous}
    spent = sum(a['cost'] for a in done.values())
    jobs = []
    for gid, b in briefs:
        named, blind, mapping = prompts(b)
        emit('map', [gid, b.get('prompt_version'), mapping])
        for model in arena.MODELS:
            for arm, prompt in [('blind',blind),('named',named)]:
                k = gid, model.id, arm
                if k in done and done[k]['winner']:
                    emit('pick', [*k,done[k]])
                    continue
                teams = {'home':'TMB','away':'TMA'} if arm=='blind' else {s:b[s]['team'] for s in ('home','away')}
                jobs.append((k, model, teams, prompt, mapping if arm=='blind' else {}))
    random.Random(day.isoformat()).shuffle(jobs)
    emit('start', [day.isoformat(),len(briefs),len(jobs),spent])
    key = os.environ['OPENROUTER_API_KEY']
    budget = arena.Budget(spent, CAP)
    # Reserve for the full output allowance and a generous input estimate per attempt.
    def call(job, attempt):
        k,m,teams,prompt,mapping = job
        # Retry truncated responses without changing the facts, teams or selected model.
        limit = arena.MAX_TOKENS
        if k in done:
            if m.id.startswith(('nvidia/', 'tencent/')):
                limit = 12000
                if attempt == 0:
                    m = replace(m, reasoning=(('enabled', False),))
            elif m.id.startswith('deepseek/') and 'finish_reason length' in done[k].get('error',''):
                m = replace(m, reasoning=(('enabled', False),))
            elif m.id.startswith(('thinkingmachines/', 'deepseek/')):
                limit = 8000
        reserve = (max(len(prompt),5000)*m.price_in + limit*m.price_out)/1e6
        if not budget.reserve(reserve):
            return None
        cost = 0
        result = dict(winner=None, prob=None, reason='', cost=done.get(k,{}).get('cost',0))
        try:
            text,usage,_ = arena._call(m, prompt, key, max_tokens=limit,
                                         json_mode=k in done and m.id.startswith("meta-llama/"))
            cost = arena._cost(m,usage)
            a = arena.parse_answer(text,**teams)
            if not a['reason']:
                raise ValueError('empty reason')
            result.update(winner=mapping.get(a['winner'], a['winner']), prob=a['home_win_prob'],
                          reason=restore(a['reason'],mapping))
        except Exception as exc:
            if len(exc.args)>1 and isinstance(exc.args[1],dict):
                cost = arena._cost(m,exc.args[1])
            result['error'] = type(exc).__name__ + (str(exc.args[0])[:90] if isinstance(exc, (RuntimeError, ValueError)) and exc.args else '')
        finally:
            budget.settle(reserve,cost)
        result['cost'] += cost
        return result

    with ThreadPoolExecutor(max_workers=12) as pool:
        for attempt in range(2):
            pending = {pool.submit(call,job,attempt):job for job in jobs}
            jobs = []
            for f in as_completed(pending):
                job = pending[f]
                k, result = job[0], f.result()
                if result is None:
                    jobs.append(job)
                    continue
                conn.execute("""INSERT INTO live.ai_blind_test VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT (game_day,game_id,model,arm) DO UPDATE SET answer=excluded.answer""",
                             (day,*k,Jsonb(result)))
                done[k] = result
                emit('pick', [*k,result])
                if not result['winner']:
                    jobs.append(job)
    emit('end', [len(done),len(jobs),budget.spent])
