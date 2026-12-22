"""Frigante profiles for Frigo Wrapped (simulation stage: no HTML frame yet).

Each profile gets a compatibility score 0-100 per player; the top one is the
player's profile.  Usage:
    uv run python wrapped_profiles.py [--year 2026]
"""
import argparse
import math
from collections import Counter, defaultdict

from scipy import stats as sps

import db
import move_stats
import wrapped
import wrapped_joks as wj

MIN_MOVES_GAMES = 30      # min games to be eligible for move-based roles
MISS_ALPHA = 0.05         # Holm-corrected significance for the gunk shot
FEW_GAMES_FULL, FEW_GAMES_ZERO = 12, 40
SNIPER_FLOOR = 85         # best win-rate player always gets a sniper score this high
COMBINE_DELTA = 8         # profiles within this many points of the top are combined
MAX_COMBO = 3
BIAS = {'pillar': 10, 'israeli': -5}   # tie-break bias in assignment only (pillar > israeli)
MIN_COMPAT = 40           # below this: no profile (generic recap)
MIRACLE_OVERRIDE = 50     # compat >= this => "miracolato" beats everything
WINCON_PRIOR_K = 10

PROFILES = ['protector', 'israeli', 'miracle', 'ronaldinho', 'trying',
            'grinder', 'pillar', 'upcoming', 'sniper', 'deflowerer']   # main profiles
EXTRA = 'gunk_misser'   # extra frame, not competing with the main profile


def _cdf(z):
    return float(sps.norm.cdf(z))


def _zmap(vals):
    """{k: z} over a dict, population z-score."""
    if len(vals) < 2:
        return {k: 0.0 for k in vals}
    m = sum(vals.values()) / len(vals)
    sd = math.sqrt(sum((v - m) ** 2 for v in vals.values()) / len(vals))
    return {k: ((v - m) / sd if sd > 1e-9 else 0.0) for k, v in vals.items()}


def _clip01(x):
    return max(0.0, min(1.0, x))


def _wincon_strength(conn, allf, year, stats):
    """Per player: average (leave-one-out, shrunk) all-time wincon win rate of
    the mons they picked as wincon this year."""
    winner = {f['progr']: f['winner'] for f in allf}
    yprogr = {f['progr'] for f in allf if f['date'] and f['date'].year == year}
    uses, wins = Counter(), Counter()                # per mon
    puses, pwins = Counter(), Counter()              # per (mon, player)
    for frigo, player, spawn in conn.execute("SELECT frigo, player, spawn FROM spawns WHERE winconato=1"):
        if frigo not in winner:
            continue
        w = winner[frigo] == player
        uses[spawn] += 1; wins[spawn] += w
        puses[(spawn, player)] += 1; pwins[(spawn, player)] += w
    prior = sum(wins.values()) / max(1, sum(uses.values()))
    out = {}
    for p in stats:
        vals = []
        for frigo, player, spawn in conn.execute(
                "SELECT frigo, player, spawn FROM spawns WHERE winconato=1 AND player=?", (p,)):
            if frigo not in yprogr:
                continue
            n = uses[spawn] - puses[(spawn, p)]
            w = wins[spawn] - pwins[(spawn, p)]
            vals.append((w + WINCON_PRIOR_K * prior) / (n + WINCON_PRIOR_K))
        out[p] = sum(vals) / len(vals) if vals else prior
    return out, prior


