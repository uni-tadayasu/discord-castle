"""Stream a consistent bakufu snapshot to stdout, or restore one from stdin."""

import argparse
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def open_readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def validate(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite の整合性チェックに失敗しました。")
    try:
        guild = connection.execute(
            "SELECT value FROM metadata WHERE key = 'guild_id'"
        ).fetchone()
    except sqlite3.OperationalError as error:
        raise ValueError("サーバーIDを確認できないデータベースです。") from error
    if guild is None or guild[0] != os.environ.get("DISCORD_GUILD_ID"):
        raise ValueError("保存先の Discord サーバーIDと一致しません。")
    fields = {row[1] for row in connection.execute("PRAGMA table_info(players)")}
    if not {"user_id", "han", "joined_at"} <= fields:
        raise ValueError("bakufu bot のデータベースを指定してください。")


def export(database: Path, snapshot: Path) -> None:
    if sys.stdout.isatty():
        raise ValueError("出力先のファイルを指定してください。")
    with closing(open_readonly(database)) as source:
        with closing(sqlite3.connect(snapshot)) as destination:
            source.backup(destination, pages=256)
            validate(destination)
    with snapshot.open("rb") as stream:
        shutil.copyfileobj(stream, sys.stdout.buffer)


def restore(database: Path, snapshot: Path) -> None:
    if sys.stdin.isatty():
        raise ValueError("復元するバックアップファイルを標準入力に渡してください。")
    with snapshot.open("wb") as stream:
        shutil.copyfileobj(sys.stdin.buffer, stream)
    with closing(open_readonly(snapshot)) as source:
        validate(source)
        with closing(sqlite3.connect(database)) as destination:
            source.backup(destination)
    print("バックアップを復元しました。", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["export", "restore"])
    args = parser.parse_args()
    database = Path(os.environ.get("BAKUFU_DB", "/data/bakufu.sqlite3"))
    try:
        with TemporaryDirectory(prefix=".bakufu-backup-", dir=database.parent) as directory:
            snapshot = Path(directory) / "snapshot.sqlite3"
            if args.action == "export":
                export(database, snapshot)
            else:
                restore(database, snapshot)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"バックアップ処理を中止しました。{error}\n")


if __name__ == "__main__":
    main()
