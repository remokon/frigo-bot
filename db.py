import os
import sqlite3
import polars
from datetime import datetime, timedelta


def openDbConn(dbpath, fmt='all'):
    '''Apre il db. `fmt` ('sv', 'champ' o 'all') limita tutte le letture a quella
    era (vedi setFormat); None non crea nessuna vista (per query raw).'''
    conn = sqlite3.connect(dbpath)
    _backupBeforeFormatMigration(conn, dbpath)
    ensureFrigosSchema(conn)
    ensureSpawnsSchema(conn)
    ensureStatsCacheSchema(conn)
    ensureSeasonDatesSchema(conn)
    ensureCommandLogSchema(conn)
    conn.commit()
    if fmt:
        setFormat(conn, fmt)
    return conn


FORMATS = ('sv', 'champ', 'all')
# tabelle con una riga per frigo (colonna `frigo`), filtrate tramite frigos.format
_PER_FRIGO_TABLES = ('spawns', 'player_move_stats', 'player_event_stats')
# cache statistiche, tenute separatamente per ogni scope (colonna `scope`)
_CACHE_TABLES = ('mon_first_win', 'player_cesso_stats', 'player_weekly_stats')


def setFormat(conn, fmt):
    '''Crea delle viste temporanee con lo stesso nome delle tabelle, che SQLite
    risolve prima di quelle vere: cosi' ogni SELECT vede solo le frigo di `fmt`
    senza doverlo specificare query per query. Le scritture devono quindi usare
    il nome qualificato main.<tabella>.'''
    if fmt not in FORMATS:
        raise ValueError('formato sconosciuto: {}'.format(fmt))
    for table in ('frigos',) + _PER_FRIGO_TABLES + _CACHE_TABLES:
        conn.execute('DROP VIEW IF EXISTS temp.{}'.format(table))
    if fmt != 'all':
        conn.execute("CREATE TEMP VIEW frigos AS SELECT * FROM main.frigos WHERE format='{}'".format(fmt))
        for table in _PER_FRIGO_TABLES:
            conn.execute("CREATE TEMP VIEW {t} AS SELECT * FROM main.{t} WHERE frigo IN "
                         "(SELECT progr FROM main.frigos WHERE format='{f}')".format(t=table, f=fmt))
    for table in _CACHE_TABLES:
        conn.execute("CREATE TEMP VIEW {t} AS SELECT * FROM main.{t} WHERE scope='{f}'".format(t=table, f=fmt))


def formatOfLink(replay_link):
    return 'champ' if replay_link and 'gen9champions' in replay_link else 'sv'


def _columns(conn, table):
    return [row[1] for row in conn.execute("PRAGMA main.table_info({})".format(table))]


def _backupBeforeFormatMigration(conn, dbpath):
    '''Copia di sicurezza del db prima di introdurre le colonne/cache per formato.'''
    cols = _columns(conn, 'frigos')
    backup_path = dbpath + '.pre-champ.bak'
    if cols and 'format' not in cols and not os.path.exists(backup_path):
        backup = sqlite3.connect(backup_path)
        conn.backup(backup)
        backup.close()


def syncTgHandles(conn, csv_path):
    '''Allinea colli.tg_tag al csv (player,tg_handle): ogni frigante ha un solo
    handle, quello del file. Handle vuoti o "@" => NULL. I frigan(t)i assenti
    dal csv (es. bot) non vengono toccati. Ritorna {player: handle|None}.'''
    import csv
    out = {}
    with open(csv_path, newline='', encoding='utf-8') as f:
        for row in csv.DictReader(f):
            p = (row.get('player') or '').strip()
            h = (row.get('tg_handle') or '').strip()
            if not p:
                continue
            if h and not h.startswith('@'):
                h = '@' + h
            out[p] = h if len(h) > 1 else None
    for p, h in out.items():
        conn.execute("update colli set tg_tag=? where frigante=?", (h, p))
    conn.commit()
    return out


def getTgHandles(conn):
    '''{frigante: tg_tag} (un solo handle per frigante, quelli NULL esclusi).'''
    return {r[0]: r[1] for r in conn.execute(
        "select frigante, max(tg_tag) from colli where tg_tag is not null group by frigante")}


def ensureFrigosSchema(conn):
    '''Aggiunge (se assenti) le colonne turns/start_time/end_time/duration a
    frigos, cosi' non serve una migrazione separata su ogni frigo.db esistente.
    turns e' il numero di turni giocati (letto dal replay via
    replay_reader.get_num_turns). start_time/end_time sono i primi/ultimi unix
    timestamp trovati nel log del replay (righe |t:|, via
    replay_reader.get_first_last_timestamps); duration e' end_time-start_time
    formattato in minuti e secondi (es. "12m 34s").'''
    cols = [row[1] for row in conn.execute("PRAGMA table_info(frigos)")]
    if 'turns' not in cols:
        conn.execute("ALTER TABLE frigos ADD COLUMN turns INTEGER")
    if 'start_time' not in cols:
        conn.execute("ALTER TABLE frigos ADD COLUMN start_time INTEGER")
    if 'end_time' not in cols:
        conn.execute("ALTER TABLE frigos ADD COLUMN end_time INTEGER")
    if 'duration' not in cols:
        conn.execute("ALTER TABLE frigos ADD COLUMN duration TEXT")
    if 'format' not in cols:
        conn.execute("ALTER TABLE frigos ADD COLUMN format TEXT NOT NULL DEFAULT 'sv'")


def ensureSpawnsSchema(conn):
    """Add the shiny flag to existing spawn tables when necessary."""
    cols = [row[1] for row in conn.execute("PRAGMA table_info(spawns)")]
    if 'is_shiny' not in cols:
        conn.execute("ALTER TABLE spawns ADD COLUMN is_shiny INTEGER NOT NULL DEFAULT 0")


def closeDbConn(conn):
    conn.close()


def ensureStatsCacheSchema(conn):
    '''Crea (se assenti) le tabelle di cache usate per svergiconverters/svergitryers/
    swingscore, cosi' non serve una migrazione separata su ogni frigo.db esistente.
    Le cache senza colonna `scope` (precedenti a Champions) vengono ricreate.'''
    outdated = 'scope' not in _columns(conn, 'mon_first_win')
    if outdated:
        for table in _CACHE_TABLES:
            conn.execute('DROP TABLE IF EXISTS main.{}'.format(table))
    conn.execute('''CREATE TABLE IF NOT EXISTS mon_first_win (
        scope TEXT NOT NULL,
        mon TEXT NOT NULL,
        first_win_progr INTEGER NOT NULL,
        PRIMARY KEY (scope, mon)
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS player_cesso_stats (
        scope TEXT NOT NULL,
        player TEXT NOT NULL,
        tentativi INTEGER NOT NULL DEFAULT 0,
        vinte INTEGER NOT NULL DEFAULT 0,
        cessi_spawnati INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, player)
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS player_weekly_stats (
        scope TEXT NOT NULL,
        player TEXT NOT NULL,
        week INTEGER NOT NULL,
        games INTEGER NOT NULL DEFAULT 0,
        wins INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (scope, player, week)
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS player_move_stats (
        frigo INTEGER NOT NULL,
        player TEXT NOT NULL,
        moves INTEGER NOT NULL DEFAULT 0,
        protect INTEGER NOT NULL DEFAULT 0,
        recovery INTEGER NOT NULL DEFAULT 0,
        dmg_hits INTEGER NOT NULL DEFAULT 0,
        crits INTEGER NOT NULL DEFAULT 0,
        gunk_uses INTEGER NOT NULL DEFAULT 0,
        gunk_miss INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (frigo, player)
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS player_event_stats (
        frigo INTEGER NOT NULL,
        player TEXT NOT NULL,
        key TEXT NOT NULL,
        n INTEGER NOT NULL DEFAULT 0,
        opp INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (frigo, player, key)
    )''')
    if outdated:
        rebuildStatsCache(conn)


MOVE_STAT_COLS = ('moves', 'protect', 'recovery', 'dmg_hits', 'crits', 'gunk_uses', 'gunk_miss')


def insertMoveStats(conn, frigo, player, ms):
    '''Salva (o sostituisce) le statistiche mosse di un giocatore in una frigo.
    ms e' il dict di replay_reader.parse_move_stats per quel seat.'''
    conn.execute(
        'INSERT OR REPLACE INTO main.player_move_stats (frigo, player, {}) VALUES (?, ?, {})'.format(
            ', '.join(MOVE_STAT_COLS), ', '.join('?' * len(MOVE_STAT_COLS))),
        (frigo, player) + tuple(ms[k] for k in MOVE_STAT_COLS))


def insertEventStats(conn, frigo, player, events):
    '''Salva (o sostituisce) le statistiche evento di un giocatore in una frigo.
    events: {chiave: [n, opp]} da replay_reader.parse_event_stats
    (con le chiavi target_pX gia' risolte da resolve_target_keys).'''
    conn.execute('DELETE FROM main.player_event_stats WHERE frigo=? AND player=?', (frigo, player))
    conn.executemany(
        'INSERT INTO main.player_event_stats (frigo, player, key, n, opp) VALUES (?, ?, ?, ?, ?)',
        [(frigo, player, k, v[0], v[1]) for k, v in events.items()])


