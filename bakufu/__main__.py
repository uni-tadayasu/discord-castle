"""Launch the private bot from a worker with persistent storage."""
import logging
import os

from .client import BakufuClient, open_castle
from .db import GameError


def load_settings(environ):
    token = environ.get("DISCORD_TOKEN", "").strip()
    raw_id = environ.get("DISCORD_GUILD_ID", "").strip()
    if not token:
        raise GameError("稼働先に DISCORD_TOKEN を設定してください。")
    if not raw_id.isascii() or not raw_id.isdigit() or not 0 < int(raw_id) < 2**63:
        raise GameError("DISCORD_GUILD_ID にDiscord幕府のサーバーID（数字）を設定してください。")
    return token, int(raw_id), environ.get("BAKUFU_DB") or "data/bakufu.sqlite3"


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        token, guild_id, path = load_settings(os.environ)
        db = open_castle(path, guild_id)
    except GameError as error:
        raise SystemExit(str(error)) from None
    BakufuClient(db, guild_id).run(token, log_handler=None)


if __name__ == "__main__":
    main()
