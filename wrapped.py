"""Frigo Wrapped: per-player yearly recap as a single self-contained, password
protected HTML file (see wrapped_template.html).

Crypto (no dependencies, mirrored in pure JS in the template so it works on
file:// in any mobile browser): K = iterated SHA-256 of (salt, password); entry id,
keystream key and MAC key are derived from K. Payload is XOR-ed with a SHA-256
counter keystream and authenticated with a SHA-256 MAC.

CLI: uv run python wrapped.py --year 2026 --out wrapped.html
"""
import random
import argparse
import base64
import hashlib
import json
import math
import os
import re
import secrets
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import db
import wrapped_joks as wj
import wrapped_profiles

KDF_ITER = 60000
EXCLUDED_PLAYERS = {'bot'}
TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wrapped_template.html')
FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'font.otf')

# Same constants as worker.edginessRanking (kept in sync via import)
import worker
EDGY_CESSO_BONUS = worker.EDGY_CESSO_BONUS
EDGY_RARE_BASE = worker.EDGY_RARE_BASE
EDGY_POPULAR_PENALTY_MAX = worker.EDGY_POPULAR_PENALTY_MAX


# ---------------------------------------------------------------- crypto

def _sha(b):
    return hashlib.sha256(b).digest()


def derive_key(password, salt):
    pw = password.encode('utf-8')
    k = _sha(salt + pw)
    for _ in range(KDF_ITER - 1):
        k = _sha(k + pw)
    return k