def getEventStatsByPlayer(conn, from_frigo=None, to_frigo=None):
    '''Somma per giocatore ed evento. Torna {player: {key: [n, opp]}} piu'
    la chiave speciale 'games' (numero di frigo) dentro ogni giocatore.'''
    where, params = [], []
    if from_frigo is not None:
        where.append('frigo >= ?'); params.append(from_frigo)
    if to_frigo is not None:
        where.append('frigo <= ?'); params.append(to_frigo)
    w = ('WHERE ' + ' AND '.join(where)) if where else ''
    out = {}
    for player, key, n, opp in conn.execute(
            'SELECT player, key, SUM(n), SUM(opp) FROM player_event_stats {} GROUP BY player, key'.format(w), params):
        out.setdefault(player, {})[key] = [n, opp]
    for player, g in conn.execute(
            'SELECT player, COUNT(DISTINCT frigo) FROM player_event_stats {} GROUP BY player'.format(w), params):
        out[player]['games'] = g
    return out


def getMoveStatsByPlayer(conn, from_frigo=None, to_frigo=None):
    '''Somma per giocatore dei contatori mosse, opzionalmente su un range di frigo.
    Torna {player: {col: totale, 'games': n frigo}}.'''
    where, params = [], []
    if from_frigo is not None:
        where.append('frigo >= ?'); params.append(from_frigo)
    if to_frigo is not None:
        where.append('frigo <= ?'); params.append(to_frigo)
    q = 'SELECT player, COUNT(*), {} FROM player_move_stats {} GROUP BY player'.format(
        ', '.join('SUM({})'.format(c) for c in MOVE_STAT_COLS),
        ('WHERE ' + ' AND '.join(where)) if where else '')
    out = {}
    for row in conn.execute(q, params):
        d = dict(zip(MOVE_STAT_COLS, row[2:]))
        d['games'] = row[1]
        out[row[0]] = d
    return out


def ensureSeasonDatesSchema(conn):
    """Add calendar boundaries for seasons, preserving existing databases."""
    cols = [row[1] for row in conn.execute("PRAGMA table_info(stagioni)")]
    migration_needed = 'startdate' not in cols or 'enddate' not in cols
    if 'startdate' not in cols:
        conn.execute("ALTER TABLE stagioni ADD COLUMN startdate TEXT")
    if 'enddate' not in cols:
        conn.execute("ALTER TABLE stagioni ADD COLUMN enddate TEXT")
    if 'format' not in cols:
        conn.execute("ALTER TABLE stagioni ADD COLUMN format TEXT NOT NULL DEFAULT 'sv'")

    # Backfill NULL legacy boundaries once when adding these columns.
    if not migration_needed:
        return
    conn.execute('''UPDATE stagioni SET startdate=(
        SELECT data FROM frigos WHERE progr=stagioni.from_frigo
    ) WHERE startdate IS NULL''')
    conn.execute('''UPDATE stagioni SET enddate=(
        SELECT data FROM frigos WHERE progr=stagioni.to_frigo
    ) WHERE enddate IS NULL AND to_frigo IS NOT NULL''')
    # Legacy open seasons also need a planned end boundary. Treat a season as
    # three calendar months, inclusive of its start date.
    for stagione, startdate in conn.execute(
            "SELECT stagione, startdate FROM stagioni WHERE to_frigo IS NULL AND enddate IS NULL"):
        try:
            start = datetime.strptime(startdate, '%d/%m/%y')
            month = start.month + 3
            year = start.year + (month - 1) // 12
            month = (month - 1) % 12 + 1
            end = start.replace(year=year, month=month, day=1) - timedelta(days=1)
            conn.execute("UPDATE stagioni SET enddate=? WHERE stagione=?",
                         (end.strftime('%d/%m/%y'), stagione))
        except (TypeError, ValueError):
            pass


def ensureCommandLogSchema(conn):
    '''Crea (se assente) la tabella di log dei comandi Telegram usati (non dei
    messaggi in generale), per poter tracciare chi usa cosa e da dove.'''
    conn.execute('''CREATE TABLE IF NOT EXISTS command_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        timestamp TEXT NOT NULL,
        command TEXT NOT NULL,
        in_group INTEGER NOT NULL
    )''')


def logCommand(conn, chat_id, command, in_group):
    conn.execute('''INSERT INTO command_log (chat_id, timestamp, command, in_group)
                     VALUES (?, ?, ?, ?)''',
                 (chat_id, datetime.now().isoformat(timespec='seconds'), command, int(in_group)))
    conn.commit()


def updateStatsCacheForFrigo(conn, progr, week, participants, spawns, winner, pokewinner,
                             commit=True, known_first_wins=None):
    '''Aggiorna incrementalmente mon_first_win/player_cesso_stats/player_weekly_stats
    per una singola frigo appena inserita, cosi' svergiconverters/svergitryers/swingscore
    non devono piu' ricalcolarsi rileggendo tutta la storia a ogni chiamata.

    `participants` sono i 4 player1..player4 della frigo (sempre presenti, anche per le
    frigo storiche caricate da CSV senza righe in spawns - usati per player_weekly_stats).
    `spawns` e' una lista di tuple (player, mon, winconato) - la stessa informazione
    passata a insertSpawn per ogni animale della frigo (assente per quelle frigo storiche,
    quindi non contribuiscono a player_cesso_stats, come nella query originale che le
    joinava tramite spawns). Va chiamata una volta per frigo, in ordine di progr crescente
    (rebuildStatsCache si appoggia alla stessa assunzione).
    '''
    cur = conn.cursor()
    fmt = cur.execute("SELECT format FROM main.frigos WHERE progr=?", (progr,)).fetchone()[0]
    for scope in (fmt, 'all'):
        if known_first_wins is None:
            first_wins = {row[0] for row in cur.execute(
                "SELECT mon FROM main.mon_first_win WHERE scope=?", (scope,))}
        else:
            first_wins = known_first_wins.setdefault(scope, set())
        _updateStatsCacheScope(cur, scope, progr, week, participants, spawns, winner, pokewinner, first_wins)

    if commit:
        conn.commit()


def _updateStatsCacheScope(cur, scope, progr, week, participants, spawns, winner, pokewinner, first_wins):
    cessi_players = set()
    for spawn_row in spawns:
        player, mon, winconato = spawn_row[:3]
        is_cesso = mon not in first_wins
        if is_cesso:
            cessi_players.add(player)

        if winconato and is_cesso:
            vinto = 1 if (winner == player and pokewinner == mon) else 0
            cur.execute('''
                INSERT INTO main.player_cesso_stats (scope, player, tentativi, vinte, cessi_spawnati)
                VALUES (?, ?, 1, ?, 0)
                ON CONFLICT(scope, player) DO UPDATE SET
                    tentativi = tentativi + 1,
                    vinte = vinte + excluded.vinte
            ''', (scope, player, vinto))

    for player in cessi_players:
        cur.execute('''
            INSERT INTO main.player_cesso_stats (scope, player, tentativi, vinte, cessi_spawnati)
            VALUES (?, ?, 0, 0, 1)
            ON CONFLICT(scope, player) DO UPDATE SET
                cessi_spawnati = cessi_spawnati + 1
        ''', (scope, player))

    if pokewinner not in first_wins:
        cur.execute("INSERT INTO main.mon_first_win (scope, mon, first_win_progr) VALUES (?, ?, ?)",
                    (scope, pokewinner, progr))
        first_wins.add(pokewinner)

    for player in set(participants):
        vinta = 1 if player == winner else 0
        cur.execute('''
            INSERT INTO main.player_weekly_stats (scope, player, week, games, wins)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(scope, player, week) DO UPDATE SET
                games = games + 1,
                wins = wins + excluded.wins
        ''', (scope, player, week, vinta))


def rebuildStatsCache(conn):
    '''Ricostruisce da zero mon_first_win/player_cesso_stats/player_weekly_stats
    leggendo frigos/spawns in ordine di progr. Da rilanciare dopo una migrazione
    iniziale o dopo un backfill che cambia winconato/pokewinner su frigo storiche
    (es. backfill_winconato.py), altrimenti la cache incrementale andrebbe fuori
    sync con quanto effettivamente successo in quelle frigo.'''
    cur = conn.cursor()
    for table in _CACHE_TABLES:
        cur.execute("DELETE FROM main.{}".format(table))

    spawns_by_frigo = {}
    for frigo, player, spawn, winconato in cur.execute(
            "SELECT frigo, player, spawn, winconato FROM main.spawns"):
        spawns_by_frigo.setdefault(frigo, []).append((player, spawn, bool(winconato)))

    cur.execute('''SELECT progr, week, player1, player2, player3, player4, winner, pokewinner
        FROM main.frigos ORDER BY progr''')
    known_first_wins = {}
    for progr, week, p1, p2, p3, p4, winner, pokewinner in cur.fetchall():
        participants = [p for p in (p1, p2, p3, p4) if p is not None]
        updateStatsCacheForFrigo(conn, progr, week, participants, spawns_by_frigo.get(progr, []),
                                  winner, pokewinner, commit=False, known_first_wins=known_first_wins)
    conn.commit()


def deleteFrigo(conn, progr):
    '''Rimuove una frigo (e i suoi spawns) e ricostruisce la stats cache da zero,
    cosi' mon_first_win/player_cesso_stats/player_weekly_stats tornano coerenti
    senza dover invertire a mano gli incrementi fatti da updateStatsCacheForFrigo.'''
    conn.execute("DELETE FROM main.spawns WHERE frigo=?", (progr,))
    conn.execute("DELETE FROM main.frigos WHERE progr=?", (progr,))
    conn.commit()
    rebuildStatsCache(conn)


def insertNewFrigo(conn, progr, week, data, p1, p2, p3, p4, w, pw, sd_link, turns=None,
                    start_time=None, end_time=None, duration=None):
    conn.execute("INSERT INTO main.frigos (progr, week,data,player1,player2,player3,player4,winner,pokewinner,replay_link,turns,"
                 "start_time,end_time,duration,format) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (progr, week, data, p1, p2, p3, p4,
                  w, pw, sd_link, turns, start_time, end_time, duration, formatOfLink(sd_link)))
    conn.commit()