def compute_profiles(conn, year, stats=None, meta=None):
    if stats is None:
        stats, meta = wrapped.build_stats(conn, year)
    allf, yf = wrapped.load_year(conn, year)
    lo, hi = min(f['progr'] for f in yf), max(f['progr'] for f in yf)
    ms, _ = move_stats.wrapped_move_stats(conn, lo, hi)

    # participation rate per year = games / frigos played that year (4 seats per frigo)
    tot, gm = Counter(), defaultdict(Counter)
    for f in allf:
        if f['date']:
            tot[f['date'].year] += 1
            for p in f['players']:
                gm[p][f['date'].year] += 1
    rate = lambda p, y: gm[p][y] / tot[y] if tot[y] else 0.0
    wins_y = defaultdict(Counter)
    for f in allf:
        if f['date'] and f['winner']:
            wins_y[f['winner']][f['date'].year] += 1
    field_wr = sum(s['wins'] for s in stats.values()) / sum(s['games'] for s in stats.values())

    elig = [p for p, s in stats.items() if s['games'] >= MIN_MOVES_GAMES and p in ms]
    strength, _ = _wincon_strength(conn, allf, year, stats)
    z_prot = _zmap({p: ms[p]['protect_pct'] for p in elig})
    z_rec = _zmap({p: ms[p]['recovery_pct'] for p in elig})
    z_str = _zmap({p: strength[p] for p in elig})
    z_cesso = _zmap({p: stats[p]['cesso_tries'] / stats[p]['games'] for p in elig})

    scores = {p: {k: 0.0 for k in PROFILES + [EXTRA, 'fading']} for p in stats}
    detail = {p: {} for p in stats}

    # protector: exclusive to the single top protector
    protector_top = max(elig, key=lambda p: ms[p]['protect_pct']) if elig else None
    for p in elig:
        scores[p]['protector'] = 100 * _cdf(z_prot[p])
    for p in elig:
        detail[p]['prot'] = ms[p]['protect_pct']

    # gunk shot misser: exclusive, only if significantly worse than the others
    for p in stats:
        d = ms.get(p)
        detail[p]['gunk_sig'] = bool(d and d['p_holm'] is not None and d['p_holm'] < MISS_ALPHA)
    gm_cand = [p for p in stats if detail[p]['gunk_sig']]
    allm = sum(d['gunk_miss'] for d in ms.values()) / max(1, sum(d['gunk_uses'] for d in ms.values())) * 100
    for p in gm_cand:
        d = ms[p]
        detail[p]['gunk_dir'] = 'worse' if d['gunk_miss_pct'] > allm else 'better'
    worse = [p for p in gm_cand if detail[p]['gunk_dir'] == 'worse']
    if worse:
        top = min(worse, key=lambda p: ms[p]['p_holm'])
        scores[top]['gunk_misser'] = 100 * (1 - ms[top]['p_holm'])
        detail[top]['gunk_p_holm'] = ms[top]['p_holm']
        detail[top]['gunk_pct'] = ms[top]['gunk_miss_pct']
        detail[top]['gunk_uses'], detail[top]['gunk_miss'] = ms[top]['gunk_uses'], ms[top]['gunk_miss']
        detail[top]['gunk_field_pct'] = allm

    # Israeli soldier: recovery clicks + strong wincons + (almost) no cessi
    def pct_rank(d, p, high=True):
        o = [v for q, v in d.items() if q != p]
        return sum((d[p] > v) if high else (d[p] < v) for v in o) / len(o) if o else 0.5
    rec_d = {p: ms[p]['recovery_pct'] for p in elig}
    str_d = {p: strength[p] for p in elig}
    ces_d = {p: stats[p]['cesso_tries'] / stats[p]['games'] for p in elig}
    for p in elig:
        # (component, weight): recovery and low-cesso matter most, wincon strength is a tie-breaker
        comps = [(pct_rank(rec_d, p), 2), (pct_rank(ces_d, p, False), 2), (pct_rank(str_d, p), 1)]
        gm_ = math.exp(sum(w * math.log(max(c, 0.02)) for c, w in comps) / sum(w for _, w in comps))
        # all three traits must be at least above-median, else it is not a real Israeli
        penalty = 1.0 if min(c for c, _ in comps) >= 0.4 else 0.5
        scores[p]['israeli'] = 100 * gm_ * penalty
        detail[p].update(rec=ms[p]['recovery_pct'], strength=strength[p],
                         cesso=stats[p]['cesso_tries'] / stats[p]['games'])

    for p, s in stats.items():
        g, wr = s['games'], s['wins'] / s['games']
        # miracle: very few frigo
        scores[p]['miracle'] = 100 * _clip01((FEW_GAMES_ZERO - g) / (FEW_GAMES_ZERO - FEW_GAMES_FULL))
        # ronaldinho: former star, now rarely around and doing worse
        r_now, r_prev = rate(p, year), rate(p, year - 1)
        r_past = max(rate(p, year - 1), rate(p, year - 2))
        w_prev = (wins_y[p][year - 1] / gm[p][year - 1]) if gm[p][year - 1] >= 20 else None
        w_past = sum(wins_y[p][y] for y in range(2000, year)) / max(1, sum(gm[p][y] for y in range(2000, year)))
        star = _clip01((r_past - 0.15) / 0.35)                       # 0.15 -> 0, 0.50+ -> 1
        drop = _clip01((1 - r_now / r_past - 0.2) / 0.6) if r_past else 0   # -20% -> 0, -80% -> 1
        worse_res = _clip01(0.5 + (w_past - wr) / 0.10) if gm[p][year - 1] + gm[p][year - 2] >= 20 else 0.5
        scores[p]['ronaldinho'] = 100 * math.sqrt(star * drop) * (0.75 + 0.25 * worse_res)
        detail[p].update(r_now=r_now, r_past=r_past, w_past=w_past)
        # trying my best: plays much more than before, still below average winrate
        r_prev = rate(p, year - 1)
        grow = _clip01((r_now / r_prev - 1.0) / 1.0) if r_prev > 0 and g >= MIN_MOVES_GAMES else 0.0
        z_wr = (field_wr - wr) / math.sqrt(field_wr * (1 - field_wr) / g)
        below = _clip01(z_wr / 2.5)
        scores[p]['trying'] = 100 * math.sqrt(grow * below)
        detail[p].update(grow=(r_now / r_prev) if r_prev else None, z_wr=z_wr, wr=wr)

    # ---- grinder: most games (relative to the top player)
    max_g = max(s['games'] for s in stats.values())
    for p, s in stats.items():
        scores[p]['grinder'] = 100 * _clip01((s['games'] / max_g - 0.4) / 0.6)

    # ---- pillar: steady week after week and year after year, average results
    rank_rows = {r['name']: r for r in meta['global_ranking']['rows']}
    for p, s in stats.items():
        g = s['games']
        r_now, r_prev = rate(p, year), rate(p, year - 1)
        if g < MIN_MOVES_GAMES or r_prev <= 0 or gm[p][year - 1] < 20:
            continue
        regular = _clip01((s['feats']['regularity'] - 0.5) / 0.5)
        stable = _clip01(1 - abs(r_now / r_prev - 1) / 0.6)         # share of frigo within +-60%
        z_wr = abs(s['wins'] / g - field_wr) / math.sqrt(field_wr * (1 - field_wr) / g)
        average = _clip01(1 - z_wr / 2.0)
        scores[p]['pillar'] = 100 * (regular * stable * average) ** (1 / 3)
        detail[p].update(regular=s['feats']['regularity'], stable=r_now / r_prev)

    # ---- up and coming: climbed the global ranking, plays more, same/better win rate
    n_rank = len(rank_rows)
    for p, s in stats.items():
        g, row = s['games'], rank_rows.get(p)
        if row is None or g < MIN_MOVES_GAMES:
            continue
        then = row['then'] if row['then'] is not None else n_rank + 1     # newcomers start from the bottom
        climb = _clip01((then - row['now']) / 6.0)                      # +6 positions = full
        r_prev = rate(p, year - 1)
        more = _clip01((rate(p, year) / r_prev - 1) / 1.0) if r_prev > 0 else (1.0 if gm[p][year - 1] < 10 else 0.0)
        gp = gm[p][year - 1]
        wr_prev = wins_y[p][year - 1] / gp if gp >= 20 else field_wr
        wr_ok = _clip01(1 - max(0.0, wr_prev - s['wins'] / g) / 0.05)
        scores[p]['upcoming'] = 100 * (climb * more * wr_ok) ** (1 / 3)
        detail[p].update(climb=(then, row['now']), wr_prev=wr_prev)

    # ---- sniper: win rate above the field. Scaled on the best eligible player, who
    # is guaranteed the profile (SNIPER_FLOOR) even if nobody is significantly good
    z_win = {p: (s['wins'] / s['games'] - field_wr) / math.sqrt(field_wr * (1 - field_wr) / s['games'])
             for p, s in stats.items() if s['games'] >= MIN_MOVES_GAMES}
    for p, z in z_win.items():
        scores[p]['sniper'] = 100 * _clip01(z / 2.5)
        detail[p]['z_win'] = z
    if z_win:
        sn = max(z_win, key=z_win.get)
        scores[sn]['sniper'] = max(scores[sn]['sniper'], SNIPER_FLOOR)

    # ---- deflowerer: absolute number of sverginate (first-ever wins of a mon)
    cnt = {p: len(s['sverg']) for p, s in stats.items() if s['games'] >= MIN_MOVES_GAMES}
    if cnt and max(cnt.values()) > 0:
        mx = max(cnt.values())
        for p, c in cnt.items():
            scores[p]['deflowerer'] = 100 * _clip01((c / mx - 0.3) / 0.7)
            detail[p]['sverg'] = c

    # ---- fading out (fallback): share of frigo played collapsed vs last year
    for p, s in stats.items():
        r_prev = rate(p, year - 1)
        if gm[p][year - 1] >= 20 and r_prev > 0:
            scores[p]['fading'] = 100 * _clip01((1 - rate(p, year) / r_prev - 0.2) / 0.6)

    # assignment
    result = {}
    for p in stats:
        sc = scores[p]
        ok = [k for k in PROFILES if k != 'protector' or p == protector_top]
        eff = lambda k: sc[k] + BIAS.get(k, 0)
        if sc['miracle'] >= MIRACLE_OVERRIDE:
            profs = ['miracle']
        else:
            ok.sort(key=eff, reverse=True)
            profs = [k for k in ok if sc[k] >= MIN_COMPAT and eff(k) >= eff(ok[0]) - COMBINE_DELTA][:MAX_COMBO]
            if not profs:
                profs = ['fading'] if sc['fading'] >= MIN_COMPAT else []
        ranked = sorted(PROFILES + [EXTRA, 'fading'], key=lambda k: -sc[k])
        result[p] = dict(profiles=profs, top=profs[0] if profs else 'none',
                         compat=(sum(sc[k] for k in profs) / len(profs)) if profs else 0,
                         scores=sc, ranked=ranked, detail=detail[p],
                         gunk_frame=detail[p]['gunk_sig'], games=stats[p]['games'])
        result[p]['title'], result[p]['comment'] = combo_text(p, year, profs)
    return result


