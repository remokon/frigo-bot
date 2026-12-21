"""Statistiche mosse per il wrapped (Protect/recupero/crit/Gunk Shot).

Uso (backfill dell'anno corrente, dati letti dai .json dei replay):
    uv run python move_stats.py backfill [YY]     # default: anno corrente
    uv run python move_stats.py backfill_events [YY]   # target/switch/tera/hazard/setup
    uv run python move_stats.py report [YY]
"""
import os
import sys
import time
from datetime import datetime

import requests
from scipy import stats as sps

import db
import replay_reader

SLEEP_SECONDS = 0.3
MIN_GUNK_USES = 5


def _year_frigos(conn, yy):
    rows = conn.execute(
        "SELECT progr, replay_link FROM frigos WHERE substr(data, 7, 2)=? ORDER BY progr", (yy,)).fetchall()
    return rows


def backfill(db_path, yy=None):
    yy = yy or datetime.now().strftime('%y')
    conn = db.openDbConn(db_path)
    done = {r[0] for r in conn.execute("SELECT DISTINCT frigo FROM player_move_stats")}
    todo = [(p, l) for p, l in _year_frigos(conn, yy) if p not in done]
    print('{} frigo da elaborare (anno {})'.format(len(todo), yy))
    failed = []
    for i, (progr, link) in enumerate(todo, 1):
        try:
            r = requests.get(link + '.json', timeout=replay_reader.REPLAY_TIMEOUT_SECONDS)
            r.raise_for_status()
            log_text = r.json()['log']
            players, *_ = replay_reader.parse_replay_log(log_text)
            ms = replay_reader.parse_move_stats(log_text.split('\n'))
            # il giocatore salvato in frigos per quel seat (player1..player4 = p1..p4)
            seats = conn.execute(
                "SELECT player1, player2, player3, player4 FROM frigos WHERE progr=?", (progr,)).fetchone()
            for pid, name in zip(('p1', 'p2', 'p3', 'p4'), seats):
                db.insertMoveStats(conn, progr, name, ms[pid])
            conn.commit()
        except Exception as e:
            failed.append(progr)
            print('frigo {} fallita: {}'.format(progr, e))
        if i % 50 == 0:
            print('{}/{}'.format(i, len(todo)))
        time.sleep(SLEEP_SECONDS)
    conn.close()
    print('fatto. fallite: {}'.format(failed))


def backfill_events(db_path, yy=None):
    """Backfill di player_event_stats (target, switch, tera, hazard, setup)
    per i frigo dell'anno indicato (default: corrente) non ancora elaborati."""
    yy = yy or datetime.now().strftime('%y')
    conn = db.openDbConn(db_path)
    done = {r[0] for r in conn.execute("SELECT DISTINCT frigo FROM player_event_stats")}
    todo = [(p, l) for p, l in _year_frigos(conn, yy) if p not in done]
    print('{} frigo da elaborare (anno {})'.format(len(todo), yy))
    failed = []
    for i, (progr, link) in enumerate(todo, 1):
        try:
            r = requests.get(link + '.json', timeout=replay_reader.REPLAY_TIMEOUT_SECONDS)
            r.raise_for_status()
            ev = replay_reader.parse_event_stats(r.json()['log'].split('\n'))
            seats = conn.execute(
                "SELECT player1, player2, player3, player4 FROM frigos WHERE progr=?", (progr,)).fetchone()
            names = dict(zip(('p1', 'p2', 'p3', 'p4'), seats))
            for pid, name in names.items():
                db.insertEventStats(conn, progr, name, replay_reader.resolve_target_keys(ev[pid], names))
            conn.commit()
        except Exception as e:
            failed.append(progr)
            print('frigo {} fallita: {}'.format(progr, e))
        if i % 50 == 0:
            print('{}/{}'.format(i, len(todo)))
        time.sleep(SLEEP_SECONDS)
    conn.close()
    print('fatto. fallite: {}'.format(failed))


def _first_frigo_of_year(conn, yy):
    r = conn.execute("SELECT MIN(progr), MAX(progr) FROM frigos WHERE substr(data, 7, 2)=?", (yy,)).fetchone()
    return r