def getMatchingQuadriellos(conn, frigo, pokemon):
    """Trova le frigo precedenti con le stesse quattro wincon, senza considerare l'ordine."""
    if len(pokemon) != 4 or len(set(pokemon)) != 4:
        return []
    cur = conn.execute(
        """SELECT f.progr, f.replay_link
           FROM frigos f
           JOIN spawns s ON s.frigo=f.progr AND s.winconato=1
           WHERE f.progr < ?
           GROUP BY f.progr, f.replay_link
           HAVING COUNT(*)=4
              AND COUNT(DISTINCT s.spawn)=4
              AND SUM(CASE WHEN s.spawn IN (?, ?, ?, ?) THEN 1 ELSE 0 END)=4
           ORDER BY f.progr""",
        (frigo, *pokemon),
    )
    return cur.fetchall()


def insertSpawns(conn, f_nr, spawns):
    """Insert a match's spawn rows together to avoid one commit per Pokémon.

    Each entry is (player, mon, winconato[, is_shiny]).
    """
    conn.executemany(
        "INSERT INTO main.spawns (frigo, player, spawn, winconato, is_shiny) VALUES (?, ?, ?, ?, ?)",
        ((f_nr, player, spawn, int(winconato), int(is_shiny))
         for player, spawn, winconato, is_shiny in _normalizeSpawnRows(spawns)),
    )
    conn.commit()


def _normalizeSpawnRows(spawns):
    for row in spawns:
        if len(row) == 3:
            player, spawn, winconato = row
            is_shiny = False
        else:
            player, spawn, winconato, is_shiny = row
        yield player, spawn, winconato, is_shiny


def insertSpawn(conn, f_nr, player, spawn, winconato=False, is_shiny=False):
    conn.execute("INSERT INTO main.spawns (frigo,player,spawn,winconato,is_shiny) VALUES (?,?,?,?,?)",
                 (f_nr, player, spawn, int(winconato), int(is_shiny)))
    conn.commit()


def setWinconato(conn, f_nr, player, spawn):
    cur = conn.execute("UPDATE main.spawns SET winconato=1 WHERE frigo=? AND player=? AND spawn=?",
                        (f_nr, player, spawn))
    conn.commit()
    return cur.rowcount


def getFrigosByMon(conn, mon):
    '''Trova le frigo (progr, replay_link) in cui `mon` compare come spawn di
    qualche giocatore o come pokewinner, per poterle rileggere e correggere
    (es. dopo una fix a replay_reader.get_clean_mon_name). Solo le frigo con
    un replay_link, ordinate per progr.'''
    cur = conn.cursor()
    cur.execute('''SELECT DISTINCT f.progr, f.replay_link
        FROM frigos f
        WHERE f.replay_link IS NOT NULL
        AND (f.pokewinner=? OR f.progr IN (SELECT frigo FROM spawns WHERE spawn=?))
        ORDER BY f.progr''', (mon, mon))
    return cur.fetchall()


def getSpawnsForFrigoPlayer(conn, frigo, player):
    cur = conn.cursor()
    cur.execute("SELECT spawn, winconato FROM spawns WHERE frigo=? AND player=?", (frigo, player))
    return cur.fetchall()


def deleteSpawn(conn, frigo, player, spawn):
    cur = conn.execute("DELETE FROM main.spawns WHERE frigo=? AND player=? AND spawn=?",
                        (frigo, player, spawn))
    conn.commit()
    return cur.rowcount


def updatePokewinner(conn, frigo, new_pokewinner):
    cur = conn.execute("UPDATE main.frigos SET pokewinner=? WHERE progr=?", (new_pokewinner, frigo))
    conn.commit()
    return cur.rowcount


def setTurns(conn, progr, turns):
    cur = conn.execute("UPDATE main.frigos SET turns=? WHERE progr=?", (turns, progr))
    conn.commit()
    return cur.rowcount


def setTimestamps(conn, progr, start_time, end_time, duration):
    cur = conn.execute("UPDATE main.frigos SET start_time=?, end_time=?, duration=? WHERE progr=?",
                        (start_time, end_time, duration, progr))
    conn.commit()
    return cur.rowcount


def getAllDurationsSeconds(conn):
    '''Durata (end_time-start_time, secondi) di tutte le frigo con timestamp
    salvati, per il confronto percentile/record in worker.insertResult.'''
    cur = conn.execute("SELECT start_time, end_time FROM frigos "
                        "WHERE start_time IS NOT NULL AND end_time IS NOT NULL")
    result = [end - start for start, end in cur.fetchall()]
    cur.close()
    return result


def getFrigosToBackfillTurns(conn, frigo_nrs=None):
    '''Frigo con replay ma senza turns salvato (caricate prima che la colonna
    esistesse). Con frigo_nrs esplicito rilegge anche quelle già marcate, per
    un test puntuale su una o due frigo (stesso pattern di getFrigosToBackfillWinconato).'''
    cur = conn.cursor()
    if frigo_nrs:
        placeholders = ','.join('?' * len(frigo_nrs))
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE progr IN ({}) AND replay_link IS NOT NULL ORDER BY progr".format(placeholders),
            frigo_nrs
        )
    else:
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE replay_link IS NOT NULL AND turns IS NULL "
            "ORDER BY progr"
        )
    result = cur.fetchall()
    cur.close()
    return result


def getFrigosToBackfillTimestamps(conn, frigo_nrs=None):
    '''Frigo con replay ma senza start_time/end_time/duration salvati (caricate
    prima che le colonne esistessero). Con frigo_nrs esplicito rilegge anche
    quelle già marcate, per un test puntuale su una o due frigo (stesso pattern
    di getFrigosToBackfillTurns).'''
    cur = conn.cursor()
    if frigo_nrs:
        placeholders = ','.join('?' * len(frigo_nrs))
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE progr IN ({}) AND replay_link IS NOT NULL ORDER BY progr".format(placeholders),
            frigo_nrs
        )
    else:
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE replay_link IS NOT NULL AND start_time IS NULL "
            "ORDER BY progr"
        )
    result = cur.fetchall()
    cur.close()
    return result


def getFrigosToBackfillWinconato(conn, frigo_nrs=None):
    cur = conn.cursor()
    if frigo_nrs:
        placeholders = ','.join('?' * len(frigo_nrs))
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE progr IN ({}) AND replay_link IS NOT NULL ORDER BY progr".format(placeholders),
            frigo_nrs
        )
    else:
        cur.execute(
            "SELECT progr, replay_link FROM frigos "
            "WHERE replay_link IS NOT NULL "
            "AND progr NOT IN (SELECT DISTINCT frigo FROM spawns WHERE winconato = 1) "
            "ORDER BY progr"
        )
    result = cur.fetchall()
    cur.close()
    return result


def isSDReplayAlreadyLoaded(conn, sd_link):
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM main.frigos WHERE replay_link=?", (sd_link,))
    exists = cur.fetchone() is not None
    cur.close()
    return exists


def getChampStartTimes(conn, sd_link):
    '''start_time delle frigo Champions gia\' salvate con lo stesso id replay di
    sd_link (lista vuota se l'id e' nuovo). L'host non conta, e nemmeno
    l'eventuale "#<start_time>" aggiunto ai link con id riusato.'''
    replay_id = sd_link.split('#', 1)[0].rsplit('/', 1)[-1]
    cur = conn.cursor()
    cur.execute("SELECT start_time FROM main.frigos WHERE format='champ' "
                "AND (replay_link LIKE ? OR replay_link LIKE ?)",
                ('%/' + replay_id, '%/' + replay_id + '#%'))
    start_times = [row[0] for row in cur.fetchall()]
    cur.close()
    return start_times


def getWinconsForFrigo(conn, frigo_nr):
    """Wincon registrate per giocatore in una frigo, come lista di (player, pokemon)."""
    cur = conn.cursor()
    cur.execute("SELECT player, spawn FROM spawns WHERE frigo=? AND winconato=1 ORDER BY player, spawn",
                (frigo_nr,))
    return cur.fetchall()


def getShinyWins(conn):
    """Frigo vinte con un Pokemon shiny, con i dettagli del replay."""
    cur = conn.cursor()
    cur.execute('''SELECT f.progr, f.winner, f.pokewinner, f.replay_link
        FROM frigos f
        JOIN spawns s ON s.frigo=f.progr AND s.player=f.winner
                     AND s.spawn=f.pokewinner AND s.is_shiny=1
        ORDER BY f.progr''')
    return cur.fetchall()


def getShinyStatsByPlayer(conn, player):
    """Conteggio shiny spawnati, winconati e usati per vincere."""
    cur = conn.cursor()
    cur.execute('''SELECT COUNT(*),
            SUM(CASE WHEN s.winconato=1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN f.winner=s.player AND f.pokewinner=s.spawn THEN 1 ELSE 0 END)
        FROM spawns s
        JOIN frigos f ON f.progr=s.frigo
        WHERE s.player=? AND s.is_shiny=1''', (player,))
    return cur.fetchone()


def getShinyWinsByPlayer(conn, player):
    """Replay vinti dal giocatore usando il suo Pokemon shiny."""
    cur = conn.cursor()
    cur.execute('''SELECT f.progr, f.pokewinner, f.replay_link
        FROM frigos f
        JOIN spawns s ON s.frigo=f.progr AND s.player=f.winner
                     AND s.spawn=f.pokewinner AND s.is_shiny=1
        WHERE f.winner=? ORDER BY f.progr''', (player,))
    return cur.fetchall()