# ---- texts live in wrapped_joks.py
def combo_text(p, year, profs):
    if not profs:
        return None, None
    if len(profs) == 1:
        t, _, c = wj.PROFILE_TEXT[profs[0]]
        return t, c
    key = frozenset(profs)
    if key in wj.PROFILE_COMBOS:
        return wj.PROFILE_COMBOS[key]
    keys = sorted(profs)
    title = 'The ' + ' / '.join(wj.PROFILE_TEXT[k][0].replace('The ', '') for k in keys)
    seed = sum(ord(ch) for ch in '|'.join(keys))
    parts = [wj.PROFILE_TEXT[k][1] for k in keys]
    txt = 'You ' + parts[0]
    for i, c in enumerate(parts[1:]):
        txt += ', {} {}'.format(wj.COMBO_CONNECT[(seed + i) % len(wj.COMBO_CONNECT)], c)
    return title, txt + '.'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--year', type=int, default=2026)
    ap.add_argument('--db', default='frigo.db')
    a = ap.parse_args()
    conn = db.openDbConn(a.db)
    res = compute_profiles(conn, a.year)
    print('{:<12}{:>5}  {:<42}{:>5}  {}'.format('player', 'games', 'profile', 'compat', 'scores (' + ' '.join(k[:4] for k in PROFILES + ['fading']) + ')'))
    for p, r in sorted(res.items(), key=lambda x: -x[1]['games']):
        sc = r['scores']
        print('{:<12}{:>5}  {:<42}{:>4.0f}%  {}{}'.format(
            p, r['games'], r['title'] or '-', r['compat'], ' '.join('{:>3.0f}'.format(sc[k]) for k in PROFILES + ['fading']),
            '  + GUNK FRAME (miss {:.0f}%, p_holm={:.3f})'.format(r['detail']['gunk_pct'], r['detail']['gunk_p_holm'])
            if r['scores']['gunk_misser'] else ''))
        print('    ' + (r['comment'] or ''))
    print()
    for p, r in sorted(res.items(), key=lambda x: -x[1]['games']):
        print(p, {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r['detail'].items()})


if __name__ == '__main__':
    main()
