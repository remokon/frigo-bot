from datetime import datetime, date, timedelta
import calendar
import difflib
import html
import random
import numpy as np
import graph
import db
import joks
import replay_reader
import logics

MAX_RANKING_NAME_WIDTH = 10
MIN_PAST_DURATIONS = 20
NO_FRIGOS = 'Ancora nessuna frigo giocata qui'

EDGY_CESSO_BONUS = 15
# /cessi champions mostra la lista solo quando i cessi sono scesi a questo numero
MAX_CESSI_CHAMP = 190
# set in data/random-battles/champions/sets.json di pokemon-showdown
CHAMP_ROSTER_SIZE = 342
EDGY_RARE_BASE = 6
EDGY_POPULAR_PENALTY_MAX = 12

def _truncate_name_with_dot(name):
    if len(name) > 13:
        return name[:12] + "."
    return name

def _capped_name_width(names):
    return min(max((len(n) for n in names), default=0), MAX_RANKING_NAME_WIDTH)


def _truncate_name(name, width):
    return name if len(name) <= width else name[:width]


def _formatDuration(seconds):
    '''Durata umana in minuti e secondi, es. "12m 34s" (o "45s" se sotto il minuto).'''
    minutes, secs = divmod(int(seconds), 60)
    if minutes:
        return '{}m {}s'.format(minutes, secs)
    return '{}s'.format(secs)


def _durationOutlierMessage(duration_seconds, num_turns, past_durations):
    '''Messaggio sulla durata, solo se la frigo è nel 5% più lento o più
    veloce di sempre (percentile <=5 o >=95 su past_durations, che non
    include la frigo corrente). Se batte il record assoluto lo segnala.'''

    # con pochi precedenti (es. a inizio formato) ogni frigo sarebbe un record
    if len(past_durations) < MIN_PAST_DURATIONS:
        return None

    mm, ss = divmod(int(duration_seconds), 60)
    p95 = np.percentile(past_durations, 95)
    p5 = np.percentile(past_durations, 5)

    if duration_seconds >= p95:
        text = "Si è frigato per un totale esorbitante di {} minuti e {} secondi ({} turni)".format(mm, ss, num_turns)
        if duration_seconds > max(past_durations):
            text += ", diobò non si è mai frigato per così tanto EVER 🐌"
        return text

    if duration_seconds <= p5:
        text = "Frigo speedrun da {} minuti e {} secondi ({} turni)".format(mm, ss, num_turns)
        if duration_seconds < min(past_durations):
            text += ", frigo speedrun record di sempre godo?⚡"
        return text

    return None


def insertResult(db_path, sd_link, parsed=None):
    # check on link name
    if 'replay' not in sd_link:
        return None, None, None, None
    if 'freeforallrandombattle' not in sd_link:
        return None, None, None, None

    # tutte le statistiche della frigo sono relative al suo formato
    fmt = db.formatOfLink(sd_link)
    c = db.openDbConn(db_path, fmt)
    # il server Champions puo' riusare gli id: per champ lo stesso id e' un
    # duplicato solo se coincide anche l'inizio della partita, quindi il replay
    # va letto prima del controllo
    if fmt == 'champ':
        if parsed is None:
            parsed = replay_reader.elab_sd_replay(sd_link)
        start_time = parsed[4]
        previous_start_times = db.getChampStartTimes(c, sd_link)
        # senza uno dei due orari non si puo' distinguere: vale il solo id
        already_loaded = bool(previous_start_times) and (
            start_time is None
            or None in previous_start_times
            or start_time in previous_start_times
        )
        if previous_start_times and not already_loaded:
            # id riusato: il suffisso rende unico il link salvato senza
            # cambiare l'indirizzo del replay
            sd_link = '{}#{}'.format(sd_link.split('#', 1)[0], start_time)
    else:
        already_loaded = db.isSDReplayAlreadyLoaded(c, sd_link)
    if already_loaded:
        c.close()
        return "Replay già caricato", None, None, None

    # parsed: risultato già pronto di replay_reader.parse_replay_log (es. da HTML),
    # altrimenti il replay viene scaricato dal link
    if parsed is None:
        parsed = replay_reader.elab_sd_replay(sd_link)
    players, winner, poke_winner, num_turns, start_time, end_time = parsed
    duration_seconds = end_time - start_time if start_time is not None and end_time is not None else None
    duration = _formatDuration(duration_seconds) if duration_seconds is not None else None
    past_durations = db.getAllDurationsSeconds(c)

    # controllo nick registrati
    for pid, player_data in players.items():
        player = db.getPlayerFromSDName(c, player_data['collo'])
        if not player:
            c.close()
            return 'Ma chi cazzo è {}'.format(player_data['collo']), None, None, None
        player_data['id'] = player

    progr = db.getLastFrigoNumber(c) + 1
    week = db.getActualWeek(c)
    # salvataggio spawns
    spawns_for_cache = []
    for player_data in players.values():
        player = player_data['id']
        ultimo_in_campo = player_data['ultimo_in_campo']
        for an, is_shiny in player_data['animali'].items():
            spawns_for_cache.append((player, an, an == ultimo_in_campo, is_shiny))
    db.insertSpawns(c, progr, spawns_for_cache)
    quadriello = [an for _, an, winconato, _ in spawns_for_cache if winconato]
    matching_quadriellos = db.getMatchingQuadriellos(c, progr, quadriello)

    winner_name = db.getPlayerFromSDName(c, winner)
    cesso_sverginato = not db.hasPokemonEverWon(c, poke_winner)
    prior_pokemon_winners = db.getPokemonWinningPlayers(c, poke_winner)
    stolen_unicum_owner = (
        prior_pokemon_winners[0]
        if len(prior_pokemon_winners) == 1 and prior_pokemon_winners[0] != winner_name
        else None
    )
    data = datetime.now().strftime('%d/%m/%y')

    # insert
    participants = [players['p1']['id'], players['p2']['id'], players['p3']['id'], players['p4']['id']]
    db.insertNewFrigo(c, progr, week, data, *participants, winner_name, poke_winner, sd_link, turns=num_turns,
                       start_time=start_time, end_time=end_time, duration=duration)
    db.updateStatsCacheForFrigo(c, progr, week, participants, spawns_for_cache, winner_name, poke_winner)
    for player_data in players.values():
        if 'move_stats' in player_data:
            db.insertMoveStats(c, progr, player_data['id'], player_data['move_stats'])
        if 'event_stats' in player_data:
            seat_names = {pid: pd['id'] for pid, pd in players.items()}
            db.insertEventStats(c, progr, player_data['id'],
                                replay_reader.resolve_target_keys(player_data['event_stats'], seat_names))
    c.commit()

    message = "Inserita Frigo Nr <code>{}</code>\n\nPartecipanti:".format(progr)
    for pid, player_data in players.items():
        message += '\n· {}'.format(player_data['id'])
    stolen_unicum_counts = None
    if stolen_unicum_owner:
        owner_unicums, _ = db.getUnicumByPlayer(c, stolen_unicum_owner)
        winner_unicums, _ = db.getUnicumByPlayer(c, winner_name)
        stolen_unicum_counts = (len(winner_unicums), len(owner_unicums))
    message = message + '\n\n' + (
        joks.messForStolenUnicumOnReg(
            winner_name, poke_winner, stolen_unicum_owner, stolen_unicum_counts
        )
        if stolen_unicum_owner
        else joks.messForWinnerOnReg(
            winner_name, poke_winner, seed=progr, cesso_sverginato=cesso_sverginato
        )
    )

    if duration_seconds is not None:
        duration_alert = _durationOutlierMessage(duration_seconds, num_turns, past_durations)
        if duration_alert:
            message = message + '\n\n' + duration_alert

    leader_alert = _newSisoLeaderMessage(c, progr)
    pokemon_recap = _pokemonWinRecap(c, poke_winner)
    quadriello_alert = _quadrielloReplayMessage(matching_quadriellos)
    db.closeDbConn(c)
    return message, leader_alert, pokemon_recap, quadriello_alert


def _quadrielloReplayMessage(matches):
    if not matches:
        return None
    links = []
    for frigo, replay_link in matches:
        if replay_link:
            links.append('<a href="{}">#{}</a>'.format(html.escape(replay_link, quote=True), frigo))
        else:
            links.append('#{}'.format(frigo))
    if not links:
        return None
    references = ', '.join(links)
    preposition = 'nella frigo' if len(links) == 1 else 'nelle frigo'
    return 'Fun fact: lo stesso esatto quadriello si è verificato {} {}'.format(preposition, references)


def _pokemonWinRecap(conn, pokemon):
    """Riassume in ordine le vittorie di ogni giocatore con il Pokémon."""
    first_winner, first_win_frigo = db.getFirstWinnerOfMon(conn, pokemon)
    if first_win_frigo is None or first_win_frigo == db.getLastFrigoNumber(conn):
        return None

    winners, wins = db.getWinsPkmn(conn, pokemon)
    if not wins:
        return None

    # Match /frigo formatting: marker column, padded names and HTML <code>
    # rows so Telegram's proportional font cannot break the alignment.
    name_width = max(len(winner) + (4 if winner == first_winner else 0)
                     for winner in winners)
    count_width = max(len(str(count)) for count in wins)
    lines = []
    for winner, count in zip(winners, wins):
        player_name = winner + " (*)" if winner == first_winner else winner
        player_column = player_name.ljust(name_width)
        count_column = str(count).rjust(count_width)
        lines.append("<code>{} │  {}</code>".format(
            html.escape(player_column), html.escape(count_column)
        ))
    return "Hanno vinto con tale animale:\n{}".format("\n".join(lines))


def _sisoLeader(conn, from_frigo, to_frigo):
    '''Chi guida la classifica siso (5-1) su [from_frigo, to_frigo], o None se
    non c'e' ancora nessuna frigo nel range.'''
    players, wins, partecipate = db.getPlayerLeaderboard(conn, from_frigo=from_frigo, to_frigo=to_frigo)
    if not players:
        return None
    scores = {p: wins[i] * 5 - (partecipate[i] - wins[i]) for i, p in enumerate(players)}
    return max(scores, key=scores.get)


def _newSisoLeaderMessage(conn, progr):
    '''Se questa frigo ha appena cambiato chi guida la classifica siso
    corrente, lo segnala. None se non c'e' una stagione aperta, se siamo nella
    prima settimana della stagione, o se il leader non e' cambiato.'''
    season = db.getCurrentSeason(conn)
    if not season:
        return None
    stagione, from_frigo = season
    frigo_format = db.formatOfLink(db.getFrigoInfoFromNumber(conn, progr)['sd_replay'])
    if frigo_format != db.getSeasonFormat(conn, stagione):
        return None
    if progr - 1 < from_frigo:
        return None

    first_frigo = db.getFrigoInfoFromNumber(conn, from_frigo)
    current_frigo = db.getFrigoInfoFromNumber(conn, progr)
    if first_frigo and current_frigo and first_frigo['week'] == current_frigo['week']:
        return None

    leader_before = _sisoLeader(conn, from_frigo, progr - 1)
    leader_after = _sisoLeader(conn, from_frigo, progr)

    if leader_before and leader_after and leader_before != leader_after:
        return 'Ocio, nuovo leader di /siso'
    return None


def lastFrigoCancellationPreview(db_path):
    '''Ritorna (progr, messaggio) con i dettagli dell'ultima frigo caricata, da
    mostrare come richiesta di conferma prima di cancellarla. Ritorna (None,
    messaggio) se non c'e' nessuna frigo da cancellare.'''
    conn = db.openDbConn(db_path)
    progr = db.getLastFrigoNumber(conn)
    if not progr:
        db.closeDbConn(conn)
        return None, "Non c'è nessuna frigo da cancellare"

    frigo = db.getFrigoInfoFromNumber(conn, progr)
    db.closeDbConn(conn)

    players = ', '.join(p for p in (frigo['p1'], frigo['p2'], frigo['p3'], frigo['p4']) if p)
    message = (
        "Sicuro di voler cancellare la Frigo Nr <code>{}</code>?\n"
        "Partecipanti: {}\n"
        "Vincitore: {} (con {})\n\n"
        "Verranno rimossi anche tutti gli spawn e le statistiche legate a questa frigo."
    ).format(progr, players, frigo['winner'], frigo['pokewinner'])
    return progr, message


def cancelLastFrigo(db_path, progr):
    '''Cancella la frigo `progr` solo se e' ancora l'ultima caricata (evita di
    cancellare la frigo sbagliata se nel frattempo ne e' stata inserita una
    nuova mentre si aspettava la conferma). Ritorna None in quel caso.'''
    conn = db.openDbConn(db_path)
    if db.getLastFrigoNumber(conn) != progr:
        db.closeDbConn(conn)
        return None

    db.deleteFrigo(conn, progr)
    db.closeDbConn(conn)
    return "Frigo Nr <code>{}</code> cancellata, con tutto quel che c'era sopra.".format(progr)


