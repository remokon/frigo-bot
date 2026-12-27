import os
import re
import requests

REPLAY_TIMEOUT_SECONDS = 15


MEGA_RE = re.compile(r'-Mega(?:-[XYZ])?$')


def _seat_nick(row):
    '''Da "|switch|p3b: Nick|..." a ('p3', 'Nick').'''
    ident = row.split('|')[2]
    return ident[:2], ident.split(':', 1)[-1].strip()


def get_clean_mon_name(mon_name):
    mega = MEGA_RE.search(mon_name)
    if mega:  # pulisce la forma cosmetica anche sotto il suffisso -Mega
        return get_clean_mon_name(mon_name[:mega.start()]) + mega.group(0)
    ALT_FORMS = """Busted|Tera|Continental|Unova|Monsoon|Jungle|Marine|Sandstorm|Rainbow-Swirl|Sun|Ruby-Cream|Terastal|Hero|Four|Tundra|Droopy|River|\
    Savanna|Archipelago|Icy Snow|Mint-Cream|Matcha-Cream|Dada|Ocean|Modern|Original|Garden|Summer|Winter|Spring|Fall|Autumn|Ruby-Swirl|Caramel-Swirl|\
Violet|Polar|East|West|Hoenn|Sinnoh|Kalos|Kanto|Hangry|Teal|Combat|Three-Segment|Johto|Lemon-Cream|Salted-Cream|Indigo|Blue|Green|Red|Orange|Yellow|Antique|Elegant|World|\
    Three-Segment|White|Noice|Stretchy|Low-Key|Blue-Striped|Original|Resolute|HighPlains|Masterpiece|Stellar|Savanna|High Plains|Jungle|Marine\
    """
    # formes that look cosmetic (and would match ALT_FORMS below) but are
    # actually distinct Pokemon with their own stats/moves, so they must
    # NOT be collapsed into their base species
    NON_COSMETIC_FORMS = ['Kyurem-White', 'Kyurem-Black']
    other_animals=['Pikachu']
    s = mon_name.rstrip()
    s = re.sub(r'^([a-zA-Z-]+)\(\1-([a-zA-Z-]+)\)$', r'\1-\2', s)
    s = re.sub(r'\((active)\)$', '', s)
    s = re.sub(r'\((par)\)$', '', s)
    s = re.sub(r'\((.*%)\)$', '', s)
    s = re.sub(r'\((.*%\|[a-z]{1,3})\)$', '', s)
    s = re.sub(r'\(fainted\)$', '', s)
    s = s.strip()
    # Normalize Ogerpon forms before generic parenthesis/forme cleanup. Replay
    # logs may spell the base species, mask, or forme in several ways, including
    # nested annotations such as "Ogerpon (Ogerpon-Teal)".
    if re.fullmatch(
            r'ogerpon(?:[- ](?:teal|wellspring|hearthflame|cornerstone)(?:[- ]mask)?'
            r'|\s*\((?:ogerpon[- ]?)?(?:teal|wellspring|hearthflame|cornerstone)'
            r'(?:[- ]mask)?\))?',
            s, flags=re.IGNORECASE):
        return 'Ogerpon'
    match = re.search(r'\(([^)]+)\)', s)
    s = match.group(1) if match else s
    s = s.strip()
    if s not in NON_COSMETIC_FORMS:
        s = re.sub(rf'\-({ALT_FORMS})$', '', s)
    for ot_n in other_animals:
        if ot_n in s:
            return ot_n
    return s


PROTECT_MOVES = {
    'Protect', 'Detect', "King's Shield", 'Spiky Shield', 'Baneful Bunker',
    'Obstruct', 'Silk Trap', 'Burning Bulwark', 'Max Guard',
}
RECOVERY_MOVES = {
    'Recover', 'Roost', 'Slack Off', 'Soft-Boiled', 'Milk Drink', 'Synthesis',
    'Moonlight', 'Morning Sun', 'Shore Up', 'Rest', 'Wish', 'Heal Order',
    'Strength Sap', 'Life Dew', 'Lunar Blessing', 'Jungle Healing',
    'Floral Healing', 'Rapid Spin Heal', 'Purify', 'Swallow', 'Heal Pulse',
}
GUNK_SHOT = 'Gunk Shot'