def encrypt_payload(password, salt, obj):
    k = derive_key(password, salt)
    kid = _sha(k + b'id').hex()[:16]
    kenc = _sha(k + b'enc')
    kmac = _sha(k + b'mac')
    pt = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ks = b''.join(_sha(kenc + j.to_bytes(4, 'big')) for j in range(len(pt) // 32 + 1))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    return {'id': kid, 'ct': base64.b64encode(ct).decode(), 'mac': _sha(kmac + ct).hex()}


# ---------------------------------------------------------------- passwords

def load_passwords(path, players, mons):
    '''Persistent {salt, passwords:{player:pw}}; new players get a new password.'''
    data = {}
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
    data.setdefault('salt', secrets.token_hex(16))
    pws = data.setdefault('passwords', {})
    names = sorted({re.sub(r'[^a-z0-9]', '', m.lower()) for m in mons if m})
    names = [n for n in names if 3 <= len(n) <= 14 and n[0].isalpha()] or ['frigo']
    used = set(pws.values())
    for p in players:
        if p in pws:
            continue
        while True:
            number = '{:02d}'.format(secrets.randbelow(100))
            mon = secrets.choice(names)
            pw = '{}{}'.format(mon, number) if secrets.randbelow(2) else '{}{}'.format(number, mon)
            if pw not in used:
                break
        pws[p] = pw
        used.add(pw)
    with open(path, 'w') as f:
        json.dump(data, f, indent=1)
    return data['salt'], pws


# ---------------------------------------------------------------- data

def _parse_date(s):
    try:
        d, m, y = s.split('/')
        return date(2000 + int(y), int(m), int(d))
    except Exception:
        return None


def load_year(conn, year):
    cur = conn.execute("SELECT progr, data, player1, player2, player3, player4, winner, pokewinner, "
                       "replay_link, turns, start_time, end_time FROM frigos ORDER BY progr")
    keys = ['progr', 'data', 'p1', 'p2', 'p3', 'p4', 'winner', 'pokewinner', 'link', 'turns', 'start', 'end']
    allf, yf = [], []
    for r in cur.fetchall():
        f = dict(zip(keys, r))
        f['date'] = _parse_date(f['data'])
        f['players'] = [p for p in (f['p1'], f['p2'], f['p3'], f['p4']) if p]
        allf.append(f)
        if f['date'] and f['date'].year == year:
            yf.append(f)
    return allf, yf


def _zscore(vals):
    n = len(vals)
    m = sum(vals) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / n)
    return [(v - m) / sd if sd > 1e-9 else 0.0 for v in vals]


def _rank(d, p):
    '''1-based rank of p in dict d, descending.'''
    return 1 + sum(1 for q, v in d.items() if v > d[p])


# key, weight, fmt, phrase if both high, phrase if both low, phrase if both near the middle
FEATURES = [
    ('games', 4.0, lambda v: '{:.0f} frigo'.format(v),
     'play a similar amount of frigo', 'barely touch the frigo', 'play a perfectly average amount of frigo'),
    ('per_week', 1.0, lambda v: '{:.1f}/week'.format(v),
     'show up every single week', 'show up whenever you feel like it', 'show up at a normal rhythm'),
    ('winrate', 1.5, lambda v: '{:.0f}% wins'.format(v * 100),
     'win way more than your share', 'lose way more than your share', 'win about as often as you lose'),
    ('chinotto', 4.0, lambda v: '{:.1f} chinotto'.format(v),
     'pick cursed, edgy wincons', 'play it safe with your wincons', 'have a moderate chinotto energy'),
    ('sverg', 1.0, lambda v: '{:.0f} sverginate'.format(v),
     'deflower Pokémon like it is a job', 'leave Pokémon virginity untouched', 'deflower Pokémon at a similar pace'),
    ('weekend', 0.8, lambda v: '{:.0f}% on weekends'.format(v * 100),
     'are weekend warriors', 'are strictly weekday players', 'split weekdays and weekends the same way'),
    ('diversity', 5.0, lambda v: '{:.0f}% unique wincons'.format(v * 100),
     'pick a huge variety of wincons', 'pick the same wincons over and over', 'pick a similar variety of wincons'),
]


def build_stats(conn, year):
    allf, yf = load_year(conn, year)
    previous_stats = None
    previous_meta = None
    if any(f['date'] and f['date'].year == year - 1 for f in allf):
        previous_stats, previous_meta = _build_year_stats(conn, allf, year - 1)
    stats, meta = _build_year_stats(conn, allf, year)
    if meta is not None:
        meta['global_ranking'] = _global_ranking_comparison(allf, date(year - 1, 12, 31))
    if previous_stats is not None:
        for player, current in stats.items():
            prev = previous_stats.get(player)
            current['previous_year'] = _comparison_metrics(current, prev) if prev else None
    else:
        for current in stats.values():
            current['previous_year'] = None
    return stats, meta


def _global_ranking(frigos):
    '''{player: (rank, wins, games)}: wins desc, games asc (same order as db.getPlayerLeaderboard).'''
    games, wins = Counter(), Counter()
    for f in frigos:
        for p in f['players']:
            if p not in EXCLUDED_PLAYERS:
                games[p] += 1
        if f['winner'] and f['winner'] not in EXCLUDED_PLAYERS:
            wins[f['winner']] += 1
    order = sorted(games, key=lambda p: (-wins[p], games[p], p))
    return {p: (i + 1, wins[p], games[p]) for i, p in enumerate(order)}


def _global_ranking_comparison(allf, cutoff):
    '''All-time global ranking at the end of the previous year vs now.'''
    then = _global_ranking([f for f in allf if f['date'] and f['date'] <= cutoff])
    now = _global_ranking(allf)
    rows = [dict(name=p, now=r, wins=w, then=then[p][0] if p in then else None,
                 wins_then=then[p][1] if p in then else 0)
            for p, (r, w, _) in now.items()]
    rows.sort(key=lambda x: x['now'])
    return dict(date=cutoff.year, rows=rows)


def _build_year_stats(conn, allf, year):
    yf = [f for f in allf if f['date'] and f['date'].year == year]
    if not yf:
        return {}, None
    all_players = [p for p in db.getAllPlayers(conn) if p not in EXCLUDED_PLAYERS]
    yprogr = {f['progr'] for f in yf}
    fby = {f['progr']: f for f in allf}

    # durations with mean imputation
    durs = [f['end'] - f['start'] for f in yf if f['start'] and f['end'] and f['end'] > f['start']]
    if not durs:
        durs = [e - s for s, e in conn.execute("SELECT start_time,end_time FROM frigos WHERE start_time IS NOT NULL AND end_time>start_time")]
    mean_dur = sum(durs) / len(durs) if durs else 900
    for f in yf:
        ok = f['start'] and f['end'] and f['end'] > f['start']
        f['dur'] = (f['end'] - f['start']) if ok else mean_dur
        f['dur_imputed'] = not ok

    # first wins & thefts (whole history, events filtered to year)
    owner, thief_of = {}, {}
    first_win_progr = {}
    for f in allf:
        m, w = f['pokewinner'], f['winner']
        if not m or not w:
            continue
        if m not in owner:
            owner[m] = w
            first_win_progr[m] = f['progr']
        elif m not in thief_of and w != owner[m]:
            thief_of[m] = (w, f['progr'])
    # unicum = mon whose only winner so far... definition as in db.getStolenUnicums*

    # spawns / wincons in year
    spawns = defaultdict(list)
    for frigo, player, spawn, wc in conn.execute("SELECT frigo, player, spawn, winconato FROM spawns"):
        if frigo in yprogr:
            spawns[player].append((frigo, spawn, wc))
    pop = {mon: (c * dp) for mon, c, dp in db.getWinconPopularityForAllMons(conn)}
    max_pop = max(pop.values()) if pop else 0

    first = min(f['date'] for f in yf)
    last = max(f['date'] for f in yf)
    start_monday = first - timedelta(days=first.weekday())
    nweeks = (last - start_monday).days // 7 + 1
    # a week may start in December of the previous year: display it as Jan 1
    week_labels = [max(start_monday + timedelta(days=7 * i), date(year, 1, 1)).strftime('%d %b') for i in range(nweeks)]

    stats = {}
    for p in all_players:
        mine = [f for f in yf if p in f['players']]
        if not mine:
            continue
        games = len(mine)
        wins = sum(1 for f in mine if f['winner'] == p)
        minutes = sum(f['dur'] for f in mine) / 60.0
        weekly = [0] * nweeks
        for f in mine:
            weekly[(f['date'] - start_monday).days // 7] += 1
        zero_weeks = sum(1 for c in weekly if c == 0)
        days = sorted({f['date'] for f in mine})
        bounds = [first] + days + [last]
        gaps = [((b - a).days, a, b) for a, b in zip(bounds, bounds[1:])]
        gap_days, gap_a, gap_b = max(gaps)
        # wincons
        wc_all = Counter()
        wc_fail = Counter()
        wc_win = Counter()
        cesso_tries = 0
        pop_score = 0.0
        for frigo, spawn, wc in spawns[p]:
            if not wc:
                continue
            wc_all[spawn] += 1
            if fby[frigo]['winner'] == p:
                wc_win[spawn] += 1
            else:
                wc_fail[spawn] += 1
            if first_win_progr.get(spawn, 10 ** 9) >= frigo:
                cesso_tries += 1
            else:
                pn = pop.get(spawn, 0) / max_pop if max_pop else 0
                pop_score += EDGY_RARE_BASE - EDGY_POPULAR_PENALTY_MAX * pn
        chinotto = (cesso_tries * EDGY_CESSO_BONUS + pop_score) / games * 10
        wincons = sum(wc_all.values())
        sverg = [(f['progr'], f) for f in yf if f['winner'] == p and first_win_progr.get(f['pokewinner']) == f['progr']]
        lost = [(m, w, pr) for m, (w, pr) in thief_of.items() if owner[m] == p and pr in yprogr]
        thefts = [(m, owner[m], pr) for m, (w, pr) in thief_of.items() if w == p and pr in yprogr]
        ts = [f['start'] for f in mine if f['start']]
        night = sum(1 for t in ts if datetime.fromtimestamp(t).hour < 6) / len(ts) if ts else 0
        weekend = sum(1 for f in mine if f['date'].weekday() >= 5) / games
        turns = [f['turns'] for f in mine if f['turns']]
        # head to head
        beaten_by = Counter(f['winner'] for f in mine if f['winner'] != p and f['winner'])
        beat = Counter(o for f in mine if f['winner'] == p for o in f['players'] if o != p)
        stats[p] = dict(
            games=games, wins=wins, minutes=minutes, imputed=sum(1 for f in mine if f['dur_imputed']),
            weekly=weekly, zero_weeks=zero_weeks, gap=(gap_days, gap_a, gap_b),
            wc_all=wc_all, wc_fail=wc_fail, wc_win=wc_win, wincons=wincons, chinotto=chinotto,
            cesso_tries=cesso_tries, sverg=sverg, lost=lost, thefts=thefts,
            beaten_by=beaten_by, beat=beat, first_game=days[0], last_game=days[-1],
            feats=dict(
                games=games, per_week=games / nweeks, regularity=1 - zero_weeks / nweeks,
                winrate=wins / games, marv=wins * math.log(games + 1) / games if games else 0,
                chinotto=chinotto, distinct_wincon=len(wc_all), wincon_rate=wincons / games,
                cesso_rate=cesso_tries / games, fail_rate=(sum(wc_fail.values()) / wincons) if wincons else 0,
                sverg=len(sverg), thefts=len(thefts), lost=len(lost), avg_min=minutes / games,
                avg_turns=sum(turns) / len(turns) if turns else 0, night=night, weekend=weekend,
                diversity=len(wc_all) / wincons if wincons else 0,
            ),
        )
    meta = dict(start_monday=start_monday, year=year, nweeks=nweeks, labels=week_labels, total_frigos=len(yf),
                first=first, last=last, mean_dur_min=mean_dur / 60.0)
    return stats, meta


def _comparison_metrics(current, previous):
    """Values compared between years. Duration and chinotto are per-player totals."""
    prev = previous or dict(games=0, minutes=0, wins=0, wincons=0, wc_all={})
    return dict(
        games=(current['games'], prev['games']),
        minutes=(current['minutes'], prev['minutes']),
        chinotto=(current['chinotto'], prev['chinotto']),
        winrate=(current['wins'] / current['games'], prev['wins'] / prev['games'] if prev['games'] else 0),
        uniqueness=(len(current['wc_all']) / current['wincons'] if current['wincons'] else 0,
                    len(prev['wc_all']) / prev['wincons'] if prev['wincons'] else 0),
    )


def soulmates(stats):
    names = sorted(stats)
    raw = {key: [stats[p]['feats'][key] for p in names] for key, *_ in FEATURES}
    zs = {key: _zscore(raw[key]) for key in raw}
    cols = [[z * f[1] for z in zs[f[0]]] for f in FEATURES]
    vec = {p: [c[i] for c in cols] for i, p in enumerate(names)}

    def cos(a, b):
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(x * x for x in b))
        return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0

    def components(p, q):
        """Features contributing most to the similarity, with wording based on where both really sit."""
        ip, iq = names.index(p), names.index(q)
        cand = []
        for key, w, fmt, hi, lo, mid in FEATURES:
            zp, zq = zs[key][ip], zs[key][iq]
            close = abs(zp - zq) < 0.75
            if not close:
                continue
            avg = (zp + zq) / 2
            if avg >= 0.6:
                text, strength = hi, avg
            elif avg <= -0.6:
                text, strength = lo, -avg
            elif abs(zp) < 0.6 and abs(zq) < 0.6:
                text, strength = mid, 0.3
            else:
                continue
            cand.append((w * strength * (1 - abs(zp - zq) / 0.75), text, fmt(stats[p]['feats'][key]), fmt(stats[q]['feats'][key])))
        cand.sort(reverse=True)
        return [dict(text=t, you=a, them=b) for _, t, a, b in cand[:4]]

    def dist(a, b):
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))

    # Cosine only compares direction and ignores magnitude (7 vs 149 games can still look alike), and
    # (cos+1)/2 piles everything into 60-95%. Use the weighted euclidean distance instead, scaled by the
    # median pairwise distance: a typical pair lands at 50%, near twins approach 100%, distant pairs near 0%.
    # Species component: share of each winconed species over the player's total wincons. Hellinger
    # distance between the two share distributions (0 = identical, 1 = no species in common), so players
    # who wincon the same species in similar proportions are close even if e.g. winrate differs a bit.
    shares = {}
    for p in names:
        tot = sum(stats[p]['wc_all'].values())
        shares[p] = {m: n / tot for m, n in stats[p]['wc_all'].items()} if tot else {}

    def sp_dist(a, b):
        sa, sb = shares[a], shares[b]
        if not sa or not sb:
            return 1.0
        bc = sum(math.sqrt(sa[m] * sb[m]) for m in sa if m in sb)
        return math.sqrt(max(0.0, 1 - bc))

    def median_pair(f):
        v = sorted(f(a, b) for i, a in enumerate(names) for b in names[i + 1:])
        return (v[len(v) // 2] if v else 1) or 1

    d_ref = median_pair(lambda a, b: dist(vec[a], vec[b]))
    sp_ref = median_pair(sp_dist)
    SPECIES_WEIGHT = 0.5  # share of the total (squared, normalized) distance coming from species overlap

    def sim(a, b):
        d2 = (1 - SPECIES_WEIGHT) * (dist(vec[a], vec[b]) / d_ref) ** 2 + SPECIES_WEIGHT * (sp_dist(a, b) / sp_ref) ** 2
        return math.exp(-math.log(2) * d2)

    def species_component(p, q):
        sp, sq = shares[p], shares[q]
        common = sorted(((min(sp[m], sq[m]), m) for m in sp if m in sq), reverse=True)
        if not common or common[0][0] < 0.08:
            return None
        w, m = common[0]
        return dict(text='wincon {} a lot'.format(m), you='{:.0f}%'.format(sp[m] * 100), them='{:.0f}%'.format(sq[m] * 100))

    out = {}
    for p in names:
        sims = sorted(((sim(p, q), q) for q in names if q != p), reverse=True)
        if not sims:
            out[p] = None
            continue
        s, q = sims[0]
        out[p] = dict(name=q, match=round(s * 100),
                      shared=([c for c in [species_component(p, q)] if c] + components(p, q))[:4],
                      anti=sims[-1][1], anti_match=round(sims[-1][0] * 100))
    return out


# ---------------------------------------------------------------- payloads

# Species whose real name contains a hyphen: Showdown drops it in the sprite filename (porygon-z -> porygonz)
_HYPHEN_BASES = ('porygon-z', 'ho-oh', 'jangmo-o', 'hakamo-o', 'kommo-o', 'wo-chien', 'chien-pao', 'ting-lu', 'chi-yu')
# Showdown has no gen9 static folder: its modern-style sprites live in 'dex' (gen5 = classic pixel sprites)
SPRITE_SETS = {'gen5': 'gen5', 'gen9': 'home'}
SPRITE_URL = 'https://play.pokemonshowdown.com/sprites/{}/{{}}.png'.format(SPRITE_SETS['gen5'])


def sprite_slug(name):
    '''Nome del file sprite di Showdown: id senza simboli, trattino solo prima della forma
    (Porygon-Z -> porygonz, Charizard-Mega-X -> charizard-megax).'''
    n = name.lower().replace(' ', '')
    base, rest = None, ''
    for b in _HYPHEN_BASES:
        if n == b or n.startswith(b + '-'):
            base, rest = b, n[len(b):].strip('-')
            break
    if base is None:
        base, _, rest = n.partition('-')
    clean = lambda x: re.sub(r'[^a-z0-9]', '', x)
    return clean(base) + ('-' + clean(rest) if clean(rest) else '')


def check_sprites(slugs):
    '''Ritorna {slug: ok} verificando con una richiesta HEAD che lo sprite esista.'''
    import requests
    res = {}
    for slug in sorted(set(slugs)):
        try:
            res[slug] = requests.head(SPRITE_URL.format(slug), timeout=15).status_code == 200
        except Exception:
            res[slug] = False
    return res


def sprite_data_uri(slug):
    '''Scarica lo sprite e lo incorpora come data URI (cosi' l'export PNG non dipende dal CORS).'''
    import requests
    url = SPRITE_URL.format(slug)
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        return 'data:image/png;base64,' + base64.b64encode(r.content).decode('ascii')
    except Exception:
        return url


def _top(counter, n=5, prefer=()):
    # ties: prefer items in `prefer` (e.g. mons the player sverginated), then alphabetical
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0] not in prefer, kv[0]))[:n]