def frigoInfo(frigo_nr, db_path, fmt='all'):
    conn = db.openDbConn(db_path, fmt)
    frigo = db.getFrigoInfoFromNumber(conn, frigo_nr)
    wincons = db.getWinconsForFrigo(conn, frigo_nr) if frigo else []
    db.closeDbConn(conn)

    if not frigo:
        return "Se magari mi dessi una frigo non inventata"

    players = [p for p in (frigo['p1'], frigo['p2'], frigo['p3'], frigo['p4']) if p]
    wincons_by_player = {}
    for player, pokemon in wincons:
        wincons_by_player.setdefault(player, []).append(pokemon)

    frigo_date = frigo['date']
    if frigo_date:
        try:
            parsed_date = datetime.strptime(frigo_date, '%d/%m/%y')
            month = ('Jan.', 'Feb.', 'Mar.', 'Apr.', 'May', 'Jun.',
                     'Jul.', 'Aug.', 'Sep.', 'Oct.', 'Nov.', 'Dec.')[parsed_date.month - 1]
            frigo_date = '{} {}, {}'.format(month, parsed_date.day, parsed_date.year)
        except ValueError:
            pass
    message = "Frigo # <code>{}</code>{}\n\n".format(
        frigo['progr'], ' ({})'.format(html.escape(frigo_date)) if frigo_date else ''
    )
    max_width = max((len(p) + 1 for p in players), default=0)
    player_rows = []
    for p in players:
        if p == frigo['winner']:
            marker = '*'
        else:
            marker = ' '
        pokemon = wincons_by_player.get(p)
        pokemon_text = ', '.join(_truncate_name_with_dot(mon) for mon in pokemon) if pokemon else 'Wincon non registrata'
        player_column = '{}{}'.format(marker, p).ljust(max_width)
        player_rows.append('<code>{} │  {}</code>'.format(
            html.escape(player_column), html.escape(pokemon_text)
        ))
    if player_rows:
        message += '{}'.format('\n'.join(player_rows))
    if any(p is None for p in (frigo['p1'], frigo['p2'], frigo['p3'], frigo['p4'])):
        message = message + '\n\n(frigo dell\'età della pietra, dati parziali)\n'

    if frigo['sd_replay']:
        message = message + '\n\n<a href="{}">&lt;clicca-qui-per-il-replay&gt;</a>'.format(html.escape(frigo['sd_replay'], quote=True))

    return message