def getFrigoInfoFromNumber(conn, frigo_nr):
    cur = conn.cursor()
    cur.execute("SELECT * FROM frigos WHERE progr=?", (frigo_nr,))
    result = cur.fetchone()
    if result:
        frigo = {'progr': frigo_nr, 'week': result[1], 'date': result[2],
                 'p1': result[3], 'p2': result[4], 'p3': result[5], 'p4': result[6],
                 'winner': result[7], 'pokewinner': result[8], 'sd_replay': result[9]
                 }
        return frigo
    return None


def getPlayerFromSDName(conn, sd_name=""):
    sd_name2 = sd_name.replace(' ', '').lower()
    cur = conn.cursor()
    cur.execute("select frigante from colli where sd_alt=?", (sd_name2,))
    result = cur.fetchall()

    player = None
    for row in result:
        player = row[0]
        break
    cur.close()
    return player


def getNumberOfFrigos(conn, from_reg=False):
    '''Quante frigo ci sono (nel formato selezionato).'''
    cur = conn.cursor()
    where = 'WHERE player1 is not null' if from_reg else ''
    cur.execute("SELECT COUNT(*) FROM frigos {}".format(where))
    return cur.fetchone()[0]


def getLastFrigoNumber(conn):
    '''Numero dell'ultima frigo in assoluto: la numerazione e' unica tra i formati.'''
    return conn.execute("SELECT max(progr) FROM main.frigos").fetchone()[0] or 0


def getNumberOfFrigosAfter(conn, progr):
    return conn.execute("SELECT COUNT(*) FROM frigos WHERE progr>?", (progr,)).fetchone()[0]


def getRandomFrigoNumber(conn):
    row = conn.execute("SELECT progr FROM frigos ORDER BY RANDOM() LIMIT 1").fetchone()
    return row[0] if row else None


def getLatestFrigoNumber(conn):
    return conn.execute("SELECT max(progr) FROM frigos").fetchone()[0]


def getWeekFormat(conn, week):
    '''Formato delle frigo della settimana: 'sv', 'champ', o 'all' se misto o vuota.'''
    formats = [r[0] for r in conn.execute("SELECT DISTINCT format FROM main.frigos WHERE week=?", (week,))]
    return formats[0] if len(formats) == 1 else 'all'


def getNumberOfFrigosAllFormatsAtWeek(conn, week):
    return conn.execute("SELECT COUNT(*) FROM main.frigos WHERE week=?", (week,)).fetchone()[0]


def getWeeksWithFormat(conn, fmt):
    return {r[0] for r in conn.execute("SELECT DISTINCT week FROM main.frigos WHERE format=?", (fmt,))}


def getSeasonFormat(conn, stagione):
    return conn.execute("SELECT format FROM stagioni WHERE stagione=?", (stagione,)).fetchone()[0]


def getActualWeek(conn):
    cur = conn.cursor()
    cur.execute("SELECT week from weeks where enddate is null")
    result = cur.fetchone()
    return result[0]


def load_old_frigo_from_csv(db_path, csv_path):
    frigodata = polars.read_csv(csv_path)
    progrs = list(frigodata['Frigo'])
    weeks = list(frigodata['Week'])
    datas = list(frigodata['Data'])
    p1s = list(frigodata['P1'])
    p2s = list(frigodata['P2'])
    p3s = list(frigodata['P3'])
    p4s = list(frigodata['P4'])
    ws = list(frigodata['W'])
    pws = list(frigodata['PW'])

    conn = openDbConn(db_path)
    for i in range(len(progrs)):
        print("insert frigo nr {}".format(progrs[i]))
        insertNewFrigo(conn, progrs[i], weeks[i], datas[i], p1s[i], p2s[i], p3s[i], p4s[i], ws[i], pws[i], None)

    closeDbConn(conn)


def getPlayerLeaderboard(conn, from_frigo=None, to_frigo=None, week=None, only_from_reg=False):
    '''Restituisce 3 vettori di uguale dimensione. Per ogni posto i il vettore
    giocatori contiene il giocatore alla posizione i,vinte il numero di vittorie,
    partecipate il numero di partecipate (ove ha senso).
    Con i parametri di default si restituisce la classifica globale.
    From_frigo e to_frigo servono per un dato intervallo, week solo di una data week.
    Se only_from_reg è True da la classifica globale solo da quando si restituiscono i
    players'''
    giocatori = []
    vinte = []
    partecipate = []

    cur = conn.cursor()

    week_query_part = 'and week=?' if week else ''
    from_frigo_query_part = 'and progr>=?' if from_frigo else ''
    to_frigo_query_part = 'and progr<=?' if to_frigo else ''
    from_reg_query_part = 'and player1 is not null' if only_from_reg else ''

    query = '''WITH PlayerStats AS (
    -- Crea un elenco unico di tutti i giocatori con il conteggio delle partecipazioni
    SELECT player AS nome_giocatore, 
           COUNT(progr) AS partecipate
    FROM (
        SELECT player1 AS player, progr FROM frigos WHERE player1 IS NOT NULL {} {} {}
        UNION ALL
        SELECT player2 AS player, progr FROM frigos WHERE player2 IS NOT NULL {} {} {}
        UNION ALL
        SELECT player3 AS player, progr FROM frigos WHERE player3 IS NOT NULL {} {} {}
        UNION ALL
        SELECT player4 AS player, progr FROM frigos WHERE player4 IS NOT NULL {} {} {}
    ) AS AllPlayers
    GROUP BY player
    ),
    Vittorie AS (
    -- Conteggio delle vittorie per ciascun giocatore
    SELECT winner AS nome_giocatore, 
           COUNT(*) AS vinte
    FROM frigos
    WHERE winner IS NOT NULL {} {} {} {}
    GROUP BY winner
    )

    -- Ora uniamo le statistiche e ordiniamo per vinte e partecipate
    SELECT ps.nome_giocatore, 
       COALESCE(v.vinte, 0) AS vinte, 
       ps.partecipate
    FROM PlayerStats ps
    LEFT JOIN Vittorie v ON ps.nome_giocatore = v.nome_giocatore
    ORDER BY vinte DESC, partecipate ASC;'''.format(week_query_part, from_frigo_query_part, to_frigo_query_part,
                                                    week_query_part, from_frigo_query_part, to_frigo_query_part,
                                                    week_query_part, from_frigo_query_part, to_frigo_query_part,
                                                    week_query_part, from_frigo_query_part, to_frigo_query_part,
                                                    from_reg_query_part, week_query_part, from_frigo_query_part,
                                                    to_frigo_query_part
                                                    )
    parameters = ()
    if week_query_part:
        parameters = (week, week, week, week, week,)
    if from_frigo and not to_frigo:
        parameters = (from_frigo, from_frigo, from_frigo, from_frigo, from_frigo,)
    if to_frigo and not from_frigo:
        parameters = (to_frigo, to_frigo, to_frigo, to_frigo, to_frigo,)
    if to_frigo and from_frigo:
        parameters = (
            from_frigo, to_frigo, from_frigo, to_frigo, from_frigo, to_frigo, from_frigo, to_frigo, from_frigo,
            to_frigo,)
    if only_from_reg:
        parameters = ()

    cur.execute(query, parameters)

    result = cur.fetchall()
    for r in result:
        giocatori.append(r[0])
        vinte.append(r[1])
        partecipate.append(r[2])
    return giocatori, vinte, partecipate


def getLeaderboardPkmn(conn):
    p = []
    w = []
    cur = conn.cursor()
    cur.execute("select pokewinner,count(*) as c from frigos group by pokewinner order by c desc")
    result = cur.fetchall()
    for r in result:
        p.append(r[0])
        w.append(r[1])
    return p, w


def getPartecipiedAtWeek(conn, week, player):
    cur = conn.cursor()
    cur.execute("select count(*) from frigos where week= ? and (player1=? or player2=? or player3=? or player4=?)",
                (week,
                 player, player, player, player,))

    result = cur.fetchone()

    if result[0]:
        return result[0]
    else:
        return 0


def run_custom_query(conn, query):
    conn.execute(query)
    conn.commit()


def getCalippati_old(conn):
    weeks = []
    winners = []
    num_wins = []
    cur = conn.cursor()
    query = '''
        WITH conteggio_vittorie AS (
        SELECT week, winner, COUNT(*) AS num_vittorie
        FROM frigos
        GROUP BY week, winner
        ),
         massimo_vittorie AS (
        SELECT week, MAX(num_vittorie) AS max_vittorie
        FROM conteggio_vittorie
        GROUP BY week
        )
    SELECT cv.week, GROUP_CONCAT(cv.winner, ', ') AS vincitori,cv.num_vittorie
    FROM conteggio_vittorie cv
    JOIN massimo_vittorie mv
    ON cv.week = mv.week AND cv.num_vittorie = mv.max_vittorie
    where cv.week <>(select week from weeks where enddate is null)
    GROUP BY cv.week
    ORDER BY cv.week;
        '''
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        weeks.append(r[0])
        winners.append(r[1])
        num_wins.append(r[2])
    return weeks, winners, num_wins


def getAllMons(conn):
    p = []
    cur = conn.cursor()
    cur.execute("select distinct spawn from spawns")
    result = cur.fetchall()
    for r in result:
        p.append(r[0])
    return p


def getWinsPkmn(conn, pk):
    winners = []
    wins = []
    cur = conn.cursor()
    query = '''
            select * from (select pokewinner,winner, count(*) as c from frigos
            group by pokewinner,winner)t
            where pokewinner=?
            order by c desc, winner asc
            '''
    cur.execute(query, (pk,))
    result = cur.fetchall()
    if not result:
        return [], []
    for r in result:
        winners.append(r[1])
        wins.append(r[2])
    return winners, wins