def _ranking_joke(rows, p, seed):
    me = next((r for r in rows if r['name'] == p), None)
    if not me or me['then'] is None:
        return 'New entry in the global ranking. Welcome to the bottom, make yourself at home.'
    d = me['then'] - me['now']
    if d > 0:
        return 'Up {} {} since the end of {}. Somebody had to.'.format(d, 'place' if d == 1 else 'places', 'last year')
    if d < 0:
        return 'Down {} {} since the end of last year. Gravity works.'.format(-d, 'place' if d == -1 else 'places')
    return 'Exactly where you were. Stability, or stagnation. You choose.'


def _failed_joke(s, top_fail, seed):
    """Base joke, plus a callout for the biggest 0-win wincon (0/3+ for low-volume players, 0/5+ otherwise)."""
    base = wj.pick(wj.FAIL_NONE if not top_fail else wj.FAIL_MANY if top_fail[0][1] >= 4 else wj.FAIL_INTRO, seed + 'f')
    thr = 3 if s['wincons'] < 30 else 5
    zeros = [(s['wc_all'][m], m) for m in s['wc_all'] if s['wc_win'].get(m, 0) == 0 and s['wc_all'][m] >= thr]
    if not zeros:
        return base
    n, m = max(zeros)
    pool = wj.FAIL_ZERO_BIG if n >= 6 else wj.FAIL_ZERO
    return wj.pick(pool, seed + 'fz').format(mon=m, n=n) + ' ' + base