def empty_move_stats():
    return {'moves': 0, 'protect': 0, 'recovery': 0, 'dmg_hits': 0,
            'crits': 0, 'gunk_uses': 0, 'gunk_miss': 0}


def parse_move_stats(log_rows):
    '''Statistiche sulle mosse cliccate da ogni seat (p1..p4), dal log Showdown.
    - moves: mosse realmente scelte dal giocatore (escluse quelle con [from],
      cioe' richiamate da Sleep Talk/Dancer/lockedmove ecc.)
    - protect / recovery: click su mosse di protezione / recupero
    - dmg_hits / crits: colpi diretti messi a segno (|-damage| senza [from]
      sul bersaglio di un altro seat) e quelli andati a critico (|-crit| e'
      riferito alla vittima, quindi si attribuisce all'ultimo attaccante)
    - gunk_uses / gunk_miss: Gunk Shot usati (una riga move per bersaglio) e
      quelli con [miss]
    Torna {'p1': {...}, ..., 'p4': {...}}.'''
    stats = {pid: empty_move_stats() for pid in ('p1', 'p2', 'p3', 'p4')}
    actor = None
    for row in log_rows:
        if not row.startswith('|'):
            continue
        f = row.rstrip('\r').split('|')
        kind = f[1] if len(f) > 1 else ''
        if kind == 'move' and len(f) > 3:
            actor = f[2][:2]
            if actor not in stats:
                actor = None
                continue
            if any(x.startswith('[from]') for x in f[4:]):
                continue
            st = stats[actor]
            move = f[3]
            st['moves'] += 1
            if move in PROTECT_MOVES:
                st['protect'] += 1
            if move in RECOVERY_MOVES:
                st['recovery'] += 1
            if move == GUNK_SHOT:
                st['gunk_uses'] += 1
                if '[miss]' in f[4:]:
                    st['gunk_miss'] += 1
        elif kind in ('turn', 'upkeep'):
            actor = None
        elif actor and kind == '-damage' and len(f) > 3:
            if not any(x.startswith('[from]') for x in f[4:]) and f[2][:2] != actor:
                stats[actor]['dmg_hits'] += 1
        elif actor and kind == '-crit' and len(f) > 2:
            if f[2][:2] != actor:
                stats[actor]['crits'] += 1
    return stats


HAZARD_MOVES = {'Stealth Rock', 'Spikes', 'Toxic Spikes', 'Sticky Web',
                'Ceaseless Edge', 'Stone Axe'}
HAZARD_SIDESTARTS = {'Stealth Rock', 'Spikes', 'Toxic Spikes', 'Sticky Web',
                     'G-Max Steelsurge'}
# dopo queste mosse/effetti il cambio mon e' una conseguenza, non una scelta
PIVOT_MOVES = {'U-turn', 'Volt Switch', 'Flip Turn', 'Parting Shot', 'Baton Pass',
               'Teleport', 'Shed Tail', 'Chilly Reception'}
FORCED_SWITCH_ITEMS = {'Eject Button', 'Eject Pack'}
SEATS = ('p1', 'p2', 'p3', 'p4')


