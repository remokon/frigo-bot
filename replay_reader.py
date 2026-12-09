import re
import requests

REPLAY_TIMEOUT_SECONDS = 15


def get_clean_mon_name(mon_name):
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


def elab_sd_replay(link_replay):
    response = requests.get(link_replay + ".json", timeout=REPLAY_TIMEOUT_SECONDS)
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
    link = REPLAY_BASE_URL + id_match.group(1) if id_match else None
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

        if log_i.startswith('|win|'):
            winner = log_i.split('|')[2]

    for k, p in players.items():
        if p.get('collo') == winner:
            winner_id = k

    # il pokewinner e' il wincon del vincitore, cioe' l'ultimo animale che ha mandato in campo
    pokewinner = players[winner_id]['ultimo_in_campo']

    num_turns = get_num_turns(log_rows)
    start_time, end_time = get_first_last_timestamps(log_rows)

    return players, winner, pokewinner, num_turns, start_time, end_time