TIME_UNITS = [
    ('a gym session', 1.5),
    ('Milano-Napoli by train', 4 + 40/60),
    ('a working day', 8),
    ('watching all Lord of the Rings movies (extended)', 11 + 23 / 60),
    ('completing Pokémon Red/Blue', 26),
    ('non-stop reading The Brothers Karamazov', 40),
    ('walking from Firenze to Genoa non-stop', 53),
    ('watching the whole JoJo anime (arcs 1~7)', 80),
    ('100%-ing Breath of the Wild', 194)
]


def _profile_payload(r, seed):
    '''Frigante-profile frame (+ optional extra Gunk Shot frame). None if no profile.'''
    if not r or not r['profiles']:
        return None
    sc = r['scores']
    out = dict(title=r['title'], comment=r['comment'], compat=round(r['compat']),
               kinds=r['profiles'], gunk=None)
    if r['gunk_frame'] and sc['gunk_misser'] > 0:
        d = r['detail']
        out['gunk'] = dict(miss_pct=round(d['gunk_pct'], 1), uses=d['gunk_uses'], miss=d['gunk_miss'],
                           field_pct=round(d['gunk_field_pct'], 1), p=round(d['gunk_p_holm'], 4),
                           joke=wj.pick(wj.GUNK_MISSER, seed + 'gm'))
    return out