def getAllPlayers(conn):
    p = []
    cur = conn.cursor()
    cur.execute("select distinct frigante from colli")
    result = cur.fetchall()
    for r in result:
        p.append(r[0])
    return p


def getLatestFrigoNumbers(conn, limit=50):
    '''Restituisce i numeri delle ultime frigo registrate, dalla piu' recente.'''
    cur = conn.cursor()
    cur.execute("SELECT progr FROM frigos ORDER BY progr DESC LIMIT ?", (limit,))
    return {row[0] for row in cur.fetchall()}


def getPlayerFormResults(conn):
    '''Restituisce per ogni partecipante la sequenza cronologica dei risultati
    (progr, vittoria), dove vittoria e' True se ha vinto quella frigo.'''
    cur = conn.cursor()
    cur.execute('''SELECT player, winner, progr FROM (
                       SELECT player1 AS player, winner, progr FROM frigos WHERE player1 IS NOT NULL
                       UNION ALL
                       SELECT player2 AS player, winner, progr FROM frigos WHERE player2 IS NOT NULL
                       UNION ALL
                       SELECT player3 AS player, winner, progr FROM frigos WHERE player3 IS NOT NULL
                       UNION ALL
                       SELECT player4 AS player, winner, progr FROM frigos WHERE player4 IS NOT NULL
                   ) ORDER BY progr''')
    results = {}
    for player, winner, progr in cur.fetchall():
        results.setdefault(player, []).append((progr, player == winner))
    return results


def getPokemonSpawnStatsByPlayer(conn, pokemon):
    '''Per ogni giocatore che ha spawnato `pokemon`, ritorna
    (player, spawn, frigo_giocatore, frigo_con_spawn).'''
    cur = conn.cursor()
    cur.execute('''SELECT s.player, COUNT(*) AS spawn_count,
                          (SELECT COUNT(*) FROM frigos f
                           WHERE f.player1=s.player OR f.player2=s.player
                              OR f.player3=s.player OR f.player4=s.player) AS player_games,
                          COUNT(DISTINCT s.frigo) AS games_with_spawn
                   FROM spawns s
                   WHERE s.spawn=?
                   GROUP BY s.player''', (pokemon,))
    return cur.fetchall()


def getPlayerPokemonStats(conn, player, pokemon):
    '''Statistiche di una coppia player/pokemon: spawn, vittorie, wincon,
    primo/ultimo spawn e (progr, link) della sverginata se il player ha fatto la prima
    vittoria storica di quel pokemon. I frigo sono rappresentati come
    (progr, data).'''
    cur = conn.cursor()
    cur.execute('''SELECT COUNT(*),
                          SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END),
                          MIN(frigo), MAX(frigo)
                   FROM spawns WHERE player=? AND spawn=?''', (player, pokemon))
    spawn_count, wincon_count, first_frigo, last_frigo = cur.fetchone()

    cur.execute('''SELECT COUNT(*) FROM frigos
                   WHERE player1=? OR player2=? OR player3=? OR player4=?''',
                (player, player, player, player))
    games_played = cur.fetchone()[0]

    cur.execute('''SELECT COUNT(*) FROM frigos
                   WHERE winner=? AND pokewinner=?''', (player, pokemon))
    wins_count = cur.fetchone()[0]

    first_spawn = last_spawn = None
    if first_frigo is not None:
        cur.execute("SELECT progr, data FROM frigos WHERE progr=?", (first_frigo,))
        first_spawn = cur.fetchone()
        cur.execute("SELECT progr, data FROM frigos WHERE progr=?", (last_frigo,))
        last_spawn = cur.fetchone()

    cur.execute('''SELECT winner, progr, replay_link FROM frigos
                   WHERE pokewinner=? ORDER BY progr LIMIT 1''', (pokemon,))
    first_win = cur.fetchone()
    sverginata_replay = (
        (first_win[1], first_win[2]) if first_win and first_win[0] == player else None
    )
    return spawn_count, wins_count, wincon_count or 0, games_played, first_spawn, last_spawn, sverginata_replay


def getNumFrigoWithPlayersSpecified(conn):
    cur = conn.cursor()
    cur.execute("select count(*) ar from frigos where player1 is not null")
    result = cur.fetchone()
    return result[0]


def getPlayerInfo(conn, player):
    cur = conn.cursor()
    cur.execute("select count(*) ar from frigos where winner=?", (player,))
    result = cur.fetchone()
    num_wins = result[0]
    winners_whenPlayed = []
    query = '''select winner from frigos where player1=?
    or player2=? or player3=? or player4=?'''
    result = cur.execute(query, (player, player, player, player,))
    for r in result:
        winners_whenPlayed.append(r[0])
    return num_wins, winners_whenPlayed


def getWeeklyGamesAndWinsByPlayer(conn, player):
    cur = conn.cursor()
    result = cur.execute('''SELECT games, wins FROM player_weekly_stats
        WHERE player=? ORDER BY week ASC''', (player,))
    games = []
    wins = []
    for r in result:
        games.append(r[0])
        wins.append(r[1])
    return games, wins


def getMostPokeWinnerByPlayer(conn, player):
    pks = []
    cnts = []
    cur = conn.cursor()
    query = '''select pokewinner,count(*) c
    from frigos
    where winner=?
    group by pokewinner
    order by c desc'''
    result = cur.execute(query, (player,))
    for r in result:
        pks.append(r[0])
        cnts.append(r[1])
    return pks, cnts


def getDistinctPokeByPlayer(conn, player):
    cur = conn.cursor()
    query = '''select count(distinct pokewinner) 
        from frigos where winner=?'''
    result = cur.execute(query, (player,))
    for r in result:
        num = r[0]
    return num


def getLastWinnedFrigo(conn, player):
    cur = conn.cursor()
    query = '''select max(progr) 
        from frigos where winner=?'''
    result = cur.execute(query, (player,))
    for r in result:
        num = r[0]
    return num


def getLastPartecipiedFrigo(conn, player):
    cur = conn.cursor()
    query = '''select max(progr) from frigos where player1=?
        or player2=? or player3=? or player4=?'''
    result = cur.execute(query, (player, player, player, player,))

    for r in result:
        if not r:
            return None
        num = r[0]
    return num


def getNumberPartecipiedSinceLastWin(conn, player):
    cur = conn.cursor()
    query = '''select count(*) from frigos where (player1=? or player2=? or player3 = ? or player4 = ?) and progr >coalesce((
            select max(progr) 
                from frigos where winner=?), 0)'''

    result = cur.execute(query, (player, player, player, player, player))

    for r in result:
        if not r:
            return None
        num = r[0]
    return num


def getTagLastPartecipiers(conn):
    cur = conn.cursor()
    p = []
    query = '''select distinct c.tg_tag from (
        select  distinct player1 as p from frigos where progr>((select max(progr) from frigos)-10)
        union
        select  distinct player2 as p from frigos where progr>((select max(progr) from frigos)-10)
        union
        select  distinct player3 as p from frigos where progr>((select max(progr) from frigos)-10)
        union
        select  distinct player4 as p from frigos where progr>((select max(progr) from frigos)-10)
        )t
        inner join colli c
        on t.p=c.frigante'''
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        p.append(r[0])
    return p


def getNumberOfFrigoPerWeek(conn):
    cur = conn.cursor()
    f = []
    w = []

    query = '''select week,count(*)as c from frigos group by week'''
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        w.append(r[0])
        f.append(r[1])
    return w, f


def getNumberOfFrigoPerDay(conn, start_date):
    cur = conn.cursor()
    cur.execute(
        """
        SELECT '20' || substr(data, 7, 2) || '-' || substr(data, 4, 2) || '-' ||
               substr(data, 1, 2) AS day, COUNT(*)
        FROM frigos
        WHERE data GLOB '[0-3][0-9]/[0-1][0-9]/[0-9][0-9]'
          AND '20' || substr(data, 7, 2) || '-' || substr(data, 4, 2) || '-' ||
              substr(data, 1, 2) >= ?
        GROUP BY day
        """,
        (start_date.isoformat(),),
    )
    return cur.fetchall()


def getWeekStartDates(conn):
    cur = conn.cursor()
    cur.execute('select week,startdate from weeks where startdate is not null')
    return cur.fetchall()


def getWeekDurations(conn):
    cur = conn.cursor()
    cur.execute('''SELECT week, startdate, enddate FROM weeks
                   WHERE startdate IS NOT NULL AND enddate IS NOT NULL''')
    durations = []
    for week, startdate, enddate in cur.fetchall():
        try:
            start = datetime.strptime(startdate, '%d/%m/%y')
            end = datetime.strptime(enddate, '%d/%m/%y')
        except (TypeError, ValueError):
            continue
        durations.append((week, (end - start).days))
    return durations


def getRatingPlayer(conn, player):
    cur = conn.cursor()
    rating = None
    rd = None

    query = '''select rating,rd from glicko where player=?'''
    result = cur.execute(query, (player,))
    for r in result:
        rating = r[0]
        rd = r[1]
    return rating, rd


def setRatingPlayer(conn, player, new_rating, new_pd):
    cur = conn.cursor()
    query = '''update glicko set rating=?,rd=? where player=?'''
    cur.execute(query, (new_rating, new_pd, player,))
    conn.commit()