def wrapped_move_stats(conn, from_frigo=None, to_frigo=None):
    """Percentuali per giocatore + test di significativita' sul Gunk Shot.
    Per ogni giocatore con >= MIN_GUNK_USES Gunk Shot: Fisher exact (due code)
    del suo tasso di miss contro quello di tutti gli altri giocatori messi
    insieme, piu' un chi-quadro globale sulla tabella giocatori x (miss, hit).
    Il p-value per-giocatore non e' corretto per test multipli: il campo
    'p_holm' lo e' (Holm-Bonferroni)."""
    raw = db.getMoveStatsByPlayer(conn, from_frigo, to_frigo)
    out = {}
    for name, d in raw.items():
        pct = lambda a, b: (100.0 * d[a] / d[b]) if d[b] else None
        out[name] = dict(d,
                         protect_pct=pct('protect', 'moves'),
                         recovery_pct=pct('recovery', 'moves'),
                         crit_pct=pct('crits', 'dmg_hits'),
                         gunk_miss_pct=pct('gunk_miss', 'gunk_uses'))
    tot_uses = sum(d['gunk_uses'] for d in raw.values())
    tot_miss = sum(d['gunk_miss'] for d in raw.values())
    eligible = [n for n, d in raw.items() if d['gunk_uses'] >= MIN_GUNK_USES]
    for n in raw:
        out[n]['gunk_p'] = None
        out[n]['p_holm'] = None
    for n in eligible:
        d = raw[n]
        o_uses, o_miss = tot_uses - d['gunk_uses'], tot_miss - d['gunk_miss']
        if o_uses > 0:
            table = [[d['gunk_miss'], d['gunk_uses'] - d['gunk_miss']],
                     [o_miss, o_uses - o_miss]]
            out[n]['gunk_p'] = sps.fisher_exact(table)[1]
    ps = sorted((out[n]['gunk_p'], n) for n in eligible if out[n]['gunk_p'] is not None)
    running = 0.0
    for k, (p, n) in enumerate(ps):
        running = max(running, min(1.0, p * (len(ps) - k)))
        out[n]['p_holm'] = running
    global_p = None
    if len(eligible) >= 2:
        tbl = [[raw[n]['gunk_miss'], raw[n]['gunk_uses'] - raw[n]['gunk_miss']] for n in eligible]
        if sum(r[0] for r in tbl) > 0 and sum(r[1] for r in tbl) > 0:
            global_p = sps.chi2_contingency(tbl)[1]
    return out, {'gunk_uses': tot_uses, 'gunk_miss': tot_miss,
                 'gunk_miss_pct': (100.0 * tot_miss / tot_uses) if tot_uses else None,
                 'gunk_global_p': global_p, 'eligible': eligible}


def report(db_path, yy=None):
    yy = yy or datetime.now().strftime('%y')
    conn = db.openDbConn(db_path)
    lo, hi = _first_frigo_of_year(conn, yy)
    out, g = wrapped_move_stats(conn, lo, hi)
    f = lambda v: '  -  ' if v is None else '{:5.1f}'.format(v)
    print('{:<14}{:>6}{:>9}{:>9}{:>8}{:>8}{:>8}{:>9}{:>9}'.format(
        'player', 'games', 'protect%', 'recov%', 'crit%', 'gunk n', 'miss%', 'p', 'p_holm'))
    for n, d in sorted(out.items(), key=lambda x: -x[1]['gunk_uses']):
        print('{:<14}{:>6}{:>9}{:>9}{:>8}{:>8}{:>8}{:>9}{:>9}'.format(
            n, d['games'], f(d['protect_pct']), f(d['recovery_pct']), f(d['crit_pct']),
            d['gunk_uses'], f(d['gunk_miss_pct']),
            '{:.3f}'.format(d['gunk_p']) if d['gunk_p'] is not None else '-',
            '{:.3f}'.format(d['p_holm']) if d['p_holm'] is not None else '-'))
    print('\nGunk Shot globale: {} usi, {} miss ({}%), chi2 p={}'.format(
        g['gunk_uses'], g['gunk_miss'], f(g['gunk_miss_pct']).strip(), g['gunk_global_p']))
    conn.close()


if __name__ == '__main__':
    path = os.environ.get('DB_PATH', 'frigo.db')
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'report'
    year = sys.argv[2] if len(sys.argv) > 2 else None
    {'backfill': backfill, 'backfill_events': backfill_events, 'report': report}[cmd](path, year)