def build_payload(p, stats, meta, soul, profiles=None, pic=None):
    s = stats[p]
    year = meta['year']
    seed = '{}{}'.format(p, year)
    games_all = {q: v['games'] for q, v in stats.items()}
    rank_games = _rank(games_all, p)
    n = len(stats)
    share = s['games'] / meta['total_frigos']
    gvals = sorted(games_all.values())
    q75 = gvals[int(0.75 * (n - 1))]
    q25 = gvals[int(0.25 * (n - 1))]
    gap_days, ga, gb = s['gap']
    ghost = gap_days >= 30 or s['zero_weeks'] / meta['nweeks'] > 0.4
    if s['games'] >= q75 and n > 3:
        kind, joke = 'grinder', wj.pick(wj.GRINDER, seed + 'g')
    elif ghost:
        kind, joke = 'ghost', wj.pick(wj.GHOST, seed + 'h')
    elif s['games'] <= q25 and n > 3:
        kind, joke = 'casual', wj.pick(wj.CASUAL, seed + 'c')
    else:
        kind, joke = 'regular', wj.pick(wj.REGULAR, seed + 'r')
    wk = s['weekly']
    best = max(range(len(wk)), key=lambda i: wk[i])
    sm = meta['start_monday']
    gi0 = max(0, (ga + timedelta(days=1) - sm).days // 7)
    gi1 = min(len(wk) - 1, (gb - timedelta(days=1) - sm).days // 7)

    distinct = len(s['wc_all'])
    all_distinct = [len(v['wc_all']) for v in stats.values()]
    wc_joke = wj.pick(wj.WINCON_MANY if distinct >= sorted(all_distinct)[int(0.75 * (n - 1))] and distinct > 3
                      else wj.WINCON_FEW if distinct <= sorted(all_distinct)[int(0.25 * (n - 1))]
                      else wj.WINCON_MID, seed + 'w')
    top_wc = [[m, c, s['wc_win'].get(m, 0)] for m, c in _top(s['wc_all'], prefer={f['pokewinner'] for _, f in s['sverg']})]
    top_fail = [[m, c, s['wc_all'][m]] for m, c in _top(Counter({m: c for m, c in s['wc_fail'].items() if s['wc_win'].get(m, 0) == 0}))]

    sv = sorted(s['sverg'], key=lambda x: x[0])
    def sv_item(f):
        return dict(mon=f['pokewinner'], date=f['date'].strftime('%d %b'), frigo=f['progr'], link=f['link'])
    if sv:
        sv_counts = sorted(len(v['sverg']) for v in stats.values())
        sv_joke = wj.pick(wj.SVERG_ONE if len(sv) == 1
                          else wj.SVERG_TOP if len(sv) >= sv_counts[int(0.85 * (n - 1))] and len(sv) > 2
                          else wj.SVERG_FEW if len(sv) <= 7 else wj.SVERG_MANY, seed + 's')
        sverg = dict(count=len(sv), first=sv_item(sv[0][1]), last=sv_item(sv[-1][1]), joke=sv_joke)
    else:
        sverg = dict(count=0, first=None, last=None, joke=wj.pick(wj.SVERG_NONE, seed + 's'))

    ch = {q: v['chinotto'] for q, v in stats.items()}
    chv = sorted(ch.values())
    ch_joke = wj.pick(wj.CHINOTTO_HIGH if s['chinotto'] >= chv[int(0.75 * (n - 1))]
                      else wj.CHINOTTO_LOW if s['chinotto'] <= chv[int(0.25 * (n - 1))]
                      else wj.CHINOTTO_MID, seed + 'ch')

    hours = s['minutes'] / 60
    ok_units = [u for u in TIME_UNITS if hours >= u[1]]
    k = min(len(ok_units), random.Random(seed + 'tu').choice([2, 3]))
    chosen = [ok_units[-1]] + random.Random(seed + 'tv').sample(ok_units[:-1], k - 1) if ok_units else []
    chosen.sort(key=lambda u: u[1], reverse=True)
    time_units = [[u[0], round(hours / u[1], 1)] for u in chosen]
    wr = s['wins'] / s['games']
    wrs = {q: v['wins'] / v['games'] for q, v in stats.items()}
    sm = soul[p]
    nem = s['beaten_by'].most_common(1)
    vic = s['beat'].most_common(1)
    previous_year = s.get('previous_year')
    if previous_year is not None:
        comparisons = {key: dict(current=round(cur, 4), previous=round(prev, 4),
                                 pct=None if prev == 0 else round((cur - prev) / abs(prev) * 100, 1),
                                 delta=round(cur - prev, 4))
                      for key, (cur, prev) in previous_year.items()}
    else:
        comparisons = None
    return dict(
        player=p, year=year, previous_year=comparisons,
        games=dict(n=s['games'], hours=round(s['minutes'] / 60, 1),
                   imputed=s['imputed'], rank=rank_games, of=n, share=round(share * 100, 1),
                   wins=s['wins'], winrate=round(wr * 100, 1), wr_rank=_rank(wrs, p),
                   wr_joke=wj.pick(wj.WINRATE_HIGH, seed + 'wh') if _rank(wrs, p) <= max(1, n // 4)
                   else wj.pick(wj.WINRATE_LOW, seed + 'wl') if wr < 0.225
                   else wj.pick(wj.WINRATE_MID, seed + 'wm'),
                   mean_min=round(meta['mean_dur_min'], 1), time_units=time_units),
        ranking=dict(date=meta['global_ranking']['date'], rows=meta['global_ranking']['rows'], you=p,
                     joke=_ranking_joke(meta['global_ranking']['rows'], p, seed)),
        weekly=dict(counts=wk, labels=meta['labels'], kind=kind, joke=joke, zero_weeks=s['zero_weeks'],
                    nweeks=meta['nweeks'], gap_days=gap_days, gap_from=ga.strftime('%d %b'), gap_to=gb.strftime('%d %b'),
                    best_idx=best, gap_i0=gi0, gap_i1=gi1,
                    best_n=wk[best], best_label=meta['labels'][best],
                    first=s['first_game'].strftime('%d %b'), last=s['last_game'].strftime('%d %b')),
        wincon=dict(distinct=distinct, total=s['wincons'], top=top_wc, sprite=sprite_slug(top_wc[0][0]) if top_wc else None, joke=wc_joke),
        failed=dict(top=top_fail, joke=_failed_joke(s, top_fail, seed)),
        sverg=sverg,
        chinotto=dict(score=round(s['chinotto'], 1), rank=_rank(ch, p), of=n, cessi=s['cesso_tries'], joke=ch_joke),
        pic=pic,
        profile=_profile_payload(profiles.get(p), seed) if profiles else None,
        soulmate=dict(name=sm['name'], match=sm['match'], shared=sm['shared'], anti=sm['anti'],
                      anti_match=sm['anti_match'], joke=wj.pick(wj.SOULMATE_HIGH if sm['match'] >= 70 else wj.SOULMATE_MID if sm['match'] >= 45
                                   else wj.SOULMATE_LOW, seed + 'sm'),
                      nemesis=nem[0][0] if nem else None, nemesis_n=nem[0][1] if nem else 0,
                      victim=vic[0][0] if vic else None, victim_n=vic[0][1] if vic else 0) if sm else None,
    )


PICS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'tg_pics')
HANDLES_CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tg_handles.csv')


def fetch_tg_pic(player, handle):
    '''Foto profilo Telegram (data URI jpeg 256px) letta dalla pagina pubblica
    t.me/<handle> (og:image). Cache su disco in resources/tg_pics. None se manca.'''
    import io
    import requests
    if not handle:
        return None
    os.makedirs(PICS_DIR, exist_ok=True)
    path = os.path.join(PICS_DIR, player + '.jpg')
    if not os.path.exists(path):
        try:
            html = requests.get('https://t.me/' + handle.lstrip('@'), timeout=15).text
            m = re.search(r'<meta property="og:image" content="([^"]+)"', html)
            if not m or 'telesco.pe' not in m.group(1):
                return None  # nessuna foto (o logo di default di telegram)
            raw = requests.get(m.group(1), timeout=15).content
            from PIL import Image
            im = Image.open(io.BytesIO(raw)).convert('RGB')
            im.thumbnail((256, 256))
            im.save(path, 'JPEG', quality=85)
        except Exception as e:
            print('profile pic {} ({}): {}'.format(player, handle, e))
            return None
    with open(path, 'rb') as f:
        return 'data:image/jpeg;base64,' + base64.b64encode(f.read()).decode('ascii')


def generate(db_path, year, out_path, pw_path=None, sprite_gen='gen5', site_dir=None):
    global SPRITE_URL
    SPRITE_URL = 'https://play.pokemonshowdown.com/sprites/{}/{{}}.png'.format(SPRITE_SETS[sprite_gen])
    conn = db.openDbConn(db_path)
    if os.path.exists(HANDLES_CSV):
        db.syncTgHandles(conn, HANDLES_CSV)
    handles = db.getTgHandles(conn)
    stats, meta = build_stats(conn, year)
    soul = soulmates(stats)
    profiles = wrapped_profiles.compute_profiles(conn, year, stats, meta)
    mons = db.getAllMons(conn)
    db.closeDbConn(conn)
    pw_path = pw_path or os.path.join(os.path.dirname(os.path.abspath(db_path)), 'wrapped_passwords.json')
    salt, pws = load_passwords(pw_path, sorted(stats), mons)
    payloads = {p: build_payload(p, stats, meta, soul, profiles, fetch_tg_pic(p, handles.get(p))) for p in sorted(stats)}
    ok = check_sprites(pl['wincon']['sprite'] for pl in payloads.values() if pl['wincon']['sprite'])
    for p, pl in payloads.items():
        sl = pl['wincon']['sprite']
        if sl and not ok[sl]:
            print('SPRITE NOT FOUND: {} (top wincon {}) -> {}'.format(p, pl['wincon']['top'][0][0], SPRITE_URL.format(sl)))
            pl['wincon']['sprite'] = None
        elif sl:
            pl['wincon']['sprite'] = sprite_data_uri(sl)
    entries = [encrypt_payload(pws[p], bytes.fromhex(salt), payloads[p]) for p in sorted(stats)]
    with open(TEMPLATE_PATH, encoding='utf-8') as f:
        html = f.read()
    with open(FONT_PATH, 'rb') as f:
        font_data = base64.b64encode(f.read()).decode('ascii')
    html = html.replace('__FONT_DATA__', font_data)
    if site_dir:
        # static site: shell without data + one encrypted file per player (named by key-derived id)
        d = os.path.join(site_dir, 'd')
        os.makedirs(d, exist_ok=True)
        for old in os.listdir(d):
            os.remove(os.path.join(d, old))
        for e in entries:
            with open(os.path.join(d, e['id'] + '.json'), 'w') as f:
                json.dump({'ct': e['ct'], 'mac': e['mac']}, f)
        shell = html.replace('__DATA__', json.dumps(dict(salt=salt, iter=KDF_ITER, year=year, tgOnly=True)))
        with open(os.path.join(site_dir, 'index.html'), 'w', encoding='utf-8') as f:
            f.write(shell)
        open(os.path.join(site_dir, '.nojekyll'), 'w').close()
    else:
        html = html.replace('__DATA__', json.dumps(dict(salt=salt, iter=KDF_ITER, year=year, entries=entries)))
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(html)
    return {p: pws[p] for p in sorted(stats)}


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--year', type=int, default=date.today().year)
    ap.add_argument('--out', default='wrapped.html')
    ap.add_argument('--db', default=os.environ.get('DB_PATH', 'frigo.db'))
    ap.add_argument('--sprites', choices=sorted(SPRITE_SETS), default='gen5', help='Showdown sprite set for partner pokemon')
    ap.add_argument('--site-dir', help='write a GitHub Pages site (index.html + d/*.json) here instead of a single html')
    a = ap.parse_args()
    for player, pw in generate(a.db, a.year, a.out, sprite_gen=a.sprites, site_dir=a.site_dir).items():
        print('{:<16}{}'.format(player, pw))