def parse_event_stats(log_rows):
    """Statistiche di profilo per seat (p1..p4), nella forma {chiave: [n, opp]}
    (opp = opportunita'/denominatore, 0 se non applicabile):
    - moves: mosse scelte (escluse quelle con [from])
    - target_pX (+ target_total come denominatore): mosse con un solo
      avversario colpito. Le AOE che toccano piu' di un avversario ([spread])
      e le mosse hazard non contano. Le chiavi target_pX vanno poi risolte nei
      nomi dei giocatori con resolve_target_keys.
    - switch: cambi volontari (n) su turni in cui il seat aveva almeno un
      altro mon vivo (opp). Esclusi pivot (U-turn ecc.), Eject Button/Pack,
      Emergency Exit/Wimp Out e le sostituzioni dopo un KO.
    - tera_used (n 0/1, opp 1), tera_turn (turno del tera), tera_win (tera
      usato e partita vinta), tera_type:<Tipo>
    - hazard_moves: hazard usate; hazard_set: quelle che hanno piazzato
      davvero qualcosa; hazard_sides: lati avversari colpiti
    - setup_moves: mosse che hanno alzato statistiche all'utilizzatore (opp =
      mosse totali); setup_stages: livelli totali guadagnati"""
    ev = {pid: {} for pid in SEATS}

    def add(pid, key, n=1, opp=0):
        cur = ev[pid].setdefault(key, [0, 0])
        cur[0] += n
        cur[1] += opp

    teamsize = {pid: 6 for pid in SEATS}
    faints = {pid: 0 for pid in SEATS}
    nicks = {}
    tera = set()
    turn = 0
    in_action = False
    actor = None
    move_name = None
    move_boosted = False
    hazard_confirmed = False
    pivot_pending = set()
    winner_nick = None

    def close_move():
        nonlocal move_boosted, hazard_confirmed
        if actor and move_boosted:
            add(actor, 'setup_moves')
        if actor and hazard_confirmed:
            add(actor, 'hazard_set')
        move_boosted = False
        hazard_confirmed = False

    for row in log_rows:
        if not row.startswith('|'):
            continue
        f = row.rstrip('\r').split('|')
        kind = f[1] if len(f) > 1 else ''
        if kind == 'player' and len(f) > 3 and f[3]:
            nicks[f[2]] = f[3]
        elif kind == 'teamsize' and len(f) > 3 and f[2] in teamsize:
            teamsize[f[2]] = int(f[3])
        elif kind == 'win' and len(f) > 2:
            winner_nick = f[2]
        elif kind == 'faint' and len(f) > 2 and f[2][:2] in faints:
            faints[f[2][:2]] += 1
        elif kind == 'turn':
            close_move()
            actor = None
            turn = int(f[2])
            in_action = True
            pivot_pending.clear()
            for pid in SEATS:
                if teamsize[pid] - faints[pid] > 1:
                    add(pid, 'switch', 0, 1)
        elif kind == 'upkeep':
            close_move()
            actor = None
            in_action = False
        elif kind == 'move' and len(f) > 3:
            close_move()
            seat = f[2][:2]
            if seat not in ev or any(x.startswith('[from]') for x in f[4:]):
                actor = None
                continue
            actor, move_name = seat, f[3]
            add(seat, 'moves')
            if move_name in HAZARD_MOVES:
                add(seat, 'hazard_moves')
            if move_name in PIVOT_MOVES:
                pivot_pending.add(seat)
            target = f[4][:2] if len(f) > 4 else ''
            if target in ev and target != seat and move_name not in HAZARD_MOVES:
                opponents = set()
                for x in f[5:]:
                    if x.startswith('[spread]'):
                        opponents |= {t.strip()[:2] for t in x[len('[spread]'):].split(',') if t.strip()}
                opponents.discard(seat)
                if len(opponents) <= 1:
                    add(seat, 'target_' + target)
                    add(seat, 'target_total')
        elif kind == 'switch' and len(f) > 2 and f[2][:2] in ev:
            seat = f[2][:2]
            if seat in pivot_pending:
                pivot_pending.discard(seat)
            elif in_action:
                add(seat, 'switch')
        elif kind == '-terastallize' and len(f) > 3 and f[2][:2] in ev:
            seat = f[2][:2]
            add(seat, 'tera_used', 1, 1)
            add(seat, 'tera_turn', turn)
            add(seat, 'tera_type:' + f[3])
            tera.add(seat)
        elif kind == '-sidestart' and len(f) > 3 and f[3].startswith('move: '):
            if actor and move_name in HAZARD_MOVES and f[3][6:] in HAZARD_SIDESTARTS:
                add(actor, 'hazard_sides')
                hazard_confirmed = True
        elif kind == '-boost' and len(f) > 4 and actor and f[2][:2] == actor:
            if not any(x.startswith('[from]') for x in f[5:]):
                try:
                    amt = int(f[4])
                except ValueError:
                    amt = 0
                if amt > 0:
                    add(actor, 'setup_stages', amt)
                    move_boosted = True
        elif kind == '-setboost' and len(f) > 3 and actor and f[2][:2] == actor:
            if any('Belly Drum' in x for x in f[5:]):
                move_boosted = True
        elif kind == '-enditem' and len(f) > 3 and f[2][:2] in ev and f[3] in FORCED_SWITCH_ITEMS:
            pivot_pending.add(f[2][:2])
        elif kind == '-activate' and len(f) > 3 and f[2][:2] in ev and \
                any(a in f[3] for a in ('Emergency Exit', 'Wimp Out')):
            pivot_pending.add(f[2][:2])
    close_move()

    for seat in SEATS:
        if seat in tera and winner_nick and nicks.get(seat) == winner_nick:
            add(seat, 'tera_win')
        ev[seat].setdefault('tera_used', [0, 1])
        total_moves = ev[seat].setdefault('moves', [0, 0])[0]
        setup = ev[seat].setdefault('setup_moves', [0, 0])
        setup[1] = total_moves
    return ev