def frigoInfoRandom(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    frigo_nr = db.getRandomFrigoNumber(conn)
    db.closeDbConn(conn)

    if not frigo_nr:
        return "se magari mi dessi una frigo non inventata"

    return frigoInfo(frigo_nr, db_path, fmt)


def frigoInfoLast(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    frigo_nr = db.getLatestFrigoNumber(conn)
    db.closeDbConn(conn)

    if not frigo_nr:
        return "se magari mi dessi una frigo non inventata"

    return frigoInfo(frigo_nr, db_path, fmt)


def frigoInfoForMon(animale, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    mons = db.getAllMons(conn)
    top_similar = None
    top_similitude = 0
    for m in mons:
        seq = difflib.SequenceMatcher(a=animale.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non mi risulta che qualcosa chiamato {} abbia mai solcato i palchi".format(animale)

    _, wins = db.getWinsPkmn(conn, top_similar)
    if not wins:
        db.closeDbConn(conn)
        return "che frigo vuoi vedere che è ancora un cesso"

    last_frigo_nr = db.getLastFrigoWonByMon(conn, top_similar)
    db.closeDbConn(conn)

    if not last_frigo_nr:
        return "che frigo vuoi vedere che è ancora un cesso"

    return frigoInfo(last_frigo_nr, db_path, fmt)


def rank_winrate(db_path, include_occasional=False, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    try:
        results = db.getPlayerFormResults(conn)
        total_frigos = db.getNumberOfFrigos(conn)
    finally:
        db.closeDbConn(conn)
    min_games = total_frigos * 0.02
    rows = [
        (player, sum(1 for _, won in history if won), len(history))
        for player, history in results.items()
        if history and (include_occasional or len(history) >= min_games)
    ]
    rows.sort(key=lambda row: (-row[1] / row[2], -row[2], row[0].lower()))

    message = 'Classifica Winrate\n(min 2% frigo giocate){}\n\n'.format(
        ' (inclusi gli occasionali)' if include_occasional else ''
    )
    rank_width = len(str(len(rows)))
    name_width = min(8, max((len(player) for player, _, _ in rows), default=0))
    games_width = max((len(str(games)) for _, _, games in rows), default=1)
    wins_width = min(3, max((len(str(wins)) for _, wins, _ in rows), default=1))
    for rank, (player, wins, games) in enumerate(rows, 1):
        display_name = player[:8]
        message += '<code>{:>{}}) {:<{}} {:>5.1f}% [{:>{}}/{:>{}}]</code>\n'.format(
            rank, rank_width, html.escape(display_name), name_width,
            wins * 100 / games, wins, wins_width, games, games_width
        )
    if not rows:
        return 'Nessun giocatore raggiunge il minimo del 2% delle frigo giocate.'
    return message


def rank_all(db_path, fmt='all'):
    c = db.openDbConn(db_path, fmt)
    players, wins, partecipate = db.getPlayerLeaderboard(c)
    db.closeDbConn(c)

    message = 'Classifica All Time\n\n'

    rank_width = len(str(len(players)))
    name_width = max((len(p) for p in players), default=0)
    wins_width = max((len(str(w)) for w in wins), default=1)

    for i in range(len(players)):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}}  {wins:>{ww}}</code>\n".format(
            rank=i + 1, name=players[i], wins=wins[i],
            rw=rank_width, nw=name_width, ww=wins_width
        )
    return message


def _displaySeasonDates(startdate, enddate):
    return '{} – {}'.format(startdate or 'n/d', enddate or 'n/d')


def _sisoRows(players, wins, partecipate):
    return sorted(
        ((p, wins[i] * 5 - (partecipate[i] - wins[i]), wins[i], partecipate[i])
         for i, p in enumerate(players)),
        key=lambda row: row[1], reverse=True
    )


def rank_season(db_path, fmt=None):
    c = db.openDbConn(db_path)
    current = db.getCurrentSeason(c)
    if current is not None:
        db.setFormat(c, fmt or db.getSeasonFormat(c, current[0]))
    if current is None:
        db.closeDbConn(c)
        return 'Non c\'è nessuna siso in corso.'
    season, from_frigo = current
    to_frigo = db.getLastFrigoNumber(c)
    players, wins, partecipate = db.getPlayerLeaderboard(
        c, from_frigo=from_frigo, to_frigo=to_frigo
    )
    dates = db.getSeasonDates(c, season)
    rows = _sisoRows(players, wins, partecipate)
    message = 'Classifica {} Siso\n'.format(html.escape(season or 'in corso'))
    message += 'Date: <code>{}</code>\n\n'.format(_displaySeasonDates(*(dates or (None, None))))
    rank_width = len(str(len(rows)))
    name_width = max((len(row[0]) for row in rows), default=0)
    score_width = max((len(str(row[1])) for row in rows), default=1)
    for rank, (player, score, player_wins, games) in enumerate(rows, 1):
        message += '<code>{:>{}}) {:<{}} {:>{}}  [{}/{}]</code>\n'.format(
            rank, rank_width, html.escape(player), name_width, score, score_width,
            player_wins, games
        )
    message += '\nF counter: <code>{}</code>\nMetodo Calcolo: 5-1'.format(sum(wins))
    db.closeDbConn(c)
    return message


def _sisoProgressionPlot(conn, players, from_frigo, to_frigo, season_label):
    p1, p2, p3, p4, winners, _, _, _ = db.getFrigoFromTo(conn, from_frigo, to_frigo)

    scores = {p: 0 for p in players}
    progression = {p: [0] for p in players}
    for i in range(len(winners)):
        for p in (p1[i], p2[i], p3[i], p4[i]):
            if p:
                scores[p] += 5 if p == winners[i] else -1
        for p in players:
            progression[p].append(scores[p])

    save_path = 'siso_progression.png'
    graph.siso_progression(progression, save_path, season_label)
    return save_path


def sisoProgression(db_path, fmt=None):
    conn = db.openDbConn(db_path)
    stagione, from_frigo = db.getCurrentSeason(conn)
    db.setFormat(conn, fmt or db.getSeasonFormat(conn, stagione))
    to_frigo = db.getLastFrigoNumber(conn)
    players, _, _ = db.getPlayerLeaderboard(conn, from_frigo=from_frigo, to_frigo=to_frigo)
    save_path = _sisoProgressionPlot(conn, players, from_frigo, to_frigo, stagione or 'stagione in corso')
    db.closeDbConn(conn)
    return save_path


def sisoDetails(db_path, selector, fmt=None):
    '''Classifica per siso. Le siso concluse includono la progressione; quella
    corrente mostra solo la classifica, per evitare un grafico incompleto.'''
    conn = db.openDbConn(db_path)
    seasons = db.getSeasonsWithDates(conn)
    if not seasons:
        db.closeDbConn(conn)
        return None, 'Non c\'è nessuna siso registrata.'

    selector = selector.strip()
    if selector.isdigit():
        ordinal = int(selector)
        if ordinal < 1 or ordinal > len(seasons):
            db.closeDbConn(conn)
            return None, 'mai saputo di una siso numero {}'.format(ordinal)
        season = seasons[ordinal - 1]
    else:
        query = selector.casefold()
        season = max(
            seasons,
            key=lambda row: difflib.SequenceMatcher(a=query, b=row[0].casefold()).ratio()
        )
        if difflib.SequenceMatcher(a=query, b=season[0].casefold()).ratio() < 0.5:
            db.closeDbConn(conn)
            return None, 'inventati pure i nomi delle siso adesso'
        ordinal = seasons.index(season) + 1

    name, from_frigo, season_to, winner, startdate, enddate = season
    current = season_to is None
    db.setFormat(conn, fmt or db.getSeasonFormat(conn, name))
    to_frigo = db.getLastFrigoNumber(conn) if current else season_to
    players, wins, participated = db.getPlayerLeaderboard(
        conn, from_frigo=from_frigo, to_frigo=to_frigo
    )
    rows = _sisoRows(players, wins, participated)
    message = 'Classifica{} Siso #{} — <b>{}</b>\nDate: <code>{}</code>\n\n'.format(
        ' attuale' if current else ' finale', ordinal, html.escape(name),
        _displaySeasonDates(startdate, enddate)
    )
    if not rows:
        message += 'Nessuna frigo giocata in questa siso.'
    else:
        rank_width = len(str(len(rows)))
        name_width = max(len(row[0]) for row in rows)
        score_width = max(len(str(row[1])) for row in rows)
        for rank, (player, score, player_wins, games) in enumerate(rows, 1):
            trophy = ' 🏆' if winner and player == winner else ''
            message += '<code>{:>{}}) {:<{}} {:>{}}  [{}/{}]</code>{}\n'.format(
                rank, rank_width, html.escape(player), name_width, score, score_width,
                player_wins, games, trophy
            )

    if current or not rows:
        db.closeDbConn(conn)
        return (message, None, None), None

    plot_path = _sisoProgressionPlot(
        conn, [row[0] for row in rows], from_frigo, to_frigo,
        '{} (#{})'.format(name, ordinal)
    )
    caption = 'Siso #{} ({}) - Progressione'.format(ordinal, html.escape(name))
    db.closeDbConn(conn)
    return (message, plot_path, caption), None


def _frigoNumberLink(conn, progr):
    '''Numero di frigo (es. "#123"), come link al replay se disponibile.'''
    frigo = db.getFrigoInfoFromNumber(conn, progr)
    if frigo and frigo['sd_replay']:
        return '<a href="{}">#{}</a>'.format(html.escape(frigo['sd_replay'], quote=True), progr)
    return '#{}'.format(progr)


def closeSeasonPreview(db_path):
    '''Anteprima di /closesiso: (stagione, messaggio di conferma), o (None, messaggio) se non c'è
    nessuna stagione aperta da chiudere.'''
    conn = db.openDbConn(db_path)
    current_season = db.getCurrentSeason(conn)
    if current_season is None:
        db.closeDbConn(conn)
        return None, 'Non c\'è nessuna stagione aperta da chiudere.'
    stagione, from_frigo = current_season
    db.setFormat(conn, db.getSeasonFormat(conn, stagione))
    to_frigo = db.getLatestFrigoNumber(conn)
    if not to_frigo or to_frigo < from_frigo:
        db.closeDbConn(conn)
        return None, 'Non si è ancora giocata nessuna frigo in questa siso.'
    dates = db.getSeasonDates(conn, stagione)
    from_frigo_link = _frigoNumberLink(conn, from_frigo)
    to_frigo_link = _frigoNumberLink(conn, to_frigo)
    db.closeDbConn(conn)
    message = 'Sicuro di voler chiudere la stagione <code>{}</code> [{} - {}]\nDate: <code>{}</code>?'.format(
        stagione, from_frigo_link, to_frigo_link,
        _displaySeasonDates(*(dates or (None, None)))
    )
    return stagione, message


def closeSeason(db_path):
    conn = db.openDbConn(db_path)
    current_season = db.getCurrentSeason(conn)
    if current_season is None:
        db.closeDbConn(conn)
        return None, None, None, None
    stagione, from_frigo = current_season
    db.setFormat(conn, db.getSeasonFormat(conn, stagione))
    to_frigo = db.getLastFrigoNumber(conn)

    players, wins, partecipate = db.getPlayerLeaderboard(conn, from_frigo=from_frigo, to_frigo=to_frigo)

    players_dict_arr = [
        {'player': players[i], '5-1': wins[i] * 5 - (partecipate[i] - wins[i])}
        for i in range(len(players))
    ]
    ordinati = sorted(players_dict_arr, key=lambda x: x['5-1'], reverse=True)
    winner = ordinati[0]['player']

    wins_before = db.getSeasonWinCount(conn, winner)
    ordinale_siso = db.getSeasonOrdinal(conn, stagione)
    startdate, enddate = db.getSeasonDates(conn, stagione)
    db.closeSeason(conn, stagione, to_frigo, winner)

    from_frigo_link = _frigoNumberLink(conn, from_frigo)
    to_frigo_link = _frigoNumberLink(conn, db.getLatestFrigoNumber(conn))

    date_range = _displaySeasonDates(startdate, enddate)
    if wins_before == 0:
        message = '🏆 Terminata la stagione <code>{}</code> (<code>{}°</code>)[{} - {}]\nDate: <code>{}</code>\n\nSi incorona <b>{}</b>, alla sua prima siso\n'.format(
            stagione, ordinale_siso, from_frigo_link, to_frigo_link, date_range, winner
        )
    else:
        message = '🏆 Terminata la stagione <code>{}</code> (<code>{}°</code>)[{} - {}]\nDate: <code>{}</code>\n\nSi incorona <b>{}</b>, portandosi a casa la sua {} stagione\n'.format(
            stagione, ordinale_siso, from_frigo_link, to_frigo_link, date_range, winner, joks.ordinale_it(wins_before + 1)
        )

    message = message + _seasonWinNarrative(conn, from_frigo, to_frigo, winner) + '\n'
    message = message + _seasonInsights(conn, players, wins, partecipate, from_frigo, to_frigo)

    plot_path = _sisoProgressionPlot(conn, players, from_frigo, to_frigo, stagione)
    caption = 'Siso #{} ({}) - Progressione'.format(ordinale_siso, html.escape(stagione))

    db.closeDbConn(conn)
    return message, plot_path, caption, to_frigo + 1


def reopenLastSeasonPreview(db_path):
    '''Anteprima per riaprire l'ultima siso chiusa se non ci sono frigo
    successive che renderebbero ambigua la modifica.'''
    conn = db.openDbConn(db_path)
    seasons = db.getSeasonsWithDates(conn)
    closed = [season for season in seasons if season[2] is not None]
    if not closed:
        db.closeDbConn(conn)
        return None, 'Non c\'è nessuna siso chiusa da riaprire.'

    stagione, from_frigo, to_frigo, winner, startdate, enddate = closed[-1]
    current = db.getCurrentSeason(conn)
    max_frigo = db.getLastFrigoNumber(conn)
    db.closeDbConn(conn)

    if current and (current[1] != to_frigo + 1 or max_frigo != to_frigo):
        return None, 'Non posso riaprire: dopo questa siso ci sono già frigo giocate.'
    if not current and max_frigo != to_frigo:
        return None, 'Non posso riaprire: dopo questa siso ci sono già frigo giocate.'

    message = (
        'Riaprire la siso <code>{}</code> (frigo #{}–{})?\n'
        'La siso corrente vuota, se presente, verrà rimossa. '
        'Dopo la riapertura potrai rilanciare /closesiso per rigenerare il report.'
    ).format(html.escape(stagione), from_frigo, to_frigo)
    return stagione, message


def reopenLastSeason(db_path, expected_season=None):
    '''Riapre l'ultima siso chiusa in sicurezza, così /closesiso può rigenerare
    il report completo. Ritorna il nome della siso oppure None se ci sono frigo
    successive o la situazione non corrisponde a una chiusura appena fatta.'''
    conn = db.openDbConn(db_path)
    stagione = db.reopenLastSeason(conn, expected_season)
    db.closeDbConn(conn)
    return stagione


def startNewSeason(db_path, stagione, from_frigo):
    conn = db.openDbConn(db_path)
    seasons = db.getSeasonsWithDates(conn)
    previous_end = seasons[-1][5] if seasons else None
    if previous_end:
        start = datetime.strptime(previous_end, '%d/%m/%y').date() + timedelta(days=1)
    else:
        start = date.today()
    end_month = start.month + 3
    end_year = start.year + (end_month - 1) // 12
    end_month = (end_month - 1) % 12 + 1
    end_day = min(start.day, calendar.monthrange(end_year, end_month)[1])
    end = date(end_year, end_month, end_day) - timedelta(days=1)
    startdate = start.strftime('%d/%m/%y')
    enddate = end.strftime('%d/%m/%y')
    db.newSeason(conn, stagione, from_frigo, startdate, enddate)
    db.closeDbConn(conn)
    return startdate, enddate


def _seasonWinNarrative(conn, from_frigo, to_frigo, winner):
    p1, p2, p3, p4, winners, _, _, _ = db.getFrigoFromTo(conn, from_frigo, to_frigo)
    n = len(winners)
    if n == 0:
        return ''

    scores = {}
    leader_history = []
    for i in range(n):
        players_i = (p1[i], p2[i], p3[i], p4[i])
        for p in players_i:
            scores.setdefault(p, 0)
        for p in players_i:
            scores[p] += 5 if p == winners[i] else -1
        leader_history.append(max(scores, key=scores.get))

    frac_leading = sum(1 for l in leader_history if l == winner) / n

    final_streak = 0
    for l in reversed(leader_history):
        if l != winner:
            break
        final_streak += 1
    frac_final_streak = final_streak / n

    others_scores = [s for p, s in scores.items() if p != winner]
    margin = scores[winner] - (max(others_scores) if others_scores else scores[winner])

    if frac_leading >= 0.75:
        category = 'dominio'
    elif frac_final_streak <= 0.3 and frac_leading < 0.5:
        category = 'furto'
    elif margin <= 5:
        category = 'misura'
    elif margin >= 25:
        category = 'schiacciante'
    else:
        category = 'normale'
    return joks.commentoStagioneVittoria(category, seed=to_frigo)


def _seasonStreaksAndSwaps(players, p1, p2, p3, p4, winners, progr, replay_link):
    player_results = {p: [] for p in players}
    for i in range(len(winners)):
        for p in (p1[i], p2[i], p3[i], p4[i]):
            if p in player_results:
                player_results[p].append((p == winners[i], progr[i], replay_link[i]))

    best_win_streak = best_secchezza_streak = 0
    best_win_streak_player = best_secchezza_streak_player = None
    best_win_streak_matches = []
    for p in players:
        cur_win = cur_dry = max_win = max_dry = 0
        cur_win_matches = []
        max_win_matches = []
        for won, prog, link in player_results[p]:
            if won:
                cur_win += 1
                cur_dry = 0
                cur_win_matches.append((prog, link))
                if cur_win > max_win:
                    max_win = cur_win
                    max_win_matches = list(cur_win_matches)
            else:
                cur_dry += 1
                cur_win = 0
                cur_win_matches = []
                max_dry = max(max_dry, cur_dry)
        if max_win > best_win_streak:
            best_win_streak = max_win
            best_win_streak_player = p
            best_win_streak_matches = max_win_matches
        if max_dry > best_secchezza_streak:
            best_secchezza_streak = max_dry
            best_secchezza_streak_player = p

    scores = {p: 0 for p in players}
    progression = {p: [0] for p in players}
    for i in range(len(winners)):
        for p in (p1[i], p2[i], p3[i], p4[i]):
            if p in scores:
                scores[p] += 5 if p == winners[i] else -1
        for p in players:
            progression[p].append(scores[p])

    best_pair = None
    best_swaps = 0
    for a_idx in range(len(players)):
        for b_idx in range(a_idx + 1, len(players)):
            a, b = players[a_idx], players[b_idx]
            swaps = 0
            prev_sign = None
            for x, y in zip(progression[a], progression[b]):
                diff = x - y
                if diff == 0:
                    continue
                sign = diff > 0
                if prev_sign is not None and sign != prev_sign:
                    swaps += 1
                prev_sign = sign
            if swaps > best_swaps:
                best_swaps = swaps
                best_pair = (a, b)

    return {
        'win_streak_player': best_win_streak_player,
        'win_streak': best_win_streak,
        'win_streak_matches': best_win_streak_matches,
        'secchezza_streak_player': best_secchezza_streak_player,
        'secchezza_streak': best_secchezza_streak,
        'swap_pair': best_pair,
        'swap_count': best_swaps,
    }


def _formatWinStreakMatches(matches):
    items = [
        '<a href="{}">{}</a>'.format(link, prog) if link else str(prog)
        for prog, link in matches
    ]
    inline = '[{}]'.format('|'.join(items))
    if len(items) <= 5:
        return ' ' + inline
    return '\n' + '\n'.join('  → {}'.format(item) for item in items)


def winStreaks(db_path, limit=5, fmt='champ'):
    '''Top `limit` win streak di sempre (su tutta la storia, non solo la
    stagione in corso), con i link ai replay delle frigo che compongono
    ogni streak. Possono comparire più streak dello stesso giocatore.
    `limit` viene clampato tra 3 e 10.'''
    if limit > 10:
        casone = random.randint(2401, 10249)
        return f"se vabbeh {casone}mila"
    limit = max(3, min(10, limit))
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    max_frigo = db.getLastFrigoNumber(conn)
    p1, p2, p3, p4, winners, _, progr, replay_link = db.getFrigoFromTo(conn, 1, max_frigo)
    db.closeDbConn(conn)

    player_results = {p: [] for p in players}
    for i in range(len(winners)):
        for p in (p1[i], p2[i], p3[i], p4[i]):
            if p in player_results:
                player_results[p].append((p == winners[i], progr[i], replay_link[i]))

    streaks = []
    for p in players:
        cur_matches = []
        for won, prog, link in player_results[p]:
            if won:
                cur_matches.append((prog, link))
            else:
                if len(cur_matches) >= 2:
                    streaks.append((p, len(cur_matches), list(cur_matches), cur_matches[-1][0]))
                cur_matches = []
        if len(cur_matches) >= 2:
            streaks.append((p, len(cur_matches), list(cur_matches), cur_matches[-1][0]))

    # a parita' di lunghezza, la streak piu' recente (progr finale piu' alto) va prima
    streaks.sort(key=lambda x: (x[1], x[3]), reverse=True)
    top = streaks[:limit]

    if not top:
        return "Nessuna win streak degna di questo nome, gente scarsa"

    top_lengths = [t[1] for t in top]
    message = 'Top {} win streak\n'.format(len(top))
    for player, length, matches, _ in top:
        rank = sum(1 for l in top_lengths if l > length) + 1
        tied = sum(1 for l in top_lengths if l == length) > 1
        label = _ordinal(rank)
        if tied:
            label = 't-{}'.format(label)
        match_list = _formatWinStreakMatches(matches)
        message = message + '\n<code>{}) {}</code> (<code>{}</code>)\n  {}'.format(
            label, player, length, match_list
        )

    min_length = min(top_lengths)
    extra = sum(1 for s in streaks if s[1] == min_length) - sum(1 for l in top_lengths if l == min_length)
    if extra > 0:
        rank = sum(1 for l in top_lengths if l > min_length) + 1
        label = 't-{}'.format(_ordinal(rank))
        message = message + '\n<code>{}) + altre {}</code>'.format(label, extra)

    return message


def loseStreaks(db_path, limit=5, fmt='champ'):
    '''Top `limit` lose streak di sempre (su tutta la storia, non solo la
    stagione in corso). A differenza di winStreaks, non vengono mostrati i
    link ai replay: solo il numero di frigo perse di fila. Possono comparire
    più streak dello stesso giocatore. `limit` viene clampato tra 3 e 10.'''
    if limit > 10:
        casone = random.randint(2401, 10249)
        return f"se vabbeh {casone}mila"
    limit = max(3, min(10, limit))
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    max_frigo = db.getLastFrigoNumber(conn)
    p1, p2, p3, p4, winners, _, progr, _ = db.getFrigoFromTo(conn, 1, max_frigo)
    db.closeDbConn(conn)

    player_results = {p: [] for p in players}
    for i in range(len(winners)):
        for p in (p1[i], p2[i], p3[i], p4[i]):
            if p in player_results:
                player_results[p].append((p == winners[i], progr[i]))

    streaks = []
    for p in players:
        cur_length = 0
        cur_last_progr = None
        for won, prog in player_results[p]:
            if not won:
                cur_length += 1
                cur_last_progr = prog
            else:
                if cur_length >= 2:
                    streaks.append((p, cur_length, cur_last_progr))
                cur_length = 0
                cur_last_progr = None
        if cur_length >= 2:
            streaks.append((p, cur_length, cur_last_progr))

    # a parita' di lunghezza, la streak piu' recente (progr finale piu' alto) va prima
    streaks.sort(key=lambda x: (x[1], x[2]), reverse=True)
    top = streaks[:limit]

    if not top:
        return "Nessuna lose streak degna di questo nome, gente troppo brava"

    top_lengths = [t[1] for t in top]
    message = 'Top {} lose streak\n'.format(len(top))
    for player, length, _ in top:
        rank = sum(1 for l in top_lengths if l > length) + 1
        tied = sum(1 for l in top_lengths if l == length) > 1
        label = _ordinal(rank)
        if tied:
            label = 't-{}'.format(label)
        message = message + '\n<code>{}) {}</code> (<code>{}</code>)'.format(
            label, player, length
        )

    min_length = min(top_lengths)
    extra = sum(1 for s in streaks if s[1] == min_length) - sum(1 for l in top_lengths if l == min_length)
    if extra > 0:
        rank = sum(1 for l in top_lengths if l > min_length) + 1
        label = 't-{}'.format(_ordinal(rank))
        message = message + '\n<code>{}) + altre {}</code>'.format(label, extra)

    return message


def _seasonInsights(conn, players, wins, partecipate, from_frigo, to_frigo):
    best_winrate_player = best_marvwr_player = best_wins_player = None
    best_winrate = best_marvwr = -1
    best_winrate_games = best_marvwr_games = best_wins_games = -1
    total_wins = sum(wins)

    for i in range(len(players)):
        if partecipate[i] >= 10:
            wr = wins[i] / partecipate[i] * 100
            if wr > best_winrate:
                best_winrate = wr
                best_winrate_player = players[i]
                best_winrate_games = partecipate[i]

            marvwr = logics.calcMarvWr(partecipate[i], wins[i], total_wins)
            if marvwr > best_marvwr:
                best_marvwr = marvwr
                best_marvwr_player = players[i]
                best_marvwr_games = partecipate[i]

    best_wins = max(wins) if wins else 0
    best_wins_idx = wins.index(best_wins)
    best_wins_player = players[best_wins_idx]
    best_wins_games = partecipate[best_wins_idx]

    message = '\nPlayer insights di stagione (min 10 frigo):\n'
    message = message + '🎯 Best winrate: {} (<code>{:.1f}%</code>)[{}]\n'.format(best_winrate_player, best_winrate, best_winrate_games)
    message = message + '🧮 Best MarvWr: {} (<code>{}</code>)[{}]\n'.format(best_marvwr_player, best_marvwr, best_marvwr_games)
    message = message + '👑 Max vittorie: {} (<code>{}</code>)[{}]\n'.format(best_wins_player, best_wins, best_wins_games)

    best_contributor_idx = partecipate.index(max(partecipate))
    message = message + '👟 Maggior contribuente: {} (<code>{}</code>)\n\n'.format(
        players[best_contributor_idx], partecipate[best_contributor_idx]
    )

    cessi_stats = db.getCessiWinconStatsForRange(conn, from_frigo, to_frigo)
    if cessi_stats:
        best_sverginatore = max(cessi_stats, key=lambda x: x[2])
        best_winconatore = max(cessi_stats, key=lambda x: x[1])
        totale_sverginati = sum(x[2] for x in cessi_stats)
        message = message + '🔞 Totale cessi sverginati nella siso: <code>{}</code>\n'.format(
            totale_sverginati
        )
        message = message + '🔞 Best sverginatore: {} (<code>{}</code>)\n'.format(
            best_sverginatore[0], best_sverginatore[2]
        )
        message = message + '🎲 Best winconatore di cessi: {} (<code>{}</code>)\n'.format(
            best_winconatore[0], best_winconatore[1]
        )
    else:
        message = message + '🔞 Nessun cesso sverginato questa siso...\n'

    top_winconed = db.getTopWinconedMonsWithRateForRange(conn, from_frigo, to_frigo, limit=5)
    if top_winconed:
        message = message + '\n🦴 Animali più winconati in siso:\n'
        for i, (mon, wincon_cnt, spawn_cnt) in enumerate(top_winconed, 1):
            pct = wincon_cnt / spawn_cnt * 100 if spawn_cnt else 0
            message = message + '{}) {} (<code>{}/{} - {:.0f}%</code>)\n'.format(
                i, mon, wincon_cnt, spawn_cnt, pct
            )

    p1, p2, p3, p4, match_winners, _, progr, replay_link = db.getFrigoFromTo(conn, from_frigo, to_frigo)
    streaks = _seasonStreaksAndSwaps(players, p1, p2, p3, p4, match_winners, progr, replay_link)

    message = message + '\n'
    if streaks['win_streak_player']:
        match_list = _formatWinStreakMatches(streaks['win_streak_matches'])
        message = message + '🔥 Win streak più lunga: {} (<code>{}</code>)\n        {}\n'.format(
            streaks['win_streak_player'], streaks['win_streak'], match_list
        )
    if streaks['secchezza_streak_player']:
        message = message + '🏜️ Secchezza maggiore: {} (<code>{}</code>)\n'.format(
            streaks['secchezza_streak_player'], streaks['secchezza_streak']
        )
    if streaks['swap_pair'] and streaks['swap_count'] > 3:
        message = message + '🔄 Botta e risposta: {} e {} si sono sorpassati in classifica <code>{}</code> volte\n'.format(
            streaks['swap_pair'][0], streaks['swap_pair'][1], streaks['swap_count']
        )

    return message


def rank_pkmn(db_path, limit=5, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    pk, wins = db.getLeaderboardPkmn(c)
    if not pk:
        db.closeDbConn(c)
        return NO_FRIGOS
    message = 'Classifica Animali\n\n-'

    actual_wins = wins[0] + 1
    pos = 0
    for i in range(len(pk)):
        if wins[i] < actual_wins:
            pos = pos + 1
            actual_wins = wins[i]
            if pos > limit:
                break
            message = message[:-2]
            message = message + "\n[<code>{}</code>] (<code>{}</code> wins): ".format(pos, actual_wins)
        message = message + pk[i]
        message = message + ', '
        # if i < limit:
        #    message = message + "{}) {}  {}\n".format(i + 1, pk[i], wins[i])
    db.closeDbConn(c)
    message = message[:-2]
    return message


def rank_week(db_path, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    w = db.getActualWeek(c)
    players, vinte, partecipate = db.getPlayerLeaderboard(c, week=w)
    db.closeDbConn(c)

    message = 'Classifica Settimana <code>{}</code>\n\n'.format(w)

    rank_width = len(str(len(players)))
    name_width = max((len(p) for p in players), default=0)
    wins_width = max((len(str(v)) for v in vinte), default=1)
    part_width = max((len(str(p)) for p in partecipate), default=1)

    for i in range(len(players)):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}} {wins:>{ww}}  [{part:>{pw}}]</code>\n".format(
            rank=i + 1, name=players[i], wins=vinte[i], part=partecipate[i],
            rw=rank_width, nw=name_width, ww=wins_width, pw=part_width
        )
    return message


def run_query(query, db_path):
    c = db.openDbConn(db_path, None)
    try:
        db.run_custom_query(c, query)
        db.closeDbConn(c)
        return True
    except Exception:
        db.closeDbConn(c)
        return False


def global_score(path, fmt='champ'):
    conn = db.openDbConn(path, fmt)
    players, vinte, partecipate = db.getPlayerLeaderboard(conn, only_from_reg=True)
    db.closeDbConn(conn)
    if not players:
        return NO_FRIGOS
    scores = []
    message = 'Classifica per score [MarvPondWR]\nPunteggio calcolato su <code>{}</code> f\n'.format(sum(vinte))
    for i in range(len(players)):
        # scores.append(int((vinte[i] / partecipate[i]) * math.log(partecipate[i]) * 1000))
        scores.append(logics.calcMarvWr(partecipate[i], vinte[i], sum(vinte)))
    comb = sorted(zip(players, vinte, partecipate, scores), key=lambda x: x[3], reverse=True)
    players_ord, vinte_ord, partecipate_ord, scores_ord = zip(*comb)
    players_ord = list(players_ord)
    vinte_ord = list(vinte_ord)

    partecipate_ord = list(partecipate_ord)
    scores_ord = list(scores_ord)

    rank_width = len(str(len(players_ord)))
    name_width = max((len(p) for p in players_ord), default=0)
    score_width = max((len(str(s)) for s in scores_ord), default=1)
    wins_width = max((len(str(v)) for v in vinte_ord), default=1)
    part_width = max((len(str(p)) for p in partecipate_ord), default=1)

    for i in range(len(players)):
        message = message + "\n<code>{rank:>{rw}}) {name:<{nw}} {score:>{sw}}  [{wins:>{ww}}/{part:>{pw}}]</code>".format(
            rank=i + 1, name=players_ord[i], score=scores_ord[i],
            wins=vinte_ord[i], part=partecipate_ord[i],
            rw=rank_width, nw=name_width, sw=score_width, ww=wins_width, pw=part_width
        )

    return message


def swingRanking(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    total_frigos = db.getNumberOfFrigos(conn)
    players = db.getAllPlayers(conn)
    results = []
    for p in players:
        weekly_games, weekly_wins = db.getWeeklyGamesAndWinsByPlayer(conn, p)
        if sum(weekly_games) < total_frigos * 0.02:
            continue
        swing = logics.calcWinrateVariability(weekly_games, weekly_wins)
        if swing is not None:
            results.append((p, swing))
    db.closeDbConn(conn)

    results.sort(key=lambda x: x[1]['score'], reverse=True)

    message = 'SwingScore Ranking\n(win rate stimato con intervallo di confidenza)\n\n'

    rank_width = len(str(len(results)))
    name_width = _capped_name_width(player for player, _ in results)
    score_width = max((len(str(swing['score'])) for _, swing in results), default=1)

    for i, (player, swing) in enumerate(results):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}} {score:>{sw}} ({mean:.0f}%±{std:.0f})</code>\n".format(
            rank=i + 1, name=_truncate_name(player, name_width), score=swing['score'], mean=swing['mean_wr'], std=swing['true_stdev'],
            rw=rank_width, nw=name_width, sw=score_width
        )
    return message