def getFrigoFromTo(conn, from_f, to_f):
    p1 = []
    p2 = []
    p3 = []
    p4 = []
    w = []
    pw = []
    progr = []
    replay_link = []
    query = '''select player1,player2,player3,player4,winner,pokewinner,progr,replay_link from frigos where progr>=? and progr<=? order by progr'''

    cur = conn.cursor()
    cur.execute(query, (from_f, to_f,))
    result = cur.fetchall()
    for r in result:
        p1.append(r[0])
        p2.append(r[1])
        p3.append(r[2])
        p4.append(r[3])
        w.append(r[4])
        pw.append(r[5])
        progr.append(r[6])
        replay_link.append(r[7])
    return p1, p2, p3, p4, w, pw, progr, replay_link


def getTrueskillRatingPlayer(conn, player):
    cur = conn.cursor()
    mu = None
    sigma = None

    query = '''select mu,sigma from trueskill where frigante=?'''
    result = cur.execute(query, (player,))
    for r in result:
        mu = r[0]
        sigma = r[1]
    return mu, sigma


def setTrueskillRatingPlayer(conn, player, new_mu, new_sigma):
    cur = conn.cursor()
    query = '''update trueskill set mu=?,sigma=? where frigante=?'''
    cur.execute(query, (new_mu, new_sigma, player,))
    conn.commit()


def closeweek(conn, w, dt):
    conn.execute("update weeks set enddate=? where week=?",
                 (dt, w))
    conn.commit()


def newweek(conn, w, dt):
    conn.execute("insert into weeks (week,startdate)values(?,?)",
                 (w, dt))
    conn.commit()


def insertCalippo(conn, w, p, wns):
    conn.execute('''insert into califfato(week,califfo,wins)
                    values(?,?,?)''',
                 (w, p, wns))
    conn.commit()


def getCurrentSeason(conn):
    cur = conn.cursor()
    cur.execute("SELECT stagione, from_frigo FROM stagioni WHERE to_frigo IS NULL")
    return cur.fetchone()


def getSeasons(conn):
    '''Tutte le stagioni in ordine cronologico: nome, limiti frigo, vincitore.'''
    cur = conn.cursor()
    cur.execute('''SELECT stagione, from_frigo, to_frigo, winner
                   FROM stagioni ORDER BY from_frigo''')
    return cur.fetchall()


def getSeasonsWithDates(conn):
    '''Tutte le stagioni in ordine cronologico, incluse le date.'''
    cur = conn.cursor()
    cur.execute('''SELECT stagione, from_frigo, to_frigo, winner, startdate, enddate
                   FROM stagioni ORDER BY from_frigo''')
    return cur.fetchall()


def getSeasonDates(conn, stagione):
    cur = conn.cursor()
    cur.execute("SELECT startdate, enddate FROM stagioni WHERE stagione=?", (stagione,))
    return cur.fetchone()


def closeSeason(conn, stagione, to_frigo, winner):
    conn.execute("UPDATE stagioni SET to_frigo=?, winner=? WHERE stagione=?",
                 (to_frigo, winner, stagione))
    conn.commit()


def reopenLastSeason(conn, expected_season=None):
    '''Riapre l'ultima stagione chiusa, solo se non sono state giocate frigo
    dopo la sua chiusura. Rimuove anche l'eventuale stagione successiva vuota
    creata dal flusso di chiusura. Ritorna il nome della stagione riaperta o
    None se le condizioni di sicurezza non sono rispettate.'''
    cur = conn.cursor()
    cur.execute('''SELECT stagione, from_frigo, to_frigo
                   FROM stagioni WHERE to_frigo IS NOT NULL
                   ORDER BY from_frigo DESC LIMIT 1''')
    latest = cur.fetchone()
    if not latest:
        return None

    stagione, from_frigo, to_frigo = latest
    if expected_season is not None and stagione != expected_season:
        return None
    cur.execute("SELECT stagione, from_frigo FROM stagioni WHERE to_frigo IS NULL")
    current = cur.fetchone()
    cur.execute("SELECT MAX(progr) FROM frigos")
    max_frigo = cur.fetchone()[0] or 0

    if current:
        current_name, current_from = current
        if current_from != to_frigo + 1 or max_frigo != to_frigo:
            return None
        cur.execute("DELETE FROM stagioni WHERE stagione=? AND to_frigo IS NULL", (current_name,))
    elif max_frigo != to_frigo:
        return None

    cur.execute("UPDATE stagioni SET to_frigo=NULL, winner=NULL WHERE stagione=?", (stagione,))
    conn.commit()
    return stagione


def newSeason(conn, stagione, from_frigo, startdate, enddate, fmt='champ'):
    conn.execute("INSERT INTO stagioni (stagione, from_frigo, startdate, enddate, format) VALUES (?, ?, ?, ?, ?)",
                 (stagione, from_frigo, startdate, enddate, fmt))
    conn.commit()


def getSeasonOrdinal(conn, stagione):
    '''Posizione cronologica (1-based) della stagione tra tutte quelle in stagioni,
    in base a from_frigo.'''
    cur = conn.cursor()
    cur.execute('''SELECT COUNT(*) FROM stagioni
                   WHERE from_frigo <= (SELECT from_frigo FROM stagioni WHERE stagione=?)''',
                (stagione,))
    return cur.fetchone()[0]


def getSeasonWinCount(conn, player):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM stagioni WHERE winner=?", (player,))
    result = cur.fetchone()
    return result[0] if result[0] else 0


def getCaliffi(conn, weeks=None):
    '''Albo dei califfi, eventualmente limitato alle settimane `weeks`.'''
    califfi = {}
    query = '''select califfo, week from califfato'''
    cur = conn.cursor()
    cur.execute(query)
    result = [r for r in cur.fetchall() if weeks is None or r[1] in weeks]
    for res in result:
        if '-' in res[0]:
            cals = res[0].split('-')
            for c in cals:
                if c in califfi:
                    califfi[c]['califfi'] = califfi[c]['califfi'] + 1
                    califfi[c]['califfi_cond'] = califfi[c]['califfi_cond'] + 1
                else:
                    califfi[c] = {}
                    califfi[c]['califfi'] = 1
                    califfi[c]['califfi_cond'] = 1
        else:
            if res[0] in califfi:
                califfi[res[0]]['califfi'] = califfi[res[0]]['califfi'] + 1
            else:
                califfi[res[0]] = {}
                califfi[res[0]]['califfi'] = 1
                califfi[res[0]]['califfi_cond'] = 0
    califfi_lista = [(nome, dati) for nome, dati in califfi.items()]
    califfi = sorted(califfi_lista, key=lambda x: (-x[1]['califfi'], x[1]['califfi_cond']))
    return califfi


def getSpawnsWithWinsOfPokemon(conn, pokemon):
    query = '''select spawn,pokewinner from (
    select distinct frigo,spawn from spawns)s
    inner join frigos f on s.frigo=f.progr
    where spawn=?'''

    spawns = []
    wins = []
    cur = conn.cursor()
    cur.execute(query, (pokemon,))
    result = cur.fetchall()
    for r in result:
        spawns.append(r[0])
        wins.append(r[1])
    spawns_count = len(spawns)
    wins_count = len([w for w in wins if w == pokemon])
    return spawns_count, wins_count


def getSverginatiByPlayer(conn, player):
    """Pokémon vinti per la prima volta da questo giocatore, in ordine cronologico."""
    cur = conn.cursor()
    cur.execute('''
        SELECT f.pokewinner
        FROM frigos f
        WHERE f.winner = ?
          AND f.progr = (
              SELECT MIN(f2.progr)
              FROM frigos f2
              WHERE f2.pokewinner = f.pokewinner
          )
        ORDER BY f.progr
    ''', (player,))
    return [row[0] for row in cur.fetchall()]


def getUnicumByPlayer(conn, player):
    query = ''' SELECT pokewinner,num_wins FROM (
            SELECT pokewinner, winner, COUNT(*) AS num_wins
            FROM frigos
            GROUP BY pokewinner, winner
            HAVING pokewinner IN (
                SELECT pokewinner FROM frigos GROUP BY pokewinner HAVING COUNT(DISTINCT winner) = 1))q
            WHERE winner=?'''

    animali = []
    wins = []
    cur = conn.cursor()
    cur.execute(query, (player,))
    result = cur.fetchall()
    for r in result:
        animali.append(r[0])
        wins.append(r[1])
    return animali, wins


def getPokemonWinningPlayers(conn, pokemon):
    """Return distinct players who have won with this Pokémon as pokewinner."""
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT winner FROM frigos WHERE pokewinner=?", (pokemon,))
    return [row[0] for row in cur.fetchall()]


def getStolenUnicumsFromPlayer(conn, player):
    """Return (thief, Pokémon) pairs for this player's unicums later won by others."""
    cur = conn.cursor()
    cur.execute('''
        SELECT stolen.winner, stolen.pokewinner
        FROM frigos original
        JOIN frigos stolen ON stolen.pokewinner = original.pokewinner
        WHERE original.winner=?
          AND original.progr=(
              SELECT MIN(first.progr)
              FROM frigos first
              WHERE first.pokewinner=original.pokewinner
          )
          AND stolen.progr > original.progr
          AND stolen.winner != original.winner
          AND stolen.progr=(
              SELECT MIN(first_stolen.progr)
              FROM frigos first_stolen
              WHERE first_stolen.pokewinner=original.pokewinner
                AND first_stolen.progr > original.progr
                AND first_stolen.winner != original.winner
          )
        ORDER BY stolen.progr
    ''', (player,))
    return cur.fetchall()


