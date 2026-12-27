from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.constants import ChatType
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    CommandHandler,
    filters,
)
from dotenv import load_dotenv
from functools import partial
import asyncio
import csv
from datetime import datetime
import html
import os
import re
import requests
import time

import db
import replay_reader
import worker

load_dotenv()
SUPER_USERS = [int(uid) for uid in os.environ.get('SUPER_USERS', '').split(',') if uid.strip()]

TROLL_USERNAME = os.environ.get('TROLL_USERNAME', '').lstrip('@').lower()
TROLL_COOLDOWN_SECONDS = 120
TROLL_BAN_SECONDS = 5 * 60

# user_id -> unix timestamp of their last replay post
_troll_last_replay = {}
# user_id -> unix timestamp until which they are banned
_troll_banned_until = {}

# chat_id -> {"user_id": id of the superuser who closed the season, "from_frigo": first frigo of the new season}
_pending_new_season = {}

# chat_id -> {"senders": {user_id: mention_html}, "last_time": unix timestamp of last "F"}
_f_tracker = {}
F_WINDOW_SECONDS = 5 * 60
F_THRESHOLD = 4


FORMAT_SUFFIX_RE = re.compile(r',\s*(sv|champions|champ|all)\s*$', re.IGNORECASE)


def split_format(text, default='champ'):
    '''Da "/cmd argomenti, formato" a (argomenti, formato).'''
    arguments = re.sub(r'^/\w+(@\w+)?', '', text).strip()
    match = FORMAT_SUFFIX_RE.search(arguments)
    if not match:
        return arguments, default
    fmt = match.group(1).lower()
    return arguments[:match.start()].strip(), 'champ' if fmt == 'champions' else fmt


async def log_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    message = update.effective_message
    if not message or not message.text:
        return
    command = message.text.split()[0].split('@')[0].split(',')[0]
    chat = update.effective_chat
    in_group = chat.type in ('group', 'supergroup')

    conn = db.openDbConn(path)
    db.logCommand(conn, chat.id, command, in_group)
    db.closeDbConn(conn)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    user = update.message.from_user
    if user.username and user.username.lower() == TROLL_USERNAME:
        _troll_last_replay[user.id] = time.time()

    # i replay Champions arrivano con host diversi: si usa il link canonico
    link = replay_reader.champ_replay_link(update.message.text) or update.message.text
    try:
        result = worker.insertResult(path, link)
    except requests.RequestException:
        await update.message.reply_text('Non riesco a scaricare il replay, riprova o mandami l\'html')
        return
    await _reply_insert_result(update, result)