def svergiconvertersRanking(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    results = []
    total_frigos = db.getNumberOfFrigos(conn)
    min_games = total_frigos * 0.02
    for p in players:
        tentativi, vinte = db.getCessiWinconByPlayer(conn, p)
        if tentativi > 0:
            _, winners_whenPlayed = db.getPlayerInfo(conn, p)
            giocate = len(winners_whenPlayed)
            if giocate < min_games:
                continue
            results.append((p, vinte, tentativi, vinte / tentativi * 100, giocate))
    db.closeDbConn(conn)

    results.sort(key=lambda x: x[3], reverse=True)

    message = 'Svergiconversione Ranking\n(sverginate / frigo cessi winconati — frigo giocate; minimo 2% frigo giocate)\n\n'

    rank_width = len(str(len(results)))
    name_width = _capped_name_width(player for player, _, _, _, _ in results)
    vinte_width = max((len(str(vinte)) for _, vinte, _, _, _ in results), default=1)
    tentativi_width = max((len(str(tentativi)) for _, _, tentativi, _, _ in results), default=1)
    giocate_width = max((len(str(giocate)) for _, _, _, _, giocate in results), default=1)

    for i, (player, vinte, tentativi, perc, giocate) in enumerate(results):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}} {perc:>{pw}.0f}% ({vinte:>{vw}}/{tentativi:>{tw}} — {giocate:>{gw}})</code>\n".format(
            rank=i + 1, name=_truncate_name(player, name_width), perc=perc, vinte=vinte, tentativi=tentativi, giocate=giocate,
            rw=rank_width, nw=name_width, pw=3, vw=vinte_width, tw=tentativi_width, gw=giocate_width
        )
    return message