def getStolenUnicumsByPlayer(conn, player):
    """Return (former_owner, Pokémon) pairs stolen by player in chronological order."""
    cur = conn.cursor()
    cur.execute('''
        SELECT original.winner, f.pokewinner
        FROM frigos f
        JOIN frigos original ON original.pokewinner=f.pokewinner
        WHERE f.winner=?
          AND original.progr=(
              SELECT MIN(first.progr)
              FROM frigos first
              WHERE first.pokewinner=f.pokewinner AND first.progr < f.progr
          )
          AND (
              SELECT COUNT(DISTINCT prior.winner)
              FROM frigos prior
              WHERE prior.pokewinner=f.pokewinner AND prior.progr < f.progr
          )=1
          AND original.winner != f.winner
        ORDER BY f.progr
    ''', (player,))
    return cur.fetchall()


def getStolenUnicumCounts(conn):
    """Count wins where a Pokémon had exactly one prior winning player,
    and the winner is someone other than that original owner.

    Unicum status is evaluated immediately before each frigo, so later wins
    by additional players do not erase an earlier theft.
    """
    cur = conn.cursor()
    cur.execute('''
        SELECT f.winner, COUNT(*) AS steals
        FROM frigos f
        WHERE (
            SELECT COUNT(DISTINCT prior.winner)
            FROM frigos prior
            WHERE prior.pokewinner=f.pokewinner AND prior.progr < f.progr
        ) = 1
          AND f.winner != (
            SELECT prior.winner
            FROM frigos prior
            WHERE prior.pokewinner=f.pokewinner AND prior.progr < f.progr
            ORDER BY prior.progr
            LIMIT 1
        )
        GROUP BY f.winner
        ORDER BY steals DESC, f.winner COLLATE NOCASE
    ''')
    return cur.fetchall()


def UnicumLadder(conn):
    query = '''select * from (
    select winner,count(*)as c from (
    SELECT pokewinner, winner, COUNT(*) AS numero_gol
    FROM frigos
    GROUP BY pokewinner, winner
    HAVING pokewinner IN (
        SELECT pokewinner
        FROM frigos
        GROUP BY pokewinner
        HAVING COUNT(DISTINCT winner) = 1
        ) )q group by winner
    )t order by c desc'''

    players = []
    unici = []
    cur = conn.cursor()
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        players.append(r[0])
        unici.append(r[1])
    return players, unici


def getNonVincenti(conn):
    '''Ritorna la lista dei "cessi" (animali mai vincitori di una frigo) insieme
    al numero di volte in cui sono stati tentati come wincon (spawns.winconato)
    e quindi, essendo cessi, hanno fallito la sverginata.'''
    query = '''select s.spawn, coalesce(w.tentativi, 0) as tentativi from (
    select distinct spawn from spawns
    )s left outer join
    (select distinct pokewinner from frigos)f
    on f.pokewinner=s.spawn
    left outer join
    (select spawn, count(*) as tentativi from spawns where winconato=1 group by spawn)w
    on w.spawn=s.spawn
    where f.pokewinner is null
    order by s.spawn'''

    spwaws = []
    cur = conn.cursor()
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        spwaws.append((r[0], r[1]))
    return spwaws


def countPokewinners(conn):
    '''Quanti animali diversi hanno vinto almeno una frigo.'''
    cur = conn.cursor()
    cur.execute('select count(distinct pokewinner) from frigos')
    return cur.fetchone()[0]


def getPokemonWinsPerSpawns(conn):
    query = '''select * from (
select t1.animale as animale,spawns,wins,wins*10000/spawns as wr from (
select spawn as animale,count(*)spawns  from (
    select distinct frigo,spawn from spawns)s
    group by spawn)t1
join (
select pokewinner as animale,count(*) wins from(
select distinct progr,pokewinner from 
frigos f inner join spawns s
on f.progr=s.frigo)i
group by pokewinner)t2
on t1.animale=t2.animale)q
where animale not like 'Arceus%'
order by wr desc'''

    animali = []
    spawns = []
    wins = []
    cur = conn.cursor()
    cur.execute(query)
    result = cur.fetchall()
    for r in result:
        animali.append(r[0])
        spawns.append(r[1])
        wins.append(r[2])
    return animali, spawns, wins


def getUniciVincentiInWeek(conn, week):
    query = '''select distinct pokewinner,winner from frigos where week=?
        and pokewinner not in (select distinct pokewinner from frigos where week<?
        )'''

    cessi = []
    sverginatori = []
    cur = conn.cursor()
    cur.execute(query, (week, week,))
    result = cur.fetchall()
    for r in result:
        cessi.append(r[0])
        sverginatori.append((r[1]))
    return cessi,sverginatori


def getWeekInfo(conn,week):
    cur = conn.cursor()
    cur.execute("select startdate,enddate from weeks where week= ?",
                (week,))

    result = cur.fetchone()

    if result:
        return result[0],result[1] #startdate,enddate
    else:
        return None,None


def getSinceHowManyFrigosSpawn(conn, pokemon):
    query = '''select count(*) from frigos where progr>(select max(frigo) from spawns
        where spawn=?)'''


    cur = conn.cursor()
    cur.execute(query, (pokemon,))
    result = cur.fetchone()

    if result:
        return result[0]
    return 10000


def getLastFrigoWonByMon(conn, pokemon):
    '''Numero dell\'ultima frigo (frigos.progr più alto) vinta con questo
    animale come pokewinner, o None se non ha mai vinto.'''
    cur = conn.cursor()
    cur.execute("SELECT MAX(progr) FROM frigos WHERE pokewinner=?", (pokemon,))
    result = cur.fetchone()
    return result[0] if result else None


def hasPokemonEverWon(conn, pokemon):
    """True se questo pokemon ha gia' vinto una frigo prima di quella corrente."""
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM frigos WHERE pokewinner=? LIMIT 1", (pokemon,))
    return cur.fetchone() is not None


def getFirstWinnerOfMon(conn, pokemon):
    '''Chi ha sverginato questo animale (il player che ha vinto la prima frigo
    in cui compare come pokewinner, secondo mon_first_win) e il numero di
    quella frigo. Ritorna (player, progr) o (None, None) se non ha mai vinto.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT f.winner, f.progr
        FROM mon_first_win m
        JOIN frigos f ON f.progr = m.first_win_progr
        WHERE m.mon=?
    ''', (pokemon,))
    result = cur.fetchone()
    if not result:
        return None, None
    return result[0], result[1]


def getWinconCountForPokemon(conn, pokemon):
    '''Quante volte questo animale è stato l'ultimo pokemon in campo (wincon,
    colonna spawns.winconato) per il suo giocatore, indipendentemente dal
    fatto che quel giocatore abbia poi vinto la frigo.'''
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM spawns WHERE spawn=? AND winconato=1", (pokemon,))
    result = cur.fetchone()
    return result[0] if result else 0


def getTopWinconedMons(conn, limit=10):
    '''I `limit` animali scelti più spesso come wincon (spawns.winconato),
    indipendentemente da chi li ha spawnati. Ritorna una lista di tuple
    (spawn, wincon_cnt, wins), dove wins e' quante di quelle volte il
    giocatore che ha tentato la wincon ha poi effettivamente vinto la frigo.
    Ordinata per wincon_cnt decrescente.'''
    cur = conn.cursor()
    cur.execute('''SELECT s.spawn, COUNT(*) AS wincon_cnt,
               SUM(CASE WHEN f.winner = s.player THEN 1 ELSE 0 END) AS wins
        FROM spawns s
        JOIN frigos f ON f.progr = s.frigo
        WHERE s.winconato=1
        GROUP BY s.spawn
        ORDER BY wincon_cnt DESC
        LIMIT ?''', (limit,))
    return cur.fetchall()


def getTopWinconizerForMon(conn, mon):
    '''Tra i giocatori che hanno spawnato questo animale, quello che lo ha
    scelto come wincon (spawns.winconato) nella percentuale più alta rispetto
    alle volte in cui lo ha spawnato. Ritorna (player, wincon_cnt, spawn_cnt)
    o (None, 0, 0) se nessuno lo ha mai winconato.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT player,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE spawn=?
        GROUP BY player
        HAVING wincon_cnt > 0
        ORDER BY (wincon_cnt * 1.0 / spawn_cnt) DESC, wincon_cnt DESC
        LIMIT 1
    ''', (mon,))
    result = cur.fetchone()
    if not result:
        return None, 0, 0
    return result[0], result[1], result[2]


def getMostFrequentWinconizerForMon(conn, mon):
    '''Tra i giocatori che hanno spawnato questo animale, quello che lo ha
    scelto come wincon (spawns.winconato) il maggior numero di volte in
    assoluto. Ritorna (player, wincon_cnt, spawn_cnt) o (None, 0, 0) se
    nessuno lo ha mai winconato.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT player,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE spawn=?
        GROUP BY player
        HAVING wincon_cnt > 0
        ORDER BY wincon_cnt DESC, (wincon_cnt * 1.0 / spawn_cnt) DESC
        LIMIT 1
    ''', (mon,))
    result = cur.fetchone()
    if not result:
        return None, 0, 0
    return result[0], result[1], result[2]


def getPreferredWinconByPlayer(conn, player):
    '''Tra gli animali spawnati da questo giocatore, quello scelto come wincon
    (spawns.winconato) nella percentuale più alta rispetto alle volte in cui lo
    ha spawnato. Ritorna (mon, wincon_cnt, spawn_cnt) o (None, 0, 0) se il
    giocatore non ha mai winconato nulla.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE player=?
        GROUP BY spawn
        HAVING wincon_cnt > 0
        ORDER BY (wincon_cnt * 1.0 / spawn_cnt) DESC, wincon_cnt DESC
        LIMIT 1
    ''', (player,))
    result = cur.fetchone()
    if not result:
        return None, 0, 0
    return result[0], result[1], result[2]


