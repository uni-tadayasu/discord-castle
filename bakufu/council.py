"""幕府評定の議案、投票、裁可。時刻は UTC の Unix 秒で保存する。"""

import time

from .db import GameError

VOTING_SECONDS = 48 * 60 * 60
PAGE_SIZE = 5

STATUS_LABEL = {
    "voting": "投票受付中",
    "awaiting": "将軍の裁可待ち",
    "adopted": "採択",
    "rejected": "却下",
    "withdrawn": "取下げ",
}


def install(db):
    with db.transaction() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS council_petitions (
                id INTEGER PRIMARY KEY,
                author_id INTEGER NOT NULL,
                han TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                closes_at INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'open'
                    CHECK(state IN ('open','adopted','rejected','withdrawn')),
                resolved_by INTEGER,
                resolved_at INTEGER,
                reason TEXT
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS council_by_author
            ON council_petitions(author_id, state, closes_at)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS council_by_state
            ON council_petitions(state, closes_at)
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS council_votes (
                petition_id INTEGER NOT NULL REFERENCES council_petitions(id),
                voter_id INTEGER NOT NULL,
                support INTEGER NOT NULL CHECK (support IN (0,1)),
                PRIMARY KEY (petition_id, voter_id)
            )
        """)


def _text(value, limit, label):
    value = " ".join(value.split())
    if not 1 <= len(value) <= limit:
        raise GameError(f"{label}は1〜{limit}文字で入力してください。")
    return value


def _player(conn, user_id):
    player = conn.execute("SELECT han FROM players WHERE user_id = ?", (user_id,)).fetchone()
    if player is None:
        raise GameError("先に「藩」→「所属」で藩に参加してください。")
    return player


def _petition(conn, petition_id):
    petition = conn.execute("SELECT * FROM council_petitions WHERE id = ?", (petition_id,)).fetchone()
    if petition is None:
        raise GameError("その番号の議案がありません。「評定」→「一覧」で番号を確認してください。")
    return petition


def status(petition, now):
    if petition["state"] != "open":
        return petition["state"]
    return "voting" if now < petition["closes_at"] else "awaiting"


def submit(db, author_id, title, body):
    title = _text(title, 60, "件名")
    body = _text(body, 400, "本文")
    with db.transaction() as conn:
        now = int(time.time())
        player = _player(conn, author_id)
        active = conn.execute("""
            SELECT id FROM council_petitions
            WHERE author_id = ? AND state = 'open' AND closes_at > ?
        """, (author_id, now)).fetchone()
        if active:
            raise GameError(f"すでに第{active['id']}号を提出しています。投票受付中の提出は一人一件です。")
        result = conn.execute("""
            INSERT INTO council_petitions (author_id, han, title, body, created_at, closes_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (author_id, player["han"], title, body, now, now + VOTING_SECONDS))
        return result.lastrowid


def vote(db, voter_id, petition_id, choice):
    if choice not in ("for", "against"):
        raise GameError("賛成または反対を選択してください。")
    with db.transaction() as conn:
        _player(conn, voter_id)
        petition = _petition(conn, petition_id)
        if status(petition, int(time.time())) != "voting":
            raise GameError("この議案の投票受付は終了しています。")
        conn.execute("""
            INSERT INTO council_votes (petition_id, voter_id, support) VALUES (?, ?, ?)
            ON CONFLICT(petition_id, voter_id) DO UPDATE SET support = excluded.support
        """, (petition_id, voter_id, int(choice == "for")))


def withdraw(db, actor_id, petition_id):
    with db.transaction() as conn:
        now = int(time.time())
        petition = _petition(conn, petition_id)
        if petition["author_id"] != actor_id:
            raise GameError("議案を取り下げられるのは提出者本人です。")
        if status(petition, now) != "voting":
            raise GameError("議案を取り下げられる期間は投票の締切までです。")
        conn.execute("""
            UPDATE council_petitions SET state = 'withdrawn', resolved_by = ?, resolved_at = ?
            WHERE id = ?
        """, (actor_id, now, petition_id))


def decide(db, actor_id, owner_id, petition_id, result, reason):
    if actor_id != owner_id:
        raise GameError("議案の裁可は将軍（サーバー所有者）専用です。")
    if result not in ("adopted", "rejected"):
        raise GameError("採択または却下を選択してください。")
    reason = _text(reason, 200, "裁可理由")
    with db.transaction() as conn:
        now = int(time.time())
        petition = _petition(conn, petition_id)
        if status(petition, now) != "awaiting":
            raise GameError("投票が締め切られ、裁可を待っている議案を選んでください。")
        conn.execute("""
            UPDATE council_petitions
            SET state = ?, reason = ?, resolved_by = ?, resolved_at = ?
            WHERE id = ?
        """, (result, reason, actor_id, now, petition_id))


def detail(db, petition_id):
    with db.read() as conn:
        # One statement keeps both the petition state and the tally in the same snapshot.
        petition = conn.execute("""
            SELECT p.*, COALESCE(SUM(v.support), 0) AS votes_for,
                COUNT(v.voter_id) - COALESCE(SUM(v.support), 0) AS votes_against
            FROM council_petitions AS p
            LEFT JOIN council_votes AS v ON v.petition_id = p.id
            WHERE p.id = ? GROUP BY p.id
        """, (petition_id,)).fetchone()
        if petition is None:
            raise GameError("その番号の議案がありません。「評定」→「一覧」で番号を確認してください。")
        return petition


def list_petitions(db, stage, page):
    now = int(time.time())
    filters = {
        "all": ("1", ()),
        "voting": ("state = 'open' AND closes_at > ?", (now,)),
        "awaiting": ("state = 'open' AND closes_at <= ?", (now,)),
        "closed": ("state != 'open'", ()),
    }
    if stage not in filters or not 1 <= page <= 100_000:
        raise GameError("有効な区分と頁を指定してください。")
    condition, args = filters[stage]
    with db.read() as conn:
        rows = conn.execute(f"""
            SELECT id, title, han, closes_at, state FROM council_petitions
            WHERE {condition} ORDER BY id DESC LIMIT ? OFFSET ?
        """, (*args, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)).fetchall()
        return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE, now
