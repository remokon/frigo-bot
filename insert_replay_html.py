"""Inserisce una frigo partendo da un replay salvato come .html invece che dal link.

Il file .html di un replay Showdown (pagina "Save replay") contiene già il log
di battaglia e l'id del replay, quindi non serve scaricare nulla: il log viene
letto dal file e passato a worker.insertResult, che fa le stesse validazioni e
le stesse scritture del bot (duplicati, nick registrati, spawns, stats cache...).

Uso:
    uv run python insert_replay_html.py FILE.html [--db PATH] [--link URL] [--dry-run]

    --db PATH     path al file frigo.db (default: env DB_PATH)
    --link URL    link del replay da salvare in frigos.replay_link; default: quello
                  ricavato dall'id dentro l'HTML (https://replay.pokemonshowdown.com/<id>)
    --dry-run     non scrive sul db: stampa solo il parsing (partecipanti, vincitore, wincon)
"""
import argparse
import os
import re
import sys

from dotenv import load_dotenv

import replay_reader
import worker


def _strip_tags(text):
    return re.sub(r'<[^>]+>', '', text or '').strip()


def _print_parsed(link, parsed):
    players, winner, pokewinner, num_turns, start_time, end_time = parsed
    print('Link:       {}'.format(link))
    print('Vincitore:  {}'.format(winner))
    print('Pokewinner: {}'.format(pokewinner))
    print('Turni:      {}'.format(num_turns))
    print('Partecipanti:')
    for pid, data in players.items():
        print('  {} {} -> {}'.format(pid, data['collo'], ', '.join(data['animali']) or '-'))


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', help='path al replay .html')
    parser.add_argument('--db', default=os.environ.get('DB_PATH'), help='path al file frigo.db')
    parser.add_argument('--link', default=None, help='link del replay da salvare (default: ricavato dall\'HTML)')
    parser.add_argument('--dry-run', action='store_true', help='non scrive sul db')
    args = parser.parse_args()

    with open(args.file, encoding='utf-8') as f:
        html_text = f.read()

    link_from_html, log_text = replay_reader.read_replay_html(html_text)
    link = args.link or link_from_html
    if not link:
        sys.exit('Id del replay non trovato nell\'HTML: passa il link con --link')

    parsed = replay_reader.parse_replay_log(log_text)

    if args.dry_run:
        _print_parsed(link, parsed)
        print('\n(dry-run: nessuna scrittura sul db)')
        return

    if not args.db:
        sys.exit('Manca il db: passa --db oppure imposta DB_PATH')

    result = worker.insertResult(args.db, link, parsed=parsed)
    if result[0] is None:
        sys.exit('Replay non valido: il link deve contenere "replay" e "freeforallrandombattle"')
    if result[1:] == (None, None, None) and not result[0].startswith('Inserita'):  # early return: duplicato o nick non registrato
        sys.exit(_strip_tags(result[0]))
    for part in result:
        if part:
            print(_strip_tags(part))
            print()


if __name__ == '__main__':
    main()