def getMostWinconedByPlayer(conn, player):
    '''Tra gli animali spawnati da questo giocatore, quello scelto come wincon
    (spawns.winconato) il maggior numero di volte in assoluto. Ritorna
    (mon, wincon_cnt, spawn_cnt) o (None, 0, 0) se il giocatore non ha mai
    winconato nulla.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE player=?
        GROUP BY spawn
        HAVING wincon_cnt > 0
        ORDER BY wincon_cnt DESC, (wincon_cnt * 1.0 / spawn_cnt) DESC
        LIMIT 1
    ''', (player,))
    result = cur.fetchone()
    if not result:
        return None, 0, 0
    return result[0], result[1], result[2]


def getTopPreferredWinconsByPlayer(conn, player, limit=10):
    '''I `limit` animali spawnati da questo giocatore scelti come wincon
    (spawns.winconato) con la percentuale più alta rispetto alle volte in cui
    li ha spawnati. Ritorna una lista di tuple (mon, wincon_cnt, spawn_cnt)
    ordinata per percentuale decrescente.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE player=?
        GROUP BY spawn
        HAVING wincon_cnt > 0
        ORDER BY (wincon_cnt * 1.0 / spawn_cnt) DESC, wincon_cnt DESC
        LIMIT ?
    ''', (player, limit))
    return cur.fetchall()


def getTopMostWinconedByPlayer(conn, player, limit=10):
    '''I `limit` animali spawnati da questo giocatore scelti come wincon
    (spawns.winconato) il maggior numero di volte in assoluto. Ritorna una
    lista di tuple (mon, wincon_cnt, spawn_cnt) ordinata per wincon_cnt
    decrescente.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE player=?
        GROUP BY spawn
        HAVING wincon_cnt > 0
        ORDER BY wincon_cnt DESC, (wincon_cnt * 1.0 / spawn_cnt) DESC
        LIMIT ?
    ''', (player, limit))
    return cur.fetchall()


# Animali con più di questo numero di frigo di assenza dall'intero storico non vengono mostrati
DESAPARECIDOS_MAX_GLOBAL_SINCE = 500


def getMonsMissingTheLongest(conn, limit=10, player=None):
    '''Animali che non spawnano da più tempo. Se `player` è dato, considera solo
    le frigo giocate da quel giocatore (come partecipante, player1..player4) e
    conta quante di quelle frigo sono state giocate dopo l'ultimo spawn.'''
    cur = conn.cursor()
    # Esclusi gli animali assenti da troppo tempo in generale (vedi DESAPARECIDOS_MAX_GLOBAL_SINCE)
    global_filter = '''spawn in (select spawn from spawns group by spawn
            having (select count(*) from frigos where progr > max(frigo)) <= :max_global)'''
    if player is None:
        query = '''select spawn, (select count(*) from frigos where progr > max(frigo)) as since
            from spawns
            where {}
            group by spawn
            order by since desc
            limit :limit'''.format(global_filter)
    else:
        query = '''select spawn, (select count(*) from frigos
                where (player1=:p or player2=:p or player3=:p or player4=:p) and progr > max(frigo)) as since
            from spawns
            where frigo in (select progr from frigos
                where player1=:p or player2=:p or player3=:p or player4=:p)
                and {}
            group by spawn
            order by since desc
            limit :limit'''.format(global_filter)
    params = {'max_global': DESAPARECIDOS_MAX_GLOBAL_SINCE, 'limit': limit}
    if player is not None:
        params['p'] = player

    mons = []
    since = []
    cur.execute(query, params)
    result = cur.fetchall()
    for r in result:
        mons.append(r[0])
        since.append(r[1])
    return mons, since


def getCessiWinconByPlayer(conn, player):
    '''Un "cesso" è un animale che, al momento in cui è stato usato come ultimo
    pokemon (wincon, colonna spawns.winconato) da un giocatore in una frigo, non
    aveva ancora mai vinto una frigo (indipendentemente da chi l'avesse usato).
    Restituisce (tentativi, vittorie): quante volte il giocatore ha tentato la
    wincon con un cesso e quante di quelle volte ha effettivamente sverginato
    quell'animale.

    Letto dalla cache player_cesso_stats (mantenuta incrementalmente da
    db.updateStatsCacheForFrigo a ogni nuova frigo inserita).'''
    cur = conn.cursor()
    cur.execute("SELECT tentativi, vinte FROM player_cesso_stats WHERE player=?", (player,))
    result = cur.fetchone()
    if not result:
        return 0, 0
    return result[0], result[1]


def getCessiSpawnsByPlayer(conn, player):
    '''In quante frigo giocate il giocatore ha avuto in squadra almeno un "cesso"
    (un animale che, al momento dello spawn, non aveva ancora mai vinto una frigo),
    indipendentemente dal fatto che sia stato poi usato come wincon (spawns.winconato).
    Conta le frigo, non i singoli spawn: più cessi nella stessa frigo contano una volta sola.

    Letto dalla cache player_cesso_stats (mantenuta incrementalmente da
    db.updateStatsCacheForFrigo a ogni nuova frigo inserita).'''
    cur = conn.cursor()
    cur.execute("SELECT cessi_spawnati FROM player_cesso_stats WHERE player=?", (player,))
    result = cur.fetchone()
    if not result or result[0] is None:
        return 0
    return result[0]


def getWinconPopularityForAllMons(conn):
    '''Per ogni animale mai scelto come wincon (spawns.winconato=1), quante volte
    è stato winconato in totale e da quanti giocatori distinti. Usato per il calcolo
    della "popolarità" di una wincon nell'edginess score (worker.edginessRanking).
    Ritorna una lista di tuple (mon, wincon_cnt, distinct_players).'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn, COUNT(*) AS wincon_cnt, COUNT(DISTINCT player) AS distinct_players
        FROM spawns
        WHERE winconato=1
        GROUP BY spawn
    ''')
    return cur.fetchall()


def getWinconedMonsByPlayer(conn, player):
    '''Tutti gli animali scelti come wincon (spawns.winconato=1) da questo giocatore,
    con quante volte ciascuno, senza limite (a differenza di getTopMostWinconedByPlayer).
    Usato per il calcolo dell'edginess score (worker.edginessRanking).
    Ritorna una lista di tuple (mon, wincon_cnt).'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn, COUNT(*) AS wincon_cnt
        FROM spawns
        WHERE player=? AND winconato=1
        GROUP BY spawn
    ''', (player,))
    return cur.fetchall()


def getCessiWinconStatsForRange(conn, from_frigo, to_frigo):
    '''Come getCessiWinconByPlayer ma calcolato al volo per un intervallo di frigo
    (from_frigo/to_frigo inclusi) invece che sull\'intera storia, per stat di fine
    stagione. Un tentativo (spawns.winconato=1) e\' su un "cesso" se, al progr di
    quella frigo, l\'animale non aveva ancora mai vinto una frigo (in tutta la
    storia, non solo nella stagione). Ritorna una lista di tuple
    (player, tentativi, vinte).'''
    cur = conn.cursor()
    cur.execute('''
        SELECT s.player,
               SUM(CASE WHEN NOT EXISTS (
                        SELECT 1 FROM frigos f2 WHERE f2.pokewinner = s.spawn AND f2.progr < s.frigo
                   ) THEN 1 ELSE 0 END) AS tentativi,
               SUM(CASE WHEN NOT EXISTS (
                        SELECT 1 FROM frigos f2 WHERE f2.pokewinner = s.spawn AND f2.progr < s.frigo
                   ) AND f.winner = s.player AND f.pokewinner = s.spawn THEN 1 ELSE 0 END) AS vinte
        FROM spawns s
        JOIN frigos f ON f.progr = s.frigo
        WHERE s.winconato = 1 AND s.frigo BETWEEN ? AND ?
        GROUP BY s.player
        HAVING tentativi > 0
    ''', (from_frigo, to_frigo))
    return cur.fetchall()


def getTopWinconedMonsForRange(conn, from_frigo, to_frigo, limit=10):
    '''Come getTopWinconedMons ma limitato alle frigo con progr tra from_frigo e
    to_frigo (inclusi), per stat di fine stagione.'''
    cur = conn.cursor()
    cur.execute('''SELECT s.spawn, COUNT(*) AS wincon_cnt,
               SUM(CASE WHEN f.winner = s.player THEN 1 ELSE 0 END) AS wins
        FROM spawns s
        JOIN frigos f ON f.progr = s.frigo
        WHERE s.winconato=1 AND s.frigo BETWEEN ? AND ?
        GROUP BY s.spawn
        ORDER BY wincon_cnt DESC
        LIMIT ?''', (from_frigo, to_frigo, limit))
    return cur.fetchall()


def getTopWinconedMonsWithRateForRange(conn, from_frigo, to_frigo, limit=5):
    '''I `limit` animali scelti più spesso come wincon (spawns.winconato) tra le frigo
    con progr tra from_frigo e to_frigo (inclusi), insieme al numero di volte in cui
    sono stati spawnati in totale nello stesso intervallo. Ritorna una lista di tuple
    (spawn, wincon_cnt, spawn_cnt), ordinata per wincon_cnt decrescente.'''
    cur = conn.cursor()
    cur.execute('''
        SELECT spawn,
               SUM(CASE WHEN winconato=1 THEN 1 ELSE 0 END) AS wincon_cnt,
               COUNT(*) AS spawn_cnt
        FROM spawns
        WHERE frigo BETWEEN ? AND ?
        GROUP BY spawn
        HAVING wincon_cnt > 0
        ORDER BY wincon_cnt DESC
        LIMIT ?
    ''', (from_frigo, to_frigo, limit))
    return cur.fetchall()