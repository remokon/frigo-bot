import json
import os

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application

import bot


load_dotenv()


def create_application() -> Application:
    """Build the Telegram application for webhook-based hosting (e.g. Vercel)."""
    token = os.environ['TELEGRAM_BOT_TOKEN']
    db_path = os.environ['DB_PATH']

    application = Application.builder().token(token).build()
    bot.register_handlers(application, db_path)
    return application


# Vercel's Python runtime uses this ASGI callable to receive Telegram webhook
# POSTs. Configure Telegram's webhook URL as https://<deployment>/api.
async def handler(scope, receive, send):
    if scope['type'] != 'http':
        return

    body = bytearray()
    while True:
        event = await receive()
        if event['type'] == 'http.disconnect':
            return
        body.extend(event.get('body', b''))
        if not event.get('more_body', False):
            break

    headers = {key.lower(): value for key, value in scope.get('headers', [])}
    if scope['method'] != 'POST':
        status, response_body = 405, b'Method Not Allowed'
        response_headers = [(b'allow', b'POST')]
    else:
        try:
            payload = json.loads(body)
            update = Update.de_json(payload, application.bot)
            # no-op after the first call; required before process_update
            await application.initialize()
            await application.process_update(update)
            status, response_body = 200, b'OK'
            response_headers = []
        except Exception as exc:
            print('Failed to process Telegram update: {}'.format(exc))
            status, response_body = 500, b'Failed to process update'
            response_headers = []

    response_headers.extend([
        (b'content-type', b'text/plain; charset=utf-8'),
        (b'content-length', str(len(response_body)).encode('ascii')),
    ])
    await send({
        'type': 'http.response.start',
        'status': status,
        'headers': response_headers,
    })
    await send({
        'type': 'http.response.body',
        'body': response_body,
    })


application = create_application()


if __name__ == '__main__':
    application.run_polling(allowed_updates=Update.ALL_TYPES)