def svergitryersRanking(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    results = []
    total_frigos = db.getNumberOfFrigos(conn)
    min_games = total_frigos * 0.02
    for p in players:
        tentativi, vinte = db.getCessiWinconByPlayer(conn, p)
        cessi_spawnati = db.getCessiSpawnsByPlayer(conn, p)
        if cessi_spawnati > 0:
            _, winners_whenPlayed = db.getPlayerInfo(conn, p)
            giocate = len(winners_whenPlayed)
            if giocate < min_games:
                continue
            results.append((p, vinte, tentativi, cessi_spawnati, tentativi / cessi_spawnati * 100))
    db.closeDbConn(conn)

    results.sort(key=lambda x: x[4], reverse=True)

    message = 'Svergitentativi Ranking\n(frigo cessi winconati / frigo cessi spawnati, sverginate; minimo 2% frigo giocate)\n\n'

    rank_width = len(str(len(results)))
    name_width = _capped_name_width(player for player, _, _, _, _ in results)
    tentativi_width = max((len(str(tentativi)) for _, _, tentativi, _, _ in results), default=1)
    spawnati_width = max((len(str(cs)) for _, _, _, cs, _ in results), default=1)
    vinte_width = max((len(str(vinte)) for _, vinte, _, _, _ in results), default=1)

    for i, (player, vinte, tentativi, cessi_spawnati, perc) in enumerate(results):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}} {perc:>{pw}.0f}% ({tentativi:>{tw}}/{cs:>{cw}}, {vinte:>{vw}})</code>\n".format(
            rank=i + 1, name=_truncate_name(player, name_width), perc=perc, tentativi=tentativi, cs=cessi_spawnati, vinte=vinte,
            rw=rank_width, nw=name_width, pw=3, tw=tentativi_width, cw=spawnati_width, vw=vinte_width
        )
    return message


def edginessRanking(db_path, fmt='champ'):
    '''Edginess Ranking: quanto un giocatore la tira lunga scegliendo wincon
    fuori dal coro. Per ogni wincon (spawns.winconato=1) di un giocatore:
      - se al momento del tentativo l'animale era un "cesso" (mai vinto prima),
        bonus fisso EDGY_CESSO_BONUS (a prescindere dal fatto che poi vinca o no,
        vedi db.getCessiWinconByPlayer/tentativi);
      - altrimenti bonus/malus in base a quanto quell'animale è winconato in
        generale: popolarità = (volte winconato da chiunque) * (giocatori distinti
        che lo hanno winconato), normalizzata sul massimo osservato. Popolarità
        bassa -> vicino a +EDGY_RARE_BASE, popolarità alta -> vicino a
        -EDGY_POPULAR_PENALTY_MAX (unica formula continua, niente doppio conteggio
        con il bonus cesso).
    Il punteggio totale è renormalizzato sul numero di frigo giocate (serve un
    minimo di almeno il 2% delle frigo registrate per entrare in classifica).'''
    conn = db.openDbConn(db_path, fmt)

    popularity = {}
    max_popularity = 0
    for mon, wincon_cnt, distinct_players in db.getWinconPopularityForAllMons(conn):
        pop = wincon_cnt * distinct_players
        popularity[mon] = pop
        max_popularity = max(max_popularity, pop)

    players = db.getAllPlayers(conn)
    total_frigos = db.getNumberOfFrigos(conn)
    results = []
    for p in players:
        _, winners_whenPlayed = db.getPlayerInfo(conn, p)
        games = len(winners_whenPlayed)
        if not games or games < total_frigos * 0.02:
            continue

        cesso_tentativi, _ = db.getCessiWinconByPlayer(conn, p)
        cesso_score = cesso_tentativi * EDGY_CESSO_BONUS

        pop_score = 0.0
        for mon, wincon_cnt in db.getWinconedMonsByPlayer(conn, p):
            pop_norm = popularity.get(mon, 0) / max_popularity if max_popularity else 0
            pop_score += wincon_cnt * (EDGY_RARE_BASE - EDGY_POPULAR_PENALTY_MAX * pop_norm)

        edginess = (cesso_score + pop_score) / games
        results.append((p, edginess, cesso_tentativi, games))
    db.closeDbConn(conn)

    results.sort(key=lambda x: x[1], reverse=True)

    message = 'Edginess Ranking\n(edginess score, cessi winconati)\n\n'

    rank_width = len(str(len(results)))
    name_width = _capped_name_width(player for player, _, _, _ in results)
    cesso_width = max((len(str(c)) for _, _, c, _ in results), default=1)
    games_width = max((len(str(g)) for _, _, _, g in results), default=1)

    for i, (player, edginess, cesso_tentativi, games) in enumerate(results):
        message = message + "<code>{rank:>{rw}}) {name:<{nw}} {edginess:>6.1f} ({cesso:>{cw}})</code>\n".format(
            rank=i + 1, name=_truncate_name(player, name_width), edginess=edginess*10, cesso=cesso_tentativi, games=games,
            rw=rank_width, nw=name_width, cw=cesso_width, gw=games_width
        )
    return message