def resolve_target_keys(seat_events, seat_names):
    """Sostituisce le chiavi target_pX con target:<nome giocatore>.
    seat_names: {'p1': 'Nome', ...}."""
    out = {}
    for key, val in seat_events.items():
        if key.startswith('target_p'):
            key = 'target:' + seat_names[key[len('target_'):]]
        out[key] = val
    return out


def get_num_turns(log_rows):
    '''Numero totale di turni giocati in una frigo, letto dalle righe |turn|N
    del log Showdown (N e' il numero del turno appena iniziato, quindi l'ultimo
    valore visto e' il totale di turni della partita). Torna 0 se non c'e'
    nessuna riga |turn| nel log.'''
    for log_i in reversed(log_rows):
        if log_i.startswith('|turn|'):
            return int(log_i.split('|', 2)[2])
    return 0

def get_first_last_timestamps(log_rows):
    rows = [row.rstrip("\r\n") for row in log_rows]
    timestamps = []
    turn_one_index = None
    winner_index = None

    for index, row in enumerate(rows):
        if row.startswith("|t:|"):
            timestamps.append((index, int(row.split("|", 2)[2])))
        elif row == "|turn|1" and turn_one_index is None:
            turn_one_index = index
        elif row.startswith("|win|") and winner_index is None:
            winner_index = index

    def closest_timestamp(event_index):
        if event_index is None or not timestamps:
            return None
        return min(
            timestamps,
            key=lambda item: (abs(item[0] - event_index), item[0] > event_index),
        )[1]

    return closest_timestamp(turn_one_index), closest_timestamp(winner_index)


CHAMP_ID_RE = re.compile(r'gen9championsfreeforallrandombattle-\d+(?:-[a-z0-9]+pw)?')


def champ_replay_link(text):
    '''Link canonico (quello salvato e mostrato) del replay Champions citato in
    `text`, qualunque sia l'host usato; None se non c'e'.'''
    match = CHAMP_ID_RE.search(text)
    if not match:
        return None
    base = os.environ.get('CHAMP_REPLAY_PUBLIC_URL') or 'http://129.152.29.129:8000'
    return '{}/replays/{}'.format(base.rstrip('/'), match.group(0))


def _fetch_url(link_replay):
    # il server Champions gira sulla stessa macchina del bot: si scarica da li'
    match = CHAMP_ID_RE.search(link_replay)
    if not match:
        return link_replay + '.json'
    base = os.environ.get('CHAMP_REPLAY_FETCH_URL') or 'http://localhost:8000'
    return '{}/replays/{}.json'.format(base.rstrip('/'), match.group(0))


def elab_sd_replay(link_replay):
    response = requests.get(_fetch_url(link_replay), timeout=REPLAY_TIMEOUT_SECONDS)
    response.raise_for_status()
    data = response.json()
    return parse_replay_log(data['log'])


REPLAY_HTML_LOG_RE = re.compile(
    r'<script[^>]*class="battle-log-data"[^>]*>(.*?)</script>', re.DOTALL)
REPLAY_HTML_ID_RE = re.compile(
    r'<input[^>]*name="replayid"[^>]*value="([^"]+)"')
REPLAY_BASE_URL = 'https://replay.pokemonshowdown.com/'