async def handle_replay_html(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    # replay salvato come .html (pagina "Save replay"): il log e' nel file, quindi
    # niente download dal link; stessa elaborazione di replay_reader/worker usata
    # dallo script insert_replay_html.py
    user = update.message.from_user
    if user.username and user.username.lower() == TROLL_USERNAME:
        _troll_last_replay[user.id] = time.time()

    tg_file = await update.message.document.get_file()
    raw = bytes(await tg_file.download_as_bytearray())
    try:
        link, log_text = replay_reader.read_replay_html(raw.decode('utf-8', errors='replace'))
    except ValueError as e:
        await update.message.reply_text('Non riesco a leggere questo replay: {}'.format(e))
        return
    if not link:
        await update.message.reply_text('Id del replay non trovato nell\'HTML')
        return

    parsed = replay_reader.parse_replay_log(log_text)
    result = worker.insertResult(path, link, parsed=parsed)
    await _reply_insert_result(update, result)


async def _reply_insert_result(update: Update, result):
    message, leader_alert, pokemon_recap, quadriello_alert = result
    if message:
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
    if pokemon_recap:
        await update.message.reply_text(pokemon_recap, parse_mode='HTML')
    if quadriello_alert:
        await update.message.reply_text(quadriello_alert, parse_mode='HTML')
    if leader_alert:
        await update.message.reply_text(leader_alert, parse_mode='HTML')
    return


async def troll_guard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    private = update.effective_chat.type == ChatType.PRIVATE
    if not user or not user.username or user.username.lower() != TROLL_USERNAME or private:
        # only the troll user is subject to this guard; everyone else is unaffected
        return

    now = time.time()

    ban_until = _troll_banned_until.get(user.id)
    if ban_until and now < ban_until:
        raise ApplicationHandlerStop

    last_replay = _troll_last_replay.get(user.id)
    if last_replay and now - last_replay < TROLL_COOLDOWN_SECONDS:
        await update.message.reply_text('col cazzo Felaco che ti metti a spammare comandi')
        await update.message.reply_text("ti ho appena registrato la tua merda di frigo, adesso te ne stai zitto")
        _troll_banned_until[user.id] = now + TROLL_BAN_SECONDS
        raise ApplicationHandlerStop


def is_f_message(text):
    text = text.strip().lower()
    if not text:
        return False

    # Clear refusals or postponements should not count as an eager F.
    if re.search(r'\bbasta\b|\bf\+?\s+(?:tra|fra)\s+\d+\b|\bper i prossimi\b|\bultima volta che\b', text):
        return False

    if re.search(r'(?<!\w)f\+?(?!\w)', text):
        return True

    # A few common affirmative replies don't need to contain the letter F.
    # Match standalone phrases/words so e.g. "siamo cotti" doesn't count as "sia".
    return bool(re.fullmatch(r'(?:(?:io)\s+)?ci sono[.!?]*|ultima(?:\s+dai)?[.!?]*|sia[.!?]*|possibile[.!?]*', text))


async def f_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in ('group', 'supergroup') or not is_f_message(update.message.text or ''):
        return

    user = update.message.from_user
    now = time.time()

    state = _f_tracker.get(chat.id)
    if state and now - state['last_time'] > F_WINDOW_SECONDS:
        state = None

    if state is None:
        state = {'senders': {}, 'last_time': now}
        _f_tracker[chat.id] = state

    state['last_time'] = now
    if user.username:
        state['senders'][user.id] = '@{}'.format(user.username)
    else:
        state['senders'][user.id] = user.mention_html(user.first_name)

    if len(state['senders']) >= F_THRESHOLD:
        tags = " \n".join(state['senders'].values())
        del _f_tracker[chat.id]
        await context.bot.send_message(
            chat.id, 'loggare\n{}'.format(tags), parse_mode='HTML'
        )
    return


async def winrate_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    include_occasional = arguments.lower() in ('full', 'tutti')
    await update.message.reply_text(
        worker.rank_winrate(path, include_occasional, fmt=fmt), parse_mode='HTML',
        reply_markup=ReplyKeyboardRemove()
    )
    return


async def global_rank_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'all')
    await update.message.reply_text(
        worker.rank_all(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def week_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.rank_week(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def animali_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.rank_pkmn(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def season_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    if arguments:
        selector = arguments
        result, error = worker.sisoDetails(path, selector, fmt=fmt)
        if error:
            await update.message.reply_text(
                error, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
            )
            return
        message, plot_path, caption = result
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        if plot_path:
            await update.message.reply_photo(
                plot_path, caption=caption, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
            )
        return

    await update.message.reply_text(
        worker.rank_season(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def sisograph_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        return
    plot_path = worker.sisoProgression(path, fmt=fmt)

    await update.message.reply_photo(
        plot_path, caption='Andamento classifica siso', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def score_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.global_score(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def query_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    command = update.message.text
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Ti piacerebbe, porco', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    execution = worker.run_query(command.replace('/query ', ''), path)

    if execution:
        mess = "Fatto"
    else:
        mess = 'Ma che cazzo hai scritto, non funziona'
    await update.message.reply_text(
        mess, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def closeweek_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Che è, ti vuoi cheattare il califfo?', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    message = worker.closeWeek(path, fmt=fmt)
    await update.message.reply_text(
        message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def closeseason_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Ti piacerebbe, porco', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    stagione, message = worker.closeSeasonPreview(path)
    if stagione is None:
        await update.message.reply_text(message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove())
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Sì, chiudi", callback_data="csz_confirm"),
        InlineKeyboardButton("❌ No, lascia stare", callback_data="csz_cancel"),
    ]])
    await update.message.reply_text(message, parse_mode='HTML', reply_markup=keyboard)
    return


async def closeseason_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    query = update.callback_query
    user = query.from_user
    if user.id not in SUPER_USERS:
        await query.answer('Ti piacerebbe, porco', show_alert=True)
        return

    if query.data == 'csz_cancel':
        await query.answer()
        await query.edit_message_text('Operazione annullata.', parse_mode='HTML')
        return

    message, plot_path, caption, next_from_frigo = worker.closeSeason(path)
    await query.answer()
    if message is None:
        await query.edit_message_text(
            'Nel frattempo è cambiato qualcosa (stagione già chiusa?), annullo per sicurezza.',
            parse_mode='HTML'
        )
        return
    await query.edit_message_text(message, parse_mode='HTML')
    await query.message.reply_photo(plot_path, caption=caption, parse_mode='HTML')

    _pending_new_season[query.message.chat_id] = {'user_id': user.id, 'from_frigo': next_from_frigo}
    await query.message.reply_text(
        'Come chiamiamo la nuova siso?', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def new_season_name_message(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    chat_id = update.effective_chat.id
    pending = _pending_new_season.get(chat_id)
    if not pending:
        return
    user = update.message.from_user
    if user.id != pending['user_id']:
        return

    stagione = update.message.text.strip()
    if not stagione:
        return

    startdate, enddate = worker.startNewSeason(path, stagione, pending['from_frigo'])
    del _pending_new_season[chat_id]
    await update.message.reply_text(
        'Fatto, si parte con la stagione <code>{}</code> da #{}.\nDate: <code>{} – {}</code>'.format(
            html.escape(stagione), pending['from_frigo'], startdate, enddate
        ),
        parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def reopenseason_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Ti piacerebbe, porco', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    stagione, message = worker.reopenLastSeasonPreview(path)
    if stagione is None:
        await update.message.reply_text(message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove())
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Sì, riapri", callback_data="rsz_confirm:{}".format(stagione)),
        InlineKeyboardButton("❌ No, lascia stare", callback_data="rsz_cancel"),
    ]])
    await update.message.reply_text(message, parse_mode='HTML', reply_markup=keyboard)


async def reopenseason_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    query = update.callback_query
    if query.from_user.id not in SUPER_USERS:
        await query.answer('Ti piacerebbe, porco', show_alert=True)
        return
    if query.data == 'rsz_cancel':
        await query.answer()
        await query.edit_message_text('Operazione annullata.', parse_mode='HTML')
        return

    expected_season = query.data.split(':', 1)[1]
    stagione = worker.reopenLastSeason(path, expected_season)
    await query.answer()
    if stagione is None:
        await query.edit_message_text(
            'Nel frattempo è cambiato qualcosa, annullo per sicurezza.', parse_mode='HTML'
        )
        return
    await query.edit_message_text(
        'Siso <code>{}</code> riaperta. Ora puoi rilanciare /closesiso per generare il report.'.format(
            html.escape(stagione)
        ), parse_mode='HTML'
    )
    return


async def clf_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Ti piacerebbe, porco', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    progr, message = worker.lastFrigoCancellationPreview(path)
    if progr is None:
        await update.message.reply_text(message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove())
        return

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Sì, cancella", callback_data="clf_confirm:{}".format(progr)),
        InlineKeyboardButton("❌ No, lascia stare", callback_data="clf_cancel"),
    ]])
    await update.message.reply_text(message, parse_mode='HTML', reply_markup=keyboard)
    return


async def clf_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    query = update.callback_query
    user = query.from_user
    if user.id not in SUPER_USERS:
        await query.answer('Ti piacerebbe, porco', show_alert=True)
        return

    if query.data == 'clf_cancel':
        await query.answer()
        await query.edit_message_text('Operazione annullata.', parse_mode='HTML')
        return

    progr = int(query.data.split(':', 1)[1])
    message = worker.cancelLastFrigo(path, progr)
    await query.answer()
    if message is None:
        await query.edit_message_text(
            'Nel frattempo è cambiato qualcosa (nuova frigo caricata?), annullo per sicurezza.',
            parse_mode='HTML'
        )
        return
    await query.edit_message_text(message, parse_mode='HTML')
    return


async def tag_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    command = update.message.text
    user = update.message.from_user
    if user.id not in SUPER_USERS:
        await update.message.reply_text(
            'Ti piacerebbe, porco', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    message = worker.tagger(path)

    if message:
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
    return


async def cal_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    await update.message.reply_text(
        worker.calippi(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def sisos_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    await update.message.reply_text(
        worker.sisoHallOfFame(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def animale_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        animale = arguments
        message = worker.wins_animale(animale, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dammi un animale', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def sini_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        message = worker.shinyStats(arguments, path, fmt=fmt)
    else:
        message = worker.shinyWins(path, fmt=fmt)
    await update.message.reply_text(
        message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def spawn_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    parts = arguments.rsplit(maxsplit=1)
    min_games = 0
    animale = arguments
    if len(parts) == 2 and parts[1].isdigit():
        animale, min_games = parts[0], int(parts[1])
        if min_games < 1:
            await update.message.reply_text(
                'il minimo deve essere almeno 1: <code>/spawn animale [min_frigo]</code>',
                parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
            )
            return
    if not animale:
        await update.message.reply_text(
            'e dammi un animale, eventualmente seguito dal numero minimo di frigo: <code>/spawn animale [min_frigo]</code>',
            parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    message = worker.spawnRanking(animale, path, min_games, fmt=fmt)
    await update.message.reply_text(
        message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def coppia_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    player, separator, pokemon = arguments.partition(',')
    if not separator or not player.strip() or not pokemon.strip():
        await update.message.reply_text(
            'così si usa deh: <code>/coppia giocatore, pokemon</code>', parse_mode='HTML',
            reply_markup=ReplyKeyboardRemove()
        )
        return

    message = worker.coppia(player.strip(), pokemon.strip(), path, fmt=fmt)
    await update.message.reply_text(
        message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def player_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.playerCard(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def frigo_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, None)
    if arguments:
        arg = arguments
        # un numero preciso si trova sempre, il resto segue la regola del default
        fmt = fmt or ('all' if arg.isdigit() else 'champ')
        if arg.lower() == 'random':
            message = worker.frigoInfoRandom(path, fmt=fmt)
        elif arg.lower() in ('last', 'ultima'):
            message = worker.frigoInfoLast(path, fmt=fmt)
        elif arg.isdigit():
            message = worker.frigoInfo(int(arg), path, fmt=fmt)
        else:
            message = worker.frigoInfoForMon(arg, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dammi un numero', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def pokewinners_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.pokewinners(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def predilette_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.predilette(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def affettive_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.affettive(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def secchezza_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.secchezza(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def andazzo_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    args = arguments.split()
    n_weeks = None
    if args:
        arg = args[0].lower()
        if arg == 'full':
            if len(args) > 1:
                await update.message.reply_text('quante robe me stai a di\'', reply_markup=ReplyKeyboardRemove())
                return
        else:
            try:
                n_weeks = int(arg)
                if n_weeks < 1 or len(args) > 1:
                    raise ValueError
            except ValueError:
                await update.message.reply_text('o un numero o full o niente, famme capi\'', reply_markup=ReplyKeyboardRemove())
                return

    plot_path = worker.frigoFrequency(path, n_weeks=n_weeks, fmt=fmt)

    await update.message.reply_photo(
        plot_path, caption='Frigo per settimana', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def andazzino_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    args = arguments.split()
    n_days = 7
    if args:
        try:
            n_days = int(args[0])
            if not 2 < n_days <= 30 or len(args) > 1:
                raise ValueError
        except ValueError:
            await update.message.reply_text(
                'numero di giorni tra 3 e 30, senza fare il fenomeno',
                reply_markup=ReplyKeyboardRemove(),
            )
            return

    plot_path = worker.frigoDailyFrequency(path, n_days=n_days, fmt=fmt)
    await update.message.reply_photo(
        plot_path, caption=f'Frigo al giorno negli ultimi {n_days} giorni',
        parse_mode='HTML', reply_markup=ReplyKeyboardRemove(),
    )


async def ladder_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    await update.message.reply_text(
        'fottiti', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


COMMAND_SECTIONS = [
    ("📊 Classifiche", [
        ("week", "classifica settimana in corso"),
        ("global", "classifica all time"),
        ("winrate", "classifica giocatori per winrate (minimo 2% delle frigo giocate; /winrate full include gli occasionali)"),
        ("season / siso [numero|nome]", "classifica stagione in corso; con numero o nome mostra risultato e grafico di una siso"),
        ("sisos", "albo d'oro delle siso"),
        ("score", "classifica per punteggio MarvWr"),
        ("califfi", "albo d'oro califfi"),
        ("swingers", "giocatori più altalenanti di settimana in settimana (minimo 2% delle frigo giocate)"),
        ("winstreaks", "top 5 win streak di sempre, con replay"),
        ("losestreaks", "top 5 lose streak di sempre"),
    ]),
    ("🐽 Animali", [
        ("animali", "classifica animali per vittorie"),
        ("animali2", "classifica animali per winrate"),
        ("animale &lt;nome&gt;", "statistiche su un animale"),
        ("coppia &lt;giocatore&gt;,&lt;pokemon&gt;", "statistiche di un giocatore con un animale"),
        ("spawn &lt;animale&gt; [min_frigo]", "top giocatori per spawn assoluti e percentuali di un animale, filtrabili per frigo minime"),
        ("sini [giocatore]", "vittorie con Pokémon shiny; per giocatore mostra spawn, wincon e vittorie shiny"),
        ("wincons", "animali più winconati"),
        ("cessi", "animali da sverginare"),
        ("desaparecidos [giocatore]", "animali che non spawnano da più tempo; con un giocatore considera solo le sue frigo"),
        ("unicums", "classifica vittorie con animali unici"),
        ("ladrismo", "classifica unicum rubati ad altri giocatori"),
        ("ladrone &lt;nome&gt;", "lista dei giocatori derubati e dei Pokémon rubati"),
        ("ladrato &lt;nome&gt;", "unicum persi dal giocatore e chi glieli ha rubati"),
        ("unicum &lt;nome&gt;", "animali unici sverginati da un giocatore"),
        ("sverginate &lt;nome&gt;", "animali sverginati da un giocatore"),
    ]),
    ("👤 Giocatori", [
        ("player &lt;nome&gt;", "scheda giocatore"),
        ("forma [giocatore] [N]", "forma recente sulle ultime N frigo (default 20, da 10 a 50)"),
        ("predilette &lt;nome&gt;", "wincon preferite (per numero)"),
        ("affettive &lt;nome&gt;", "wincon preferite (per percentuale)"),
        ("pokewinners &lt;nome&gt;", "animali con cui un giocatore trionfa di più"),
        ("secchezza &lt;nome&gt;", "da quante frigo non vince"),
        ("svergiconverters", "classifica conversione cessi winconati"),
        ("svergitryers", "classifica tentativi su cessi spawnati"),
        ("wrapped", "Frigo Wrapped dell'anno (file html, serve la tua password)"),
        ("chinotto", "classifica «fuori dal coro» (minimo 2% delle frigo giocate)"),
    ]),
    ("🧊 Altro", [
        ("frigo &lt;numero&gt;", "dettagli di una frigo specifica"),
        ("andazzo [numero|full]", "grafico frigo giocate per settimana"),
        ("andazzino [giorni]", "frigo giocate giorno per giorno (da 3 a 30 giorni, default 7)"),
        ("calc", "link al damage calc di Showdown"),
        ("ladder", "vedi tu"),
        ("comandi", "vedi questa lista tipo?"),
    ]),
]


async def comandi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sections = []
    for title, commands in COMMAND_SECTIONS:
        lines = "\n".join(f"<code>/{cmd}</code> - {desc}" for cmd, desc in commands)
        sections.append(f"<b>{title}</b>\n{lines}")
    message = (
        "Comandi!\n\nAggiungi <code>, sv</code>, <code>, champ</code> o <code>, all</code> in fondo a un comando "
        "per scegliere l'era (es. <code>/player nome, sv</code>). Di default: champ, tranne /global (all).\n\n"
        + "\n\n".join(sections)
    )
    await update.message.reply_text(
        message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def send_link_calc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        'https://calc.pokemonshowdown.com/randoms.html?mode=randoms', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def unicum_ladder_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.LadderUnici(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def ladrismo_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.LadderLadrismo(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def ladrone_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if not arguments:
        await update.message.reply_text(
            'e dimmi chi: <code>/ladrone nome</code>',
            parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    await update.message.reply_text(
        worker.LadronePlayer(arguments, path, fmt=fmt),
        parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )


async def ladrato_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if not arguments:
        await update.message.reply_text(
            'e dimmi chi: <code>/ladrato nome</code>',
            parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    await update.message.reply_text(
        worker.LadratoPlayer(arguments, path, fmt=fmt),
        parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )


async def sverginate_player_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.SverginatiPlayer(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )


async def unicum_player_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    if arguments:
        player = arguments
        message = worker.UniciPlayer(player, path, fmt=fmt)
        await update.message.reply_text(
            message, parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return
    else:
        await update.message.reply_text(
            'e dimmi chi', parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return


async def cessi_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.ListOfCessi(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def animali2_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.WinrateAnimali(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def desaparecidos_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    player = arguments or None
    await update.message.reply_text(
        worker.desaparecidos(path, player=player, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def swingers_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.swingRanking(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def wincons_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.topWincons(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def svergiconverters_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.svergiconvertersRanking(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def svergitryers_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.svergitryersRanking(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def forma_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    window = 20
    has_window = False
    selector_parts = []
    for arg in arguments.split():
        if arg.isdigit():
            if has_window:
                await update.message.reply_text(
                    'passami un solo numero: <code>/forma [giocatore] [N]</code>',
                    parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
                )
                return
            window = int(arg)
            has_window = True
        else:
            selector_parts.append(arg)

    if window < 10 or window > 50:
        await update.message.reply_text(
            'N deve essere tra 10 e 50: <code>/forma [giocatore] [N]</code>',
            parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
        )
        return

    selector = ' '.join(selector_parts) or None
    await update.message.reply_text(
        worker.form(path, selector, window, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def chinotto_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    await update.message.reply_text(
        worker.edginessRanking(path, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


WRAPPED_PICKER_USER_ID = 27847683


async def wrapped_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    import json
    if update.effective_chat.type != ChatType.PRIVATE:
        await update.message.reply_text("E fallo in privato col bot, animale")
        return
    user = update.effective_user
    base = os.path.dirname(os.path.abspath(path))
    conn = db.openDbConn(path)
    try:
        handles = db.getTgHandles(conn)
    finally:
        conn.close()
    uname = (user.username or '').lower()
    player = next((p for p, h in handles.items() if uname and h and h.lstrip('@').lower() == uname), None)
    if player is None:
        await update.message.reply_text("Non ti riconosco, chi sei? Chiedi a un admin di registrare il tuo tag Telegram.")
        return
    try:
        with open(os.path.join(base, 'wrapped_passwords.json')) as f:
            all_passwords = json.load(f)['passwords']
            password = all_passwords[player]
    except Exception:
        await update.message.reply_text("Non ho una password per te, chiedi a un admin.")
        return
    url = os.environ.get('WRAPPED_URL')
    if url:
        from urllib.parse import quote
        frag = 'pw=' + quote(password)
        if user.id == WRAPPED_PICKER_USER_ID:  # this user can browse everyone's wrapped via a dropdown
            frag += '&all=' + quote(json.dumps(all_passwords))
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
        await update.message.reply_text(
            "Ecco il tuo wrapped, animale. Tocca il bottone.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                "🎁 Apri il Wrapped", web_app=WebAppInfo(url=url.rstrip('/') + '/?v={}#{}'.format(int(time.time()), frag)))]]))
        return
    html_path = os.path.join(base, 'wrapped.html')
    if not os.path.exists(html_path):
        await update.message.reply_text("Il wrapped non è ancora pronto.")
        return
    with open(html_path, 'rb') as f:
        await update.message.reply_document(f, filename='frigo_wrapped.html')
    await update.message.reply_text(
        "Questa è la tua password: <code>{}</code> (cliccaci sopra per copiarla). Apri il file e inseriscila per sbloccare il tuo wrapped.".format(password),
        parse_mode='HTML')


async def winstreaks_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    cmds = arguments.split()
    limit = 5
    if cmds and cmds[0].isdigit():
        limit = int(cmds[0])
    await update.message.reply_text(
        worker.winStreaks(path, limit, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


async def losestreaks_command(update: Update, context: ContextTypes.DEFAULT_TYPE, path):
    arguments, fmt = split_format(update.message.text, 'champ')
    cmds = arguments.split()
    limit = 5
    if cmds and cmds[0].isdigit():
        limit = int(cmds[0])
    await update.message.reply_text(
        worker.loseStreaks(path, limit, fmt=fmt), parse_mode='HTML', reply_markup=ReplyKeyboardRemove()
    )
    return


<<<<<<< Updated upstream
def start_bot(token, db_path):
    application = Application.builder().token(token).build()

    m = MessageHandler(filters.Regex("(?=.*replay)(?=.*pokemonshowdown)(?=.*freeforallrandombattle)")
                       | filters.Regex(r"replays/gen9championsfreeforallrandombattle-\d"),
=======
def register_handlers(application, db_path):
    """Attach command/message handlers to an existing Telegram application."""
    m = MessageHandler(filters.Regex("(?=.*replay)(?=.*pokemonshowdown)(?=.*freeforallrandombattle)"),
>>>>>>> Stashed changes
                       partial(handle_message, path=db_path))
    m_replay_html = MessageHandler(
        filters.Document.MimeType("text/html") | filters.Document.FileExtension("html"),
        partial(handle_replay_html, path=db_path))
    m_new_season = MessageHandler(filters.TEXT & ~filters.COMMAND,
                                   partial(new_season_name_message, path=db_path))
    m_f = MessageHandler(
        filters.Regex(r'(?i)(?<!\w)f\+?(?!\w)|\bci\s+sono\b|\bultima\b')
        & filters.ChatType.GROUPS,
        f_message,
    )

    c_week = CommandHandler("week", partial(week_command, path=db_path))
    c_animali = CommandHandler("animali", partial(animali_command, path=db_path))
    c_season = CommandHandler("season", partial(season_command, path=db_path))
    c_season2 = CommandHandler("siso", partial(season_command, path=db_path))
    c_sisograph = CommandHandler("sisograph", partial(sisograph_command, path=db_path))
    c_califfi = CommandHandler("califfi", partial(cal_command, path=db_path))
    c_sisos = CommandHandler("sisos", partial(sisos_command, path=db_path))
    c_score = CommandHandler("score", partial(score_command, path=db_path))
    c_animale = CommandHandler("animale", partial(animale_command, path=db_path))
    c_coppia = CommandHandler("coppia", partial(coppia_command, path=db_path))
    c_spawn = CommandHandler("spawn", partial(spawn_command, path=db_path))
    c_sini = CommandHandler("sini", partial(sini_command, path=db_path))
    c_winrate = CommandHandler("winrate", partial(winrate_command, path=db_path))
    c_global = CommandHandler("global", partial(global_rank_command, path=db_path))

    c_query = CommandHandler("query", partial(query_command, path=db_path))
    c_tag = CommandHandler("tag", partial(tag_command, path=db_path))

    c_frigo = CommandHandler("frigo", partial(frigo_command, path=db_path))

    c_pl = CommandHandler("player", partial(player_command, path=db_path))
    c_pokewinners = CommandHandler("pokewinners", partial(pokewinners_command, path=db_path))
    c_predilette = CommandHandler("predilette", partial(predilette_command, path=db_path))
    c_affettive = CommandHandler("affettive", partial(affettive_command, path=db_path))
    c_sec = CommandHandler("secchezza", partial(secchezza_command, path=db_path))

    c_and = CommandHandler("andazzo", partial(andazzo_command, path=db_path))
    c_andazzino = CommandHandler("andazzino", partial(andazzino_command, path=db_path))

    c_lad = CommandHandler("ladder", partial(ladder_command, path=db_path))

    c_cw = CommandHandler("closeweek", partial(closeweek_command, path=db_path))
    c_cs = CommandHandler("closesiso", partial(closeseason_command, path=db_path))
    cb_cs = CallbackQueryHandler(partial(closeseason_callback, path=db_path), pattern="^csz_")
    c_rs = CommandHandler("reopensiso", partial(reopenseason_command, path=db_path))
    cb_rs = CallbackQueryHandler(partial(reopenseason_callback, path=db_path), pattern="^rsz_")

    c_clf = CommandHandler("clf", partial(clf_command, path=db_path))
    cb_clf = CallbackQueryHandler(partial(clf_callback, path=db_path), pattern="^clf_")

    c_calc = CommandHandler("calc", send_link_calc)

    c_comandi = CommandHandler("comandi", comandi_command)

    c_uni_lad = CommandHandler("unicums", partial(unicum_ladder_command, path=db_path))
    c_ladrismo = CommandHandler("ladrismo", partial(ladrismo_command, path=db_path))
    c_ladrone = CommandHandler("ladrone", partial(ladrone_command, path=db_path))
    c_ladrato = CommandHandler("ladrato", partial(ladrato_command, path=db_path))
    c_uni_pl = CommandHandler("unicum", partial(unicum_player_command, path=db_path))
    c_sverginate = CommandHandler("sverginate", partial(sverginate_player_command, path=db_path))

    c_cessi = CommandHandler("cessi", partial(cessi_list_command, path=db_path))

    c_animali2 = CommandHandler("animali2", partial(animali2_command, path=db_path))

    c_desaparecidos = CommandHandler("desaparecidos", partial(desaparecidos_command, path=db_path))

    c_swingers = CommandHandler("swingers", partial(swingers_command, path=db_path))

    c_wincons = CommandHandler("wincons", partial(wincons_command, path=db_path))

    c_svergiconverters = CommandHandler("svergiconverters", partial(svergiconverters_command, path=db_path))
    c_svergitryers = CommandHandler("svergitryers", partial(svergitryers_command, path=db_path))
    c_chinotto = CommandHandler("chinotto", partial(chinotto_command, path=db_path))
    c_wrapped = CommandHandler("wrapped", partial(wrapped_command, path=db_path))
    c_forma = CommandHandler("forma", partial(forma_command, path=db_path))
    c_winstreaks = CommandHandler("winstreaks", partial(winstreaks_command, path=db_path))
    c_losestreaks = CommandHandler("losestreaks", partial(losestreaks_command, path=db_path))

    application.add_handler(MessageHandler(filters.COMMAND, partial(log_command, path=db_path)), group=-2)
    application.add_handler(MessageHandler(filters.COMMAND, troll_guard), group=-1)

    application.add_handler(m)
    application.add_handler(m_replay_html)
    application.add_handler(m_f)
    application.add_handler(m_new_season)
    application.add_handler(c_week)
    application.add_handler(c_animali)
    application.add_handler(c_season)
    application.add_handler(c_season2)
    application.add_handler(c_sisograph)
    application.add_handler(c_califfi)
    application.add_handler(c_sisos)
    application.add_handler(c_score)
    application.add_handler(c_query)
    application.add_handler(c_tag)
    application.add_handler(c_animale)
    application.add_handler(c_coppia)
    application.add_handler(c_spawn)
    application.add_handler(c_sini)
    application.add_handler(c_winrate)
    application.add_handler(c_global)
    application.add_handler(c_frigo)
    application.add_handler(c_pl)
    application.add_handler(c_pokewinners)
    application.add_handler(c_predilette)
    application.add_handler(c_affettive)
    application.add_handler(c_sec)
    application.add_handler(c_and)
    application.add_handler(c_andazzino)
    application.add_handler(c_lad)
    application.add_handler(c_cw)
    application.add_handler(c_cs)
    application.add_handler(cb_cs)
    application.add_handler(c_rs)
    application.add_handler(cb_rs)
    application.add_handler(c_clf)
    application.add_handler(cb_clf)
    application.add_handler(c_calc)
    application.add_handler(c_comandi)
    application.add_handler(c_uni_lad)
    application.add_handler(c_ladrismo)
    application.add_handler(c_ladrone)
    application.add_handler(c_ladrato)
    application.add_handler(c_uni_pl)
    application.add_handler(c_sverginate)
    application.add_handler(c_cessi)
    application.add_handler(c_animali2)
    application.add_handler(c_desaparecidos)
    application.add_handler(c_swingers)
    application.add_handler(c_wincons)
    application.add_handler(c_svergiconverters)
    application.add_handler(c_svergitryers)
    application.add_handler(c_chinotto)
    application.add_handler(c_wrapped)
    application.add_handler(c_forma)
    application.add_handler(c_winstreaks)
    application.add_handler(c_losestreaks)


def start_bot(token, db_path):
    application = Application.builder().token(token).build()
    register_handlers(application, db_path)
    # Run the bot until the user presses Ctrl-C
    application.run_polling(allowed_updates=Update.ALL_TYPES)


def testLadder(db_path):
    worker.Ladder(db_path)