def shinyStats(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    top_player = None
    top_similarity = 0
    for candidate in db.getAllPlayers(conn):
        similarity = difflib.SequenceMatcher(a=player.lower(), b=candidate.lower()).ratio()
        if similarity > 0.7 and similarity > top_similarity:
            top_player = candidate
            top_similarity = similarity

    if not top_player:
        db.closeDbConn(conn)
        return 'chi cazz\'è <code>{}</code> oh'.format(html.escape(player))

    total, winconed, wins = db.getShinyStatsByPlayer(conn, top_player)
    wins_with_links = db.getShinyWinsByPlayer(conn, top_player)
    db.closeDbConn(conn)
    total, winconed, wins = total or 0, winconed or 0, wins or 0
    message = '<b>Shiny di {}</b>\nSpawnati: <code>{}</code>\nWinconati: <code>{}</code>\nVittorie con shiny: <code>{}</code>'.format(
        html.escape(top_player), total, winconed, wins
    )
    if wins_with_links:
        message += '\n\nVittorie:'
        for frigo, pokemon, link in wins_with_links:
            pokemon = html.escape(pokemon)
            if link:
                match = '<a href="{}">#{} - {}</a>'.format(html.escape(link, quote=True), frigo, pokemon)
            else:
                match = '#{} - {}'.format(frigo, pokemon)
            message += '\n' + match
    return message


def shinyWins(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    wins = db.getShinyWins(conn)
    db.closeDbConn(conn)
    if not wins:
        return 'Ancuna vittoria con shiny registrata, che fortuna sprecata.'

    message = 'Vittorie registrate con un Pokémon shiny:\n'
    for frigo, player, pokemon, link in wins:
        row = 'Frigo #{} — {} con {}'.format(frigo, html.escape(player), html.escape(pokemon))
        if link:
            row = '<a href="{}">{}</a>'.format(html.escape(link, quote=True), row)
        message += '\n' + row
    return message


def spawnRanking(animale, db_path, min_games=0, fmt='champ'):
    '''Top 3 giocatori per numero di spawn e percentuale, con filtro opzionale sulle frigo giocate.'''
    conn = db.openDbConn(db_path, fmt)
    top_pokemon = None
    top_similarity = 0
    for candidate in db.getAllMons(conn):
        similarity = difflib.SequenceMatcher(a=animale.lower(), b=candidate.lower()).ratio()
        if similarity > 0.7 and similarity > top_similarity:
            top_pokemon = candidate
            top_similarity = similarity

    if not top_pokemon:
        db.closeDbConn(conn)
        return "non mi risulta che qualcosa chiamato <code>{}</code> abbia mai solcato i palchi".format(
            html.escape(animale)
        )

    stats = db.getPokemonSpawnStatsByPlayer(conn, top_pokemon)
    db.closeDbConn(conn)
    stats = [row for row in stats if row[2] >= min_games]
    if not stats:
        if min_games:
            return 'Nessun giocatore ha fatto almeno {} frigo.'.format(min_games)
        return 'Nessuno ha mai spawnato {}'.format(html.escape(top_pokemon))

    results = [
        (player, count, games_with_spawn, player_games,
         games_with_spawn * 100 / player_games if player_games else 0)
        for player, count, player_games, games_with_spawn in stats
    ]
    message = '<b>Top spawn di {}</b>'.format(html.escape(top_pokemon))
    if min_games:
        message += ' (minimo {} frigo giocate dal player)'.format(min_games)
    message += '\n'
    total_spawns = sum(count for _, count, _, _ in stats)
    for title, sort_index in (('Numero assoluto ({})'.format(total_spawns), 1), ('Percentuale', 4)):
        ordered = sorted(results, key=lambda row: row[sort_index], reverse=True)
        message += '\n{}:\n'.format(title)
        for player, count, games_with_spawn, player_games, rate in ordered[:3]:
            value = count if sort_index == 1 else rate
            better = sum(1 for row in results if row[sort_index] > value)
            rank_label = _ordinal(better + 1)
            if sum(1 for row in results if row[sort_index] == value) > 1:
                rank_label = 't-{}'.format(rank_label)
            message += '<code>{}) {} — {}</code>\n'.format(
                rank_label, html.escape(player),
                '{} spawn'.format(count)
                if sort_index == 1
                else '{:.2f}% ({}/{})'.format(rate, games_with_spawn, player_games)
            )
    return message.rstrip()


def coppia(player, pokemon, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    conn = db.openDbConn(db_path, fmt)

    top_player = None
    top_player_similarity = 0
    for candidate in db.getAllPlayers(conn):
        similarity = difflib.SequenceMatcher(a=player.lower(), b=candidate.lower()).ratio()
        if similarity > 0.7 and similarity > top_player_similarity:
            top_player = candidate
            top_player_similarity = similarity

    top_pokemon = None
    top_pokemon_similarity = 0
    for candidate in db.getAllMons(conn):
        similarity = difflib.SequenceMatcher(a=pokemon.lower(), b=candidate.lower()).ratio()
        if similarity > 0.7 and similarity > top_pokemon_similarity:
            top_pokemon = candidate
            top_pokemon_similarity = similarity

    if not top_player:
        db.closeDbConn(conn)
        return "chi cazz'è <code>{}</code> oh".format(html.escape(player))
    if not top_pokemon:
        db.closeDbConn(conn)
        return "che animale è <code>{}</code> oh".format(html.escape(pokemon))

    spawn_count, wins_count, wincon_count, games_played, first_spawn, last_spawn, replay = \
        db.getPlayerPokemonStats(conn, top_player, top_pokemon)
    spawn_stats = db.getPokemonSpawnStatsByPlayer(conn, top_pokemon)
    spawn_counts = [row[1] for row in spawn_stats]
    spawn_rates = [row[1] * 100 / row[2] if row[2] else 0 for row in spawn_stats]
    db.closeDbConn(conn)

    player_name = html.escape(top_player)
    pokemon_name = html.escape(top_pokemon)
    message = '<b>{} + {}</b>\n\n'.format(player_name, pokemon_name)
    spawn_rate = spawn_count * 100 / games_played if games_played else 0
    if spawn_rate > 0:
        spawn_count_rank = _formatRank(spawn_count, spawn_counts)
        spawn_rate_rank = _formatRank(spawn_rate, spawn_rates)
        message += 'Spawn totali: <code>{}</code>{} (<code>{:.2f}%</code>{})\n'.format(
            spawn_count, spawn_count_rank, spawn_rate, spawn_rate_rank
        )
        message += 'Win (su winconate): <code>{}/{}</code>\n'.format(wins_count, wincon_count)

    if first_spawn and spawn_count > 1:
        message += '\nPrimum spawn: frigo <code>#{}</code> ({})\n'.format(
            first_spawn[0], html.escape(first_spawn[1] or 'data n/d')
        )
        message += 'Ultimo spawn: frigo <code>#{}</code> ({})'.format(
            last_spawn[0], html.escape(last_spawn[1] or 'data n/d')
        )
    elif spawn_count == 1:
        message += '\nUnico spawn: frigo <code>#{}</code> ({})\n'.format(
            first_spawn[0], html.escape(first_spawn[1] or 'data n/d')
            )
    else:
        message += f'Mai spawnato con {player_name}'

    if replay:
        sverginata_frigo, sverginata_link = replay
        if sverginata_link:
            message += '\n\n→ Sverginato: <a href="{}">#{}</a>'.format(
                html.escape(sverginata_link, quote=True), sverginata_frigo
            )
        else:
            message += '\n\n→ Sverginato: <code>#{}</code>'.format(sverginata_frigo)
    return message


def wins_animale(animale, path, fmt='champ'):
    conn = db.openDbConn(path, fmt)
    mons = db.getAllMons(conn)
    top_similar = None
    top_similitude = 0
    for m in mons:
        seq = difflib.SequenceMatcher(a=animale.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non mi risulta che qualcosa chiamato {} abbia mai solcato i palchi".format(animale)

    winners, wins = db.getWinsPkmn(conn, top_similar)

    n_last_spawn=db.getSinceHowManyFrigosSpawn(conn, top_similar)

    spawn_message='\n\nApparso letteralmente nell\'ultima frigo giocata' if n_last_spawn==0 else '\n\nNon si vede in giro da <code>{}</code> frigo'.format(n_last_spawn)

    spawns_count, wins_count = db.getSpawnsWithWinsOfPokemon(conn, top_similar)
    wincon_count = db.getWinconCountForPokemon(conn, top_similar)
    wincon_message = '\n\nWinconato <code>{}</code> volte'.format(wincon_count)
    affettiva_player, affettiva_wincon_cnt, affettiva_spawn_cnt = db.getTopWinconizerForMon(conn, top_similar)
    prediletta_player, prediletta_wincon_cnt, prediletta_spawn_cnt = db.getMostFrequentWinconizerForMon(conn, top_similar)

    if affettiva_player and affettiva_player == prediletta_player:
        wincon_message = wincon_message + '\nWincon affettiva e prediletta di {} (<code>{:.1f}%</code>, <code>{}/{}</code>)'.format(
            affettiva_player, affettiva_wincon_cnt / affettiva_spawn_cnt * 100, affettiva_wincon_cnt, affettiva_spawn_cnt
        )
    else:
        if affettiva_player:
            wincon_message = wincon_message + '\nWincon maggiormente affettiva per {} (<code>{:.1f}%</code>, <code>{}/{}</code>)'.format(
                affettiva_player, affettiva_wincon_cnt / affettiva_spawn_cnt * 100, affettiva_wincon_cnt, affettiva_spawn_cnt
            )
        if prediletta_player:
            wincon_message = wincon_message + '\nWincon prediletta maggiormente da {} (<code>{}/{}</code>)'.format(
                prediletta_player, prediletta_wincon_cnt, prediletta_spawn_cnt
            )
    if len(wins) == 0:
        db.closeDbConn(conn)
        return 'Sto cesso di {} non ha mai vinto una sebbene sia spawnato in almeno <code>{}</code> frigo'.format(top_similar,
                                                                                                     spawns_count)+wincon_message+spawn_message

    message = "Vittorie di {}: <code>{}</code>\n\n".format(top_similar, sum(wins))
    for w in range(len(winners)):
        message = message + "<code>{}</code> con {}\n".format(wins[w], winners[w])

    message = message + '\nSu <code>{}</code> spawn registrati ha vinto <code>{}</code> volte'.format(spawns_count, wins_count)

    sverginatore, sverginata_progr = db.getFirstWinnerOfMon(conn, top_similar)
    if sverginatore:
        message = message + '\n\nSverginato da {}, frigo <code>#{}</code>'.format(sverginatore, sverginata_progr)

    message = message + wincon_message
    message =message +spawn_message
    db.closeDbConn(conn)
    return message


def _ordinal(n):
    if 10 <= n % 100 <= 20:
        suffix = 'th'
    else:
        suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return '{}{}'.format(n, suffix)


def _formatRank(value, all_values):
    better = sum(1 for v in all_values if v > value)
    rank = better + 1
    tied = sum(1 for v in all_values if v == value) > 1
    label = _ordinal(rank)
    if tied:
        label = 't-{}'.format(label)
    medal = {1: '🥇 ', 2: '🥈 ', 3: '🥉 '}.get(rank, '') if not tied else ''
    return ' [{}{}]'.format(medal, label)


def playerCard(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    total_frigos_from_reg = db.getNumberOfFrigos(conn, from_reg=True)
    if not db.getPlayerInfo(conn, top_similar)[1]:
        db.closeDbConn(conn)
        return '{} non ha ancora giocato nessuna frigo qui'.format(top_similar)

    all_wins = []
    all_winrates = []
    all_marvwr = []
    all_swing = []
    all_animali_unici = []
    all_cessi_wr = []
    eligible_for_rankings = {}

    num_wins = winners_whenPlayed = winsWhenPlayed = winrate_perc = None
    marvWr = animali_unici = winrate_variability = None
    cessi_tentativi = cessi_vinte = None

    total_games_threshold = db.getNumberOfFrigos(conn) * 0.02
    for p in players:
        p_num_wins, p_winners_whenPlayed = db.getPlayerInfo(conn, p)
        p_winsWhenPlayed = sum(1 for winner in p_winners_whenPlayed if winner == p)
        p_winrate = (p_winsWhenPlayed / len(p_winners_whenPlayed)) * 100 if len(p_winners_whenPlayed) > 0 else 0
        p_marvwr = logics.calcMarvWr(len(p_winners_whenPlayed), p_winsWhenPlayed, total_frigos_from_reg)
        p_animali_unici, _ = db.getUnicumByPlayer(conn, p)
        p_weekly_games, p_weekly_wins = db.getWeeklyGamesAndWinsByPlayer(conn, p)
        p_swing = logics.calcWinrateVariability(p_weekly_games, p_weekly_wins)
        p_cessi_tentativi, p_cessi_vinte = db.getCessiWinconByPlayer(conn, p)

        all_wins.append(p_num_wins)
        all_marvwr.append(p_marvwr)
        all_animali_unici.append(len(p_animali_unici))
        eligible_for_rankings[p] = len(p_winners_whenPlayed) >= total_games_threshold
        if eligible_for_rankings[p]:
            all_winrates.append(p_winrate)
            if p_swing is not None:
                all_swing.append(p_swing['score'])
            if p_cessi_tentativi > 0:
                all_cessi_wr.append(p_cessi_vinte / p_cessi_tentativi * 100)

        if p == top_similar:
            num_wins = p_num_wins
            winners_whenPlayed = p_winners_whenPlayed
            winsWhenPlayed = p_winsWhenPlayed
            winrate_perc = p_winrate
            marvWr = p_marvwr
            animali_unici = p_animali_unici
            winrate_variability = p_swing
            cessi_tentativi = p_cessi_tentativi
            cessi_vinte = p_cessi_vinte

    num_distinct_pk = db.getDistinctPokeByPlayer(conn, top_similar)
    player_is_eligible = eligible_for_rankings[top_similar]

    def player_rank(value, ranked_values):
        return _formatRank(value, ranked_values) if player_is_eligible else ' (*)'

    message = f"<b>{top_similar}</b>\n\n"
    message = message + 'Frigo vinte overall <code>{}</code>{}\n'.format(num_wins, player_rank(num_wins, all_wins))
    message = message + 'Winrate <code>{0:.2f}%</code>{1} '.format(winrate_perc, player_rank(winrate_perc, all_winrates))

    message = message + '(<code>{}</code>/<code>{}</code> su <code>{}</code> registrate)\n'.format(
        winsWhenPlayed, len(winners_whenPlayed), db.getNumFrigoWithPlayersSpecified(conn)
    )

    message = message + 'MarvWr Score: <code>{}</code>{} '.format(marvWr, player_rank(marvWr, all_marvwr))

    if winrate_variability is None:
        message = message + '\n→ SwingScore: n/d (dati non sufizienti)\n'
    else:
        message = message + '\n→ SwingScore: <code>{}</code>{} (EWR <code>{:.1f}%</code> ± <code>{:.1f}</code>)\n'.format(
            winrate_variability['score'], player_rank(winrate_variability['score'], all_swing),
            winrate_variability['mean_wr'], winrate_variability['true_stdev']
        )

    message = message + '\nDistinto al <code>{0:.1f}%</code>'.format(num_distinct_pk * 100 / num_wins if num_wins else 0)
    message = message + ' con <code>{}</code> distinti animali\n'.format(num_distinct_pk)
    message = message + 'Animali Unici: <code>{}</code>{}\n'.format(
        len(animali_unici), player_rank(len(animali_unici), all_animali_unici)
    )

    if cessi_tentativi == 0:
        message = message + 'Svergiconversione: n/d (e quando mai ci ha provato)\n\n'
    else:
        cessi_wr = cessi_vinte / cessi_tentativi * 100
        message = message + 'Svergiconversione: <code>{0:.1f}%</code>{1} (<code>{2}</code> su <code>{3}</code> tentativi)\n\n'.format(
            cessi_wr, player_rank(cessi_wr, all_cessi_wr), cessi_vinte, cessi_tentativi
        )

    affettiva_mon, affettiva_wincon_cnt, affettiva_spawn_cnt = db.getPreferredWinconByPlayer(conn, top_similar)
    prediletta_mon, prediletta_wincon_cnt, prediletta_spawn_cnt = db.getMostWinconedByPlayer(conn, top_similar)

    if affettiva_mon and affettiva_mon == prediletta_mon:
        message = message + 'Wincon affettiva e prediletta: {} <code>{:.1f}%</code> (<code>{}</code>/<code>{}</code>)\n'.format(
            affettiva_mon, affettiva_wincon_cnt / affettiva_spawn_cnt * 100, affettiva_wincon_cnt, affettiva_spawn_cnt
        )
    else:
        if affettiva_mon:
            message = message + 'Wincon affettiva: {} <code>{:.1f}%</code> (<code>{}</code>/<code>{}</code>)\n'.format(
                affettiva_mon, affettiva_wincon_cnt / affettiva_spawn_cnt * 100, affettiva_wincon_cnt, affettiva_spawn_cnt
            )
        if prediletta_mon:
            message = message + 'Wincon prediletta: {} (<code>{}</code>/<code>{}</code>)\n'.format(
                prediletta_mon, prediletta_wincon_cnt, prediletta_spawn_cnt
            )

    pk, cnts = db.getMostPokeWinnerByPlayer(conn, top_similar)
    db.closeDbConn(conn)

    cnt_i = cnts[0] if cnts else 0
    message = message + "\nAmici Vincenti:\n\t\t[<code>{}</code>]: ".format(cnt_i)

    for i in range(len(pk)):
        if i < 10:
            if cnts[i] < cnt_i:
                cnt_i = cnts[i]
                message = message[:-2]
                message = message + "\n\t\t[<code>{}</code>]: ".format(cnt_i)
                message = message + "{}, ".format(pk[i])
            else:
                message = message + "{}, ".format(pk[i])

    if 'Amici Vincenti' in message:
        message = message[:-2]
    
    if not player_is_eligible:
        message += '\n<i>*quota minima di frigo per i ranking non raggiunta</i>'
    
    return message


def pokewinners(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    pks, cnts = db.getMostPokeWinnerByPlayer(conn, top_similar)
    db.closeDbConn(conn)

    if not pks:
        return "{} non ha mai vinto una frigo, scarsismo".format(top_similar)

    cnt_i = cnts[0]
    message = "<b>{}</b> ha trionfato con codesti animali:\n\n\t\t[<code>{}</code>]: ".format(top_similar, cnt_i)
    for i in range(len(pks)):
        if cnts[i] < cnt_i:
            cnt_i = cnts[i]
            message = message[:-2]
            message = message + "\n\t\t[<code>{}</code>]: ".format(cnt_i)
            message = message + "{}, ".format(pks[i])
        else:
            message = message + "{}, ".format(pks[i])
    message = message[:-2]
    return message


def predilette(player, db_path, limit=10, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    top = db.getTopMostWinconedByPlayer(conn, top_similar, limit)
    db.closeDbConn(conn)

    if not top:
        return "{} non ha mai winconato nulla?".format(top_similar)

    message = "<b>{}</b> - top {} wincon predilette (per numero di volte):\n".format(top_similar, len(top))

    display_names = [_truncate_name_with_dot(mon) for mon, _, _ in top]

    rank_width = len(str(len(top)))
    name_width = max((len(name) for name in display_names), default=0)
    cnt_width = max((len(str(wincon_cnt)) for _, wincon_cnt, _ in top), default=1)

    for i, ((mon, wincon_cnt, spawn_cnt), name) in enumerate(zip(top, display_names)):
        wr = wincon_cnt / spawn_cnt * 100
        message = message + "\n<code>{rank:>{rw}}) {name:<{nw}} {cnt:>{cw}} ({wr:>3.0f}%)</code>".format(
            rank=i + 1, name=name, cnt=wincon_cnt, wr=wr,
            rw=rank_width, nw=name_width, cw=cnt_width
        )
    return message


def affettive(player, db_path, limit=10, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    top = db.getTopPreferredWinconsByPlayer(conn, top_similar, limit)
    db.closeDbConn(conn)

    if not top:
        return "{} non ha mai winconato nulla, scarsismo".format(top_similar)

    message = "<b>{}</b> - top {} wincon affettive (per percentuale):\n".format(top_similar, len(top))

    display_names = [_truncate_name_with_dot(mon) for mon, _, _ in top]

    rank_width = len(str(len(top)))
    name_width = max((len(name) for name in display_names), default=0)
    cnt_width = max((len(str(wincon_cnt)) for _, wincon_cnt, _ in top), default=1)
    spawn_width = max((len(str(spawn_cnt)) for _, _, spawn_cnt in top), default=1)

    for i, ((mon, wincon_cnt, spawn_cnt), name) in enumerate(zip(top, display_names)):
        wr = wincon_cnt / spawn_cnt * 100
        message = message + "\n<code>{rank:>{rw}}) {name:<{nw}} {wr:>3.0f}% ({cnt:>{cw}}/{spawn:>{sw}})</code>".format(
            rank=i + 1, name=name, wr=wr, cnt=wincon_cnt, spawn=spawn_cnt,
            rw=rank_width, nw=name_width, cw=cnt_width, sw=spawn_width
        )
    return message

def secchezza(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    # secchezza=db.getNumberOfFrigos(conn)-db.getLastWinnedFrigo(conn,top_similar)
    secchezza = db.getNumberPartecipiedSinceLastWin(conn, top_similar)
    last = db.getLastPartecipiedFrigo(conn, top_similar)
    if not last:
        return 'non gioca da indefinite frigo'
    else:
        notgame = db.getNumberOfFrigosAfter(conn, last)
    if not db.getPlayerInfo(conn, top_similar)[0]:
        message = '{} non ha ancora mai vinto in <code>{}</code> frigo giocate\n'.format(top_similar, secchezza)
    elif secchezza == 0:
        message = "il porco ha vinto l'ultima frigo che ha giocato\n"
    else:
        message = '{} non vince da <code>{}</code> frigo giocate\n'.format(top_similar, secchezza)
    message = message + 'ultima frigo giocata <code>{}</code> frigo fa\n'.format(notgame)

    w = db.getActualWeek(conn)
    num_in_week = db.getPartecipiedAtWeek(conn, w, top_similar)
    message = message + 'Frigo giocate in settimana: <code>{}</code>'.format(num_in_week)
    db.closeDbConn(conn)
    return message


def tagger(db_path):
    conn = db.openDbConn(db_path)
    tags = db.getTagLastPartecipiers(conn)
    db.closeDbConn(conn)
    message = ''
    for t in tags:
        if not t:
            continue
        message = message + '{} '.format(t)
    return message + 'frigo'


def frigoFrequency(db_path, n_weeks=None, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    w, f = db.getNumberOfFrigoPerWeek(conn)
    current_week = db.getActualWeek(conn)
    week_start_dates = db.getWeekStartDates(conn)
    week_durations = db.getWeekDurations(conn)
    db.closeDbConn(conn)
    # niente date/durate di settimane precedenti alla prima giocata nel formato
    first_week = min(w, default=current_week)
    week_start_dates = [row for row in week_start_dates if row[0] >= first_week]
    week_durations = [row for row in week_durations if row[0] >= first_week]
    save_path = r'frequenza.png'
    graph.save_hist(
        w, f, save_path, current_week=current_week,
        week_start_dates=week_start_dates, week_durations=week_durations,
        n_weeks=n_weeks,
    )
    return save_path


def frigoDailyFrequency(db_path, n_days=7, fmt='champ'):
    today = datetime.now().date()
    start_date = today - timedelta(days=n_days - 1)
    conn = db.openDbConn(db_path, fmt)
    rows = db.getNumberOfFrigoPerDay(conn, start_date)
    db.closeDbConn(conn)

    counts = {
        datetime.strptime(day, '%Y-%m-%d').date(): count
        for day, count in rows
    }
    days = [start_date + timedelta(days=i) for i in range(n_days)]
    values = [counts.get(day, 0) for day in days]
    save_path = 'frequenza_giornaliera.png'
    graph.save_daily_hist(days, values, save_path)
    return save_path


def closeWeek(db_path, fmt=None):
    conn = db.openDbConn(db_path)
    data_today = datetime.now().strftime('%d/%m/%y')
    actual_w = db.getActualWeek(conn)
    db.setFormat(conn, fmt or db.getWeekFormat(conn, actual_w))
    dt_start_actual_week,x=db.getWeekInfo(conn,actual_w)

    # durata week in giorni
    durata_giorni = days_difference = (datetime.now() - datetime.strptime(dt_start_actual_week, "%d/%m/%y")).days


    db.closeweek(conn, actual_w, data_today)

    if not db.getPlayerLeaderboard(conn, week=actual_w)[0]:
        db.newweek(conn, actual_w + 1, data_today)
        db.closeDbConn(conn)
        return '🔴 Chiusa settimana <code>{}</code>: non si è frigato, niente califfo'.format(actual_w)

    # Count unicums before the transition: closeweek marks the old week ended,
    # but does not itself change match history, so compare against state before
    # applying any close-week bookkeeping that could affect these counts.
    players_all = db.getAllPlayers(conn)
    unicums_before = {
        player for player in players_all
        if db.getUnicumByPlayer(conn, player)[0]
    }

    # dump calippo
    players, vinte, partecipate = db.getPlayerLeaderboard(conn, week=actual_w)

    cessi, sverginatori = db.getUniciVincentiInWeek(conn, week=actual_w)

    calippo = players[0]
    for i in range(1, len(players)):
        if vinte[i] == vinte[0] and partecipate[i] == partecipate[0]:
            calippo = calippo + '-' + players[i]

    db.insertCalippo(conn, actual_w, calippo, vinte[0])

    db.newweek(conn, actual_w + 1, data_today)

    unicums_lost = [
        player for player in players_all
        if player in unicums_before and not db.getUnicumByPlayer(conn, player)[0]
    ]

    # most pig
    most_pig = players[0]
    most_pig_score = 0
    most_thin = players[0]
    most_thin_score = 10000
    for i in range(len(players)):
        score_i = vinte[i] * 4 - (partecipate[i] - vinte[i])
        if score_i > most_pig_score:
            most_pig = players[i]
            most_pig_score = score_i
        if score_i <= most_thin_score:
            most_thin = players[i]
            most_thin_score = score_i

    # who smiles
    players_tot, vinte_tot, partecipate_tot = db.getPlayerLeaderboard(conn, only_from_reg=True)
    who_smile = players[0]
    who_not_smile = players[0]
    max_increment = 0
    min_increment = 50000
    for i in range(len(players)):
        i_tot = players_tot.index(players[i])
        score_old = logics.calcMarvWr(partecipate_tot[i_tot] - partecipate[i], vinte_tot[i_tot] - vinte[i],
                                      sum(vinte_tot) - sum(vinte))
        score_now = logics.calcMarvWr(partecipate_tot[i_tot], vinte_tot[i_tot], sum(vinte_tot))
        score_diff = score_now - score_old
        if score_diff > max_increment:
            max_increment = score_diff
            who_smile = players[i]
        if score_diff < min_increment:
            min_increment = score_diff
            who_not_smile = players[i]
    message = '🔴 Chiusa settimana <code>{}</code>\n\n'.format(actual_w)
    message = message + '👳 Califfa {} con <code>{}</code> vittorie\n\n'.format(calippo, vinte[0])
    message = message + '🐖 Porco di settimana: {} (<code>{}</code> su <code>{}</code>)\n'.format(most_pig, vinte[players.index(most_pig)],
                                                                      partecipate[players.index(most_pig)])
    message = message + '🤏 Il più rachitico: {} (<code>{}</code> su <code>{}</code>)\n\n'.format(most_thin, vinte[players.index(most_thin)],
                                                                      partecipate[players.index(most_thin)])
    message = message + '😆 E in tutto ciò chi ride?\n'
    message = message + '¬ Di certo non {} (<code>{}</code> MarvWr points)\n'.format(who_not_smile, min_increment)
    message = message + '¬ Tendenzialmente ride {} (+<code>{}</code> MarvWr points)\n\n'.format(who_smile, max_increment)

    if len(cessi) > 0:
        message = message + '🔞 Sono stati sverginati <code>{}</code> cessi, principalmente da {}\n\n'.format(
            len(list(set(cessi))), joks.str_sverg(sverginatori))
    else:
        message = message + '🔞 Nessun cesso è stato sverginato\n\n'

    message = message + '🧊 La settimana è durata <code>{}</code> giorni e si è frigato per un ammontare complessivo di <code>{}</code> frigo, '.format(durata_giorni,sum(vinte))
    f_per_day=sum(vinte)/max(durata_giorni, 1)
    message = message + 'per una media {} '.format(joks.commentoMedia(f_per_day))
    message = message + 'di <code>{0:.2f}</code> frigo al giorno\n\n'.format(f_per_day)
    # il confronto sul ritmo di gioco conta tutte le frigo, di qualunque formato
    start_date_week_prec,end_date_week_prec=db.getWeekInfo(conn,actual_w-1)
    durata_giorni_week_prec =  (datetime.strptime(end_date_week_prec, "%d/%m/%y") - datetime.strptime(start_date_week_prec, "%d/%m/%y")).days
    f_per_day_prec = db.getNumberOfFrigosAllFormatsAtWeek(conn, actual_w-1) / max(durata_giorni_week_prec, 1)

    differenziale = (f_per_day - f_per_day_prec)
    if differenziale>=0:
        message = message + '📊+<code>{0:.2f}</code> frigo al giorno '.format(differenziale)
    else:
        message = message + '📊<code>{0:.2f}</code> frigo al giorno '.format(differenziale)
    message = message + 'rispetto a settimana <code>{}</code>\n\n'.format(actual_w - 1)
    message = message + '👟 Maggior contribuente: {} (<code>{}</code>)'.format(players[partecipate.index(max(partecipate))],
                                                                      max(partecipate))

    for player in unicums_lost:
        message += '\n\nIl povero frigante a nome di {} è stato condannato all’oblio perdendo ogni unicum 👋'.format(player)

    db.closeDbConn(conn)
    return message


def LadronePlayer(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similarity = 0
    for known_player in players:
        ratio = difflib.SequenceMatcher(a=player.lower(), b=known_player.lower()).ratio()
        if ratio > 0.7 and ratio > top_similarity:
            top_similar = known_player
            top_similarity = ratio

    if not top_similar:
        db.closeDbConn(conn)
        return 'non conosco questo {}'.format(html.escape(player))

    stolen = db.getStolenUnicumsByPlayer(conn, top_similar)
    db.closeDbConn(conn)
    if not stolen:
        return '{} non ha rubato nessun unicum, per ora'.format(html.escape(top_similar))

    by_owner = {}
    for owner, pokemon in stolen:
        by_owner.setdefault(owner, []).append(pokemon)

    message = 'Unicum rubati da <b>{}</b>:'.format(html.escape(top_similar))
    for owner, pokemon in sorted(by_owner.items(), key=lambda item: (-len(item[1]), item[0].casefold())):
        message += '\n\n<b>{} ({})</b>: {}'.format(
            html.escape(owner), len(pokemon), ', '.join(html.escape(mon) for mon in pokemon)
        )
    return message


def LadratoPlayer(player, db_path, fmt='champ'):
    """List a player's Pokémon that were once unicum and who stole each one."""
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similarity = 0
    for known_player in players:
        ratio = difflib.SequenceMatcher(a=player.lower(), b=known_player.lower()).ratio()
        if ratio > 0.7 and ratio > top_similarity:
            top_similar = known_player
            top_similarity = ratio

    if not top_similar:
        db.closeDbConn(conn)
        return 'non conosco questo {}'.format(html.escape(player))

    stolen = db.getStolenUnicumsFromPlayer(conn, top_similar)
    db.closeDbConn(conn)
    if not stolen:
        return '{} non gli hanno ancora rubato nessun unicum'.format(html.escape(top_similar))

    by_thief = {}
    for thief, pokemon in stolen:
        by_thief.setdefault(thief, []).append(pokemon)

    message = 'Unicum rubati a <b>{}</b>:'.format(html.escape(top_similar))
    for thief, pokemon in sorted(by_thief.items(), key=lambda item: (-len(item[1]), item[0].casefold())):
        message += '\n\n<b>{} ({})</b>: {}'.format(
            html.escape(thief), len(pokemon), ', '.join(html.escape(mon) for mon in pokemon)
        )
    return message


def LadderLadrismo(db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    results = db.getStolenUnicumCounts(conn)
    db.closeDbConn(conn)

    total = sum(count for _, count in results)
    message = 'Ladrismo — unicum rubati (<code>{}</code>)\n'.format(total)
    if not results:
        return message + '\nAncora nessun furto: che gruppo di onesti (o di scarsi).'

    rank_width = len(str(len(results)))
    name_width = max(len(player) for player, _ in results)
    count_width = max(len(str(count)) for _, count in results)
    for rank, (player, count) in enumerate(results, 1):
        message += '\n<code>{:>{}}) {:<{}} {:>{}}</code>'.format(
            rank, rank_width, html.escape(player), name_width, count, count_width
        )
    return message


def LadderUnici(db_path, fmt='champ'):
    c = db.openDbConn(db_path, fmt)

    players, unici = db.UnicumLadder(c)
    db.closeDbConn(c)

    message = 'Wins con animali unici (<code>{}</code>)\n'.format(sum(unici))

    rank_width = len(str(len(players)))
    name_width = max((len(p) for p in players), default=0)
    unici_width = max((len(str(u)) for u in unici), default=1)

    for i in range(len(players)):
        message = message + '\n<code>{rank:>{rw}}) {name:<{nw}} {unici:>{uw}}</code>'.format(
            rank=i + 1, name=players[i], unici=unici[i],
            rw=rank_width, nw=name_width, uw=unici_width
        )

    return message


def SverginatiPlayer(player, db_path, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(conn)
    top_similar = None
    top_similitude = 0
    for known_player in players:
        ratio = difflib.SequenceMatcher(a=player.lower(), b=known_player.lower()).ratio()
        if ratio > 0.7 and ratio > top_similitude:
            top_similar = known_player
            top_similitude = ratio

    if not top_similar:
        db.closeDbConn(conn)
        return "non conosco questo {}".format(player)

    sverginati = db.getSverginatiByPlayer(conn, top_similar)
    player_sverginati_count = len(sverginati)
    sverginati_counts = [
        len(db.getSverginatiByPlayer(conn, known_player)) for known_player in players
    ]
    sverginati_rank = _formatRank(
        player_sverginati_count,
        sverginati_counts
    )
    unici, _ = db.getUnicumByPlayer(conn, top_similar)
    unici = set(unici)
    ritenuti_percent = len(unici) * 100 / player_sverginati_count if player_sverginati_count else 0
    ritenuti_percents = []
    for known_player in players:
        known_sverginati = db.getSverginatiByPlayer(conn, known_player)
        known_unici, _ = db.getUnicumByPlayer(conn, known_player)
        known_percent = len(set(known_unici)) * 100 / len(known_sverginati) if known_sverginati else 0
        ritenuti_percents.append(known_percent)
    ritenuti_rank = _formatRank(ritenuti_percent, ritenuti_percents)
    marker = "✡" if top_similar.lower() == "ilfato" else "✽"
    pokemon = ["{} {}".format(mon, marker) if mon in unici else mon for mon in sverginati]

    if not pokemon:
        message = "{} non ha sverginato nessun Pokémon".format(top_similar)
    else:
        message = "Sverginati da {}: <code>{}</code>{}\n(dal più vecchio al più recente)\n\n{}\n\nRitenuti: {:.1f}%{}".format(
            top_similar, player_sverginati_count, sverginati_rank,
            ", ".join(html.escape(mon) for mon in pokemon), ritenuti_percent, ritenuti_rank
        )
    db.closeDbConn(conn)
    return message


def UniciPlayer(player, db_path, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    c = db.openDbConn(db_path, fmt)
    players = db.getAllPlayers(c)
    top_similar = None
    top_similitude = 0
    for m in players:
        seq = difflib.SequenceMatcher(a=player.lower(), b=m.lower())
        if seq.ratio() > 0.7 and seq.ratio() > top_similitude:
            top_similar = m
            top_similitude = seq.ratio()

    if not top_similar:
        db.closeDbConn(c)
        return "non conosco questo {}".format(player)

    animali, wins = db.getUnicumByPlayer(c, top_similar)
    if not animali:
        message = 'Per sempre nell’oblio' if top_similar.lower() == 'defava' else 'Ma figurati se ha unicum questo porco'
        db.closeDbConn(c)
        return message

    message = 'Unici di {}: <code>{}</code>\n\n'.format(top_similar, len(animali))
    message = message + ', '.join(
        '{} (<code>{}</code>)'.format(animali[i], wins[i]) if wins[i] > 1 else animali[i]
        for i in range(len(animali))
    )

    db.closeDbConn(c)
    return message


def ListOfCessi(db_path, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    cess = db.getNonVincenti(c)

    # anche i mai spawnati sono cessi: senza, a inizio era la lista sarebbe corta
    if fmt == 'champ' and CHAMP_ROSTER_SIZE - db.countPokewinners(c) > MAX_CESSI_CHAMP:
        db.closeDbConn(c)
        return "Niente wall of text, fai meno il simpatico e aspetta l'era dei cessi"

    message = 'Animali che non hanno mai vinto una frigo\nTotale: <code>{}</code>\n\n'.format(len(cess))
    message = message + ', '.join('{} ({})'.format(mon, tentativi) for mon, tentativi in cess)
    db.closeDbConn(c)
    return message


def WinrateAnimali(db_path, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    animali, spawns, wins = db.getPokemonWinsPerSpawns(c)
    message = 'Classifica animali per winrate (campione di <code>{}</code> f)\n'.format(sum(wins))

    top10 = list(range(min(10, len(animali))))
    name_width = max((len(animali[i]) for i in top10), default=0)
    wins_width = max((len(str(wins[i])) for i in top10), default=1)
    spawns_width = max((len(str(spawns[i])) for i in top10), default=1)

    for i in top10:
        wr = wins[i] * 100 / spawns[i]
        message = message + "\n<code>{rank:>2}) {name:<{nw}} {wr:>6.2f}%  [{wins:>{ww}}/{spawns:>{sw}}]</code>".format(
            rank=i + 1, name=animali[i], wr=wr, wins=wins[i], spawns=spawns[i],
            nw=name_width, ww=wins_width, sw=spawns_width
        )
    db.closeDbConn(c)
    message = message + '\n\nN.B. Vari Arceus esclusi dal calcolo'
    return message


def form(db_path, selector=None, window=30, fmt='champ'):
    conn = db.openDbConn(db_path, fmt)
    results = db.getPlayerFormResults(conn)
    latest_frigo_numbers = db.getLatestFrigoNumbers(conn)
    eligible_players = {
        player for player, history in results.items()
        if any(progr in latest_frigo_numbers for progr, _ in history)
    }
    known_players = db.getAllPlayers(conn)

    selected_player = None
    if selector:
        top_match = None
        top_similarity = 0
        for player in known_players:
            similarity = difflib.SequenceMatcher(a=selector.lower(), b=player.lower()).ratio()
            if similarity > 0.7 and similarity > top_similarity:
                top_match = player
                top_similarity = similarity
        if not top_match:
            db.closeDbConn(conn)
            return "non conosco questo {}".format(html.escape(selector))
        selected_player = top_match

    rows = []
    for player, history in results.items():
        if player not in eligible_players:
            continue
        recent = history[-window:]
        if len(recent) < 3:
            continue
        total_weight = sum((i + 1) ** 2 for i in range(len(recent)))
        weighted_wins = sum((i + 1) ** 2 for i, (_, won) in enumerate(recent) if won)
        score = weighted_wins / total_weight

        previous = history[:-len(recent)]
        if previous:
            historical_winrate = sum(1 for _, won in previous if won) / len(previous)
            delta = score - historical_winrate
            rows.append((player, recent, score, delta))

    db.closeDbConn(conn)

    if selected_player:
        rows = [row for row in rows if row[0] == selected_player]
        if not rows:
            return '{} ha meno di 3 frigo giocate: campione insufficiente, porello.'.format(html.escape(selected_player))
    else:
        rows.sort(key=lambda row: (-row[3], -len(row[1]), row[0].lower()))

    if not rows:
        return 'Non ci sono abbastanza frigo per calcolare la forma.'

    message = '🔥 Forma ultime <code>{}</code> frigo giocate\n'.format(window)
    if selected_player:
        message += '<b>{}</b>\n'.format(html.escape(selected_player))
    for rank, (player, recent, score, delta) in enumerate(rows, 1):
        message += '\n<code>{:>2}) {:<11} {:.1f}% ({})</code>{}'.format(
            rank, html.escape(player), score * 100,
            'storico insufficiente' if delta is None else '{:+.1f}'.format(delta * 100),
            ' 📉' if delta is not None and delta < 0 else (' 📈' if delta is not None and delta > 0 else '')
        )
    return message


def desaparecidos(db_path, limit=10, player=None, fmt='champ'):
    c = db.openDbConn(db_path, fmt)
    selected_player = None
    if player:
        players = db.getAllPlayers(c)
        top_similar = None
        top_similarity = 0
        for known_player in players:
            ratio = difflib.SequenceMatcher(a=player.lower(), b=known_player.lower()).ratio()
            if ratio > 0.7 and ratio > top_similarity:
                top_similar = known_player
                top_similarity = ratio
        if not top_similar:
            db.closeDbConn(c)
            return 'non conosco questo {}'.format(html.escape(player))
        selected_player = top_similar
    mons, since = db.getMonsMissingTheLongest(c, limit, selected_player)
    db.closeDbConn(c)

    message = 'Animali scomparsi da più tempo\n'
    if selected_player:
        message += '<b>{}</b>\n'.format(html.escape(selected_player))

    rank_width = len(str(len(mons)))
    name_width = max((len(m) for m in mons), default=0)

    for i in range(len(mons)):
        spawn_message = 'apparso nell\'ultima frigo giocata' if since[i] == 0 else str(since[i])
        message = message + "\n<code>{rank:>{rw}}) {name:<{nw}} : {spawn}</code>".format(
            rank=i + 1, name=mons[i], spawn=spawn_message,
            rw=rank_width, nw=name_width
        )
    return message


def topWincons(db_path, limit=10, fmt='champ'):
    if limit >= 50:
        return 'Ma quanti cazzo ne vuoi'

    c = db.openDbConn(db_path, fmt)
    top = db.getTopWinconedMons(c, limit)
    db.closeDbConn(c)

    message = 'Top {} animali più winconati\n'.format(limit)

    rank_width = len(str(len(top)))
    name_width = max((len(mon) for mon, _, _ in top), default=0)
    cnt_width = max((len(str(wincon_cnt)) for _, wincon_cnt, _ in top), default=1)

    for i, (mon, wincon_cnt, wins) in enumerate(top):
        wr = wins / wincon_cnt * 100
        message = message + "\n<code>{rank:>{rw}}) {name:<{nw}} {cnt:>{cw}} ({wr:>3.0f}%)</code>".format(
            rank=i + 1, name=mon, cnt=wincon_cnt, wr=wr,
            rw=rank_width, nw=name_width, cw=cnt_width
        )
    return message


def sisoHallOfFame(db_path, fmt=None):
    conn = db.openDbConn(db_path)
    seasons = db.getSeasonsWithDates(conn)
    if fmt not in (None, 'all'):
        seasons = [row for row in seasons if db.getSeasonFormat(conn, row[0]) == fmt]
    db.closeDbConn(conn)

    titles = {}
    for season, _, to_frigo, winner, _, _ in seasons:
        if to_frigo is not None and winner:
            titles.setdefault(winner, []).append(season)

    if not titles:
        return "Non è ancora stata chiusa nessuna siso."

    ranking = sorted(titles.items(), key=lambda item: (-len(item[1]), item[1][0].casefold()))
    message = "Albo d'oro siso\n\n"
    rank_width = len(str(len(ranking)))
    name_width = max(len(player) for player, _ in ranking)
    count_width = max(len(str(len(won_seasons))) for _, won_seasons in ranking)

    for rank, (player, won_seasons) in enumerate(ranking, 1):
        message += '<code>{:>{}}) {:<{}} {:>{}}</code> — {}\n'.format(
            rank, rank_width, html.escape(player), name_width, len(won_seasons), count_width,
            ', '.join(html.escape(season) for season in won_seasons)
        )
    return message


def calippi(db_path, fmt=None):
    c = db.openDbConn(db_path)
    califfi = db.getCaliffi(c, None if fmt in (None, 'all') else db.getWeeksWithFormat(c, fmt))
    message = "Albo d'oro califfi\n\n"

    rank_width = len(str(len(califfi)))
    name_width = max((len(k[0]) for k in califfi), default=0)
    cnt_width = max((len(str(k[1]['califfi'])) for k in califfi), default=1)

    for i, k in enumerate(califfi):
        mess_cond = "(cond {})".format(k[1]['califfi_cond']) if k[1]['califfi_cond'] > 0 else ''
        message = message + '<code>{rank:>{rw}}) {name:<{nw}} {cnt:>{cw}}</code> {cond}\n'.format(
            rank=i + 1, name=k[0], cnt=k[1]['califfi'], cond=mess_cond,
            rw=rank_width, nw=name_width, cw=cnt_width
        )
    db.closeDbConn(c)
    return message