def read_replay_html(html_text):
    '''Estrae dal sorgente di un replay salvato come .html (pagina Showdown
    "Save replay") il log di battaglia e il link del replay.
    Torna (link_replay, log_text). link_replay e' None se l'id non e' presente.'''
    log_match = REPLAY_HTML_LOG_RE.search(html_text)
    if not log_match:
        raise ValueError('Log di battaglia (battle-log-data) non trovato nell\'HTML')
    id_match = REPLAY_HTML_ID_RE.search(html_text)
    link = None
    if id_match:
        link = champ_replay_link(id_match.group(1)) or REPLAY_BASE_URL + id_match.group(1)
    return link, log_match.group(1)


def elab_sd_replay_html(html_text):
    '''Come elab_sd_replay, ma partendo dal sorgente HTML di un replay salvato.
    Torna (link_replay, parsed) dove parsed e' la tupla di parse_replay_log.'''
    link, log_text = read_replay_html(html_text)
    return link, parse_replay_log(log_text)


def parse_replay_log(log_text):
    players = {'p1': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p2': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p3': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p4': {'collo': None, 'animali': {}, 'ultimo_in_campo': None}
               }

    players = {'p1': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p2': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p3': {'collo': None, 'animali': {}, 'ultimo_in_campo': None},
               'p4': {'collo': None, 'animali': {}, 'ultimo_in_campo': None}
               }

    log_rows = log_text.split('\n')
    # (seat, nickname) -> specie con cui e' in campo, per rinominarla se megaevolve
    species_by_nick = {}
    winner = None
    winner_id = None
    for log_i in log_rows:

        # individuazione collo (gestisce anche la sostituzione di un
        # giocatore a metà partita: |player|p1| svuota il nome quando il
        # giocatore lascia, la riga successiva con un nome nuovo lo sostituisce)
        if log_i.startswith('|player|'):
            pid = log_i.split('|')[2]
            nome = log_i.split('|')[3]
            if nome:
                players[pid]['collo'] = nome

        # individuazione animale (e tracciamento dell'ultimo animale mandato in
        # campo da ogni giocatore, per capire con chi ha tentato il wincon anche
        # in caso di forfeit)
        # Store all encountered species; shiny metadata is independent for each
        # individual species and updated if the same species is switched in again.
        if log_i.startswith('|switch|') or log_i.startswith('|drag|') or log_i.startswith('|replace|'):
            pid = log_i.split('|')[2][:2]
            details = log_i.split('|')[3].split(',')
            animale = get_clean_mon_name(details[0])
            is_shiny = 'shiny' in {detail.strip().lower() for detail in details[1:]}
            players[pid]['animali'][animale] = players[pid]['animali'].get(animale, False) or is_shiny
            players[pid]['ultimo_in_campo'] = animale
            species_by_nick[_seat_nick(log_i)] = animale

        # un Pokemon che megaevolve conta solo come Mega (le mega successive
        # entrate in campo hanno gia' il nome -Mega); se non megaevolve mai
        # resta la forma base
        if log_i.startswith('|detailschange|'):
            pid = log_i.split('|')[2][:2]
            mega = get_clean_mon_name(log_i.split('|')[3].split(',')[0])
            base = species_by_nick.get(_seat_nick(log_i))
            if MEGA_RE.search(mega) and base and base != mega:
                animali = players[pid]['animali']
                animali[mega] = animali.pop(base, False) or animali.get(mega, False)
                if players[pid]['ultimo_in_campo'] == base:
                    players[pid]['ultimo_in_campo'] = mega
                species_by_nick[_seat_nick(log_i)] = mega

        if log_i.startswith('|win|'):
            winner = log_i.split('|')[2]

    for k, p in players.items():
        if p.get('collo') == winner:
            winner_id = k

    # il pokewinner e' il wincon del vincitore, cioe' l'ultimo animale che ha mandato in campo
    pokewinner = players[winner_id]['ultimo_in_campo']

    # statistiche mosse per seat (usate dal wrapped), salvate accanto a 'collo'
    move_stats = parse_move_stats(log_rows)
    for pid, ms in move_stats.items():
        players[pid]['move_stats'] = ms
    event_stats = parse_event_stats(log_rows)
    for pid, es in event_stats.items():
        players[pid]['event_stats'] = es

    num_turns = get_num_turns(log_rows)
    start_time, end_time = get_first_last_timestamps(log_rows)

    return players, winner, pokewinner, num_turns, start_time, end_time



