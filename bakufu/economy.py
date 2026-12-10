"""One castle treasury, independent domain accounts and personal purses."""
from __future__ import annotations

import time
from dataclasses import dataclass

from .db import Database, GameError


@dataclass(frozen=True)
class Duty:
    facility: str
    pay: int
    rice: int


DUTIES = {
    "新田開発": Duty("用水奉行所", 100, 40),
    "街道整備": Duty("宿場町", 115, 24),
    "蔵米検分": Duty("御米蔵", 105, 32),
    "商いの取締り": Duty("勘定所", 125, 16),
}
CASTLE_FACILITIES = tuple(duty.facility for duty in DUTIES.values())
HAN_FACILITY = "藩の用水路"
MAX_LEVEL = 12
COOLDOWN = 20 * 60
MAX_DONATION = 1_000_000
MAX_CASTLE_TAX = 30
MAX_EDICT_REASON = 140
DAY = 86400


def install(db: Database) -> None:
    statements = (
        """CREATE TABLE IF NOT EXISTS economy_purses (
            user_id INTEGER PRIMARY KEY REFERENCES players(user_id) ON DELETE CASCADE,
            coins INTEGER NOT NULL DEFAULT 0 CHECK (coins >= 0),
            merit INTEGER NOT NULL DEFAULT 0, contributions INTEGER NOT NULL DEFAULT 0,
            stipend_day INTEGER, last_duty INTEGER)""",
        """CREATE TABLE IF NOT EXISTS economy_domains (
            han TEXT PRIMARY KEY, treasury INTEGER NOT NULL DEFAULT 0 CHECK (treasury >= 0),
            rice INTEGER NOT NULL DEFAULT 0, waterways INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS economy_treasury (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            coins INTEGER NOT NULL CHECK (coins >= 0))""",
        "INSERT OR IGNORE INTO economy_treasury VALUES (1, 0)",
        """CREATE TABLE IF NOT EXISTS economy_edict (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            tax_rate INTEGER NOT NULL CHECK (tax_rate BETWEEN 0 AND 30),
            reason TEXT NOT NULL, issuer INTEGER, issued_at INTEGER)""",
        "INSERT OR IGNORE INTO economy_edict VALUES (1, 10, '開府時の定め', NULL, NULL)",
        """CREATE TABLE IF NOT EXISTS economy_facilities (
            facility TEXT PRIMARY KEY, level INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS economy_receipts (
            interaction_id INTEGER PRIMARY KEY, created_at INTEGER NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS economy_receipt_date ON economy_receipts(created_at)",
    )
    with db.transaction() as conn:
        for statement in statements:
            conn.execute(statement)
        conn.executemany(
            "INSERT OR IGNORE INTO economy_facilities(facility) VALUES (?)",
            [(facility,) for facility in CASTLE_FACILITIES],
        )


def _now(at: int | None) -> int:
    return int(time.time()) if at is None else at


def _day_jst(at: int) -> int:
    return (at + 9 * 3600) // DAY


def _membership(conn, user_id: int) -> str:
    row = conn.execute("SELECT han FROM players WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        raise GameError("内政に参加するには、先に「藩」→「所属」で仕官する藩を選んでください。")
    return row["han"]


def _accounts(conn, user_id: int) -> str:
    han = _membership(conn, user_id)
    conn.execute("INSERT OR IGNORE INTO economy_purses(user_id) VALUES (?)", (user_id,))
    conn.execute("INSERT OR IGNORE INTO economy_domains(han) VALUES (?)", (han,))
    return han


def _receipt(conn, interaction_id: int, at: int) -> None:
    # Acknowledge each Discord interaction once even if two workers receive it.
    added = conn.execute(
        "INSERT OR IGNORE INTO economy_receipts VALUES (?, ?)", (interaction_id, at)
    ).rowcount
    if not added:
        raise GameError("この操作はすでに帳簿に記録されています。")
    conn.execute("DELETE FROM economy_receipts WHERE created_at < ?", (at - 7 * DAY,))


@dataclass(frozen=True)
class Edict:
    tax_rate: int
    reason: str
    issuer: int | None
    issued_at: int | None


def current_edict(db: Database) -> Edict:
    with db.read() as conn:
        row = conn.execute(
            "SELECT tax_rate, reason, issuer, issued_at FROM economy_edict WHERE singleton = 1"
        ).fetchone()
        return Edict(*row)


def issue_edict(db: Database, user_id: int, owner_id: int, tax_rate: int, reason: str,
                interaction_id: int, *, at=None) -> Edict:
    if user_id != owner_id:
        raise GameError("御触書を発布できるのは将軍（サーバー所有者）のみです。")
    if type(tax_rate) is not int or not 0 <= tax_rate <= MAX_CASTLE_TAX:
        raise GameError(f"幕府の取り分は 0〜{MAX_CASTLE_TAX}% の整数で指定してください。")
    reason = " ".join(reason.split())
    if not 1 <= len(reason) <= MAX_EDICT_REASON:
        raise GameError(f"発布理由を1〜{MAX_EDICT_REASON}文字で記してください。")
    now = _now(at)
    with db.transaction() as conn:
        _receipt(conn, interaction_id, now)
        conn.execute(
            "UPDATE economy_edict SET tax_rate = ?, reason = ?, issuer = ?, issued_at = ? WHERE singleton = 1",
            (tax_rate, reason, user_id, now),
        )
    return Edict(tax_rate, reason, user_id, now)


def collect_stipend(db: Database, user_id: int, interaction_id: int, *, at=None) -> int:
    now = _now(at)
    day = _day_jst(now)
    with db.transaction() as conn:
        _accounts(conn, user_id)
        _receipt(conn, interaction_id, now)
        purse = conn.execute(
            "SELECT stipend_day FROM economy_purses WHERE user_id = ?", (user_id,)
        ).fetchone()
        if purse["stipend_day"] is not None and purse["stipend_day"] >= day:
            tomorrow = (day + 1) * DAY - 9 * 3600
            raise GameError(f"本日の俸禄は受取済みです。次回は <t:{tomorrow}:R> です。")
        level = conn.execute(
            "SELECT level FROM economy_facilities WHERE facility = '勘定所'"
        ).fetchone()["level"]
        amount = 120 + 10 * level
        conn.execute(
            "UPDATE economy_purses SET stipend_day = ?, coins = coins + ? WHERE user_id = ?",
            (day, amount, user_id),
        )
    return amount


@dataclass(frozen=True)
class DutyResult:
    han: str
    pay: int
    han_tax: int
    castle_tax: int
    rice: int
    merit: int
    next_duty: int


def serve(db: Database, user_id: int, duty_name: str, interaction_id: int, *, at=None) -> DutyResult:
    duty = DUTIES.get(duty_name)
    if duty is None:
        raise GameError("一覧から務めを選んでください。")
    now = _now(at)
    with db.transaction() as conn:
        han = _accounts(conn, user_id)
        _receipt(conn, interaction_id, now)
        last_duty = conn.execute(
            "SELECT last_duty FROM economy_purses WHERE user_id = ?", (user_id,)
        ).fetchone()["last_duty"]
        if last_duty is not None and last_duty + COOLDOWN > now:
            raise GameError(f"次の出仕は <t:{last_duty + COOLDOWN}:R> です。")
        central = conn.execute(
            "SELECT level FROM economy_facilities WHERE facility = ?", (duty.facility,)
        ).fetchone()["level"]
        local = conn.execute(
            "SELECT waterways FROM economy_domains WHERE han = ?", (han,)
        ).fetchone()["waterways"]
        gross = duty.pay + 10 * central
        rate = conn.execute("SELECT tax_rate FROM economy_edict WHERE singleton = 1").fetchone()[0]
        han_tax = gross // 10
        castle_tax = gross * rate // 100
        pay = gross - han_tax - castle_tax
        rice = duty.rice + 5 * local
        merit = (gross + rice) // 10
        conn.execute(
            "UPDATE economy_purses SET coins = coins + ?, merit = merit + ?, last_duty = ? "
            "WHERE user_id = ?", (pay, merit, now, user_id),
        )
        conn.execute(
            "UPDATE economy_domains SET treasury = treasury + ?, rice = rice + ? WHERE han = ?",
            (han_tax, rice, han),
        )
        conn.execute("UPDATE economy_treasury SET coins = coins + ? WHERE singleton = 1", (castle_tax,))
    return DutyResult(han, pay, han_tax, castle_tax, rice, merit, now + COOLDOWN)


def donate(db: Database, user_id: int, target: str, amount: int, interaction_id: int, *, at=None) -> str:
    if type(amount) is not int or not 1 <= amount <= MAX_DONATION:
        raise GameError(f"寄進額は 1〜{MAX_DONATION:,} 両の整数で指定してください。")
    if target not in ("所属藩", "ディスコード城"):
        raise GameError("寄進先を選んでください。")
    with db.transaction() as conn:
        han = _accounts(conn, user_id)
        _receipt(conn, interaction_id, _now(at))
        moved = conn.execute(
            "UPDATE economy_purses SET coins = coins - ?, contributions = contributions + ? "
            "WHERE user_id = ? AND coins >= ?", (amount, amount, user_id, amount),
        ).rowcount
        if not moved:
            raise GameError("手持ちの両が足りません。")
        if target == "所属藩":
            conn.execute("UPDATE economy_domains SET treasury = treasury + ? WHERE han = ?", (amount, han))
            return han
        conn.execute("UPDATE economy_treasury SET coins = coins + ? WHERE singleton = 1", (amount,))
        return target


def upgrade_cost(facility: str, level: int) -> int:
    return (150 if facility == HAN_FACILITY else 350) * (level + 1)


def upgrade(db: Database, user_id: int, owner_id: int, facility: str, interaction_id: int, *, at=None):
    is_local = facility == HAN_FACILITY
    if not is_local and facility not in CASTLE_FACILITIES:
        raise GameError("施設一覧から選んでください。")
    if not is_local and user_id != owner_id:
        raise GameError("ディスコード城の公金で普請を命じられるのは将軍（サーバー所有者）のみです。")
    with db.transaction() as conn:
        _receipt(conn, interaction_id, _now(at))
        if is_local:
            han = _accounts(conn, user_id)
            row = conn.execute(
                "SELECT treasury AS funds, waterways AS level FROM economy_domains WHERE han = ?", (han,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT coins AS funds, level FROM economy_treasury JOIN economy_facilities "
                "ON singleton = 1 WHERE facility = ?", (facility,)
            ).fetchone()
        level = row["level"]
        if level >= MAX_LEVEL:
            raise GameError(f"この施設は上限の Lv.{MAX_LEVEL} に達しています。")
        cost = upgrade_cost(facility, level)
        if row["funds"] < cost:
            raise GameError(f"普請には {cost:,} 両が必要です。現在の公金は {row['funds']:,} 両です。")
        if is_local:
            conn.execute(
                "UPDATE economy_domains SET treasury = treasury - ?, waterways = waterways + 1 "
                "WHERE han = ?", (cost, han),
            )
        else:
            conn.execute("UPDATE economy_treasury SET coins = coins - ? WHERE singleton = 1", (cost,))
            conn.execute("UPDATE economy_facilities SET level = level + 1 WHERE facility = ?", (facility,))
    return level + 1, cost


def wallet(db: Database, user_id: int, *, at=None):
    with db.read() as conn:
        han = _membership(conn, user_id)
        row = conn.execute(
            "SELECT coins, merit, contributions, last_duty, stipend_day "
            "FROM economy_purses WHERE user_id = ?", (user_id,)
        ).fetchone()
    return {
        "han": han, "coins": row["coins"] if row else 0, "merit": row["merit"] if row else 0,
        "contributions": row["contributions"] if row else 0,
        "next_duty": row["last_duty"] + COOLDOWN if row and row["last_duty"] is not None else 0,
        "stipend_ready": not row or row["stipend_day"] is None or row["stipend_day"] < _day_jst(_now(at)),
    }


def domain_book(db: Database, user_id: int):
    with db.read() as conn:
        han = _membership(conn, user_id)
        members = conn.execute("SELECT COUNT(*) FROM players WHERE han = ?", (han,)).fetchone()[0]
        row = conn.execute(
            "SELECT treasury, rice, waterways FROM economy_domains WHERE han = ?", (han,)
        ).fetchone()
    return han, members, (row["treasury"], row["rice"], row["waterways"]) if row else (0, 0, 0)


def castle_book(db: Database):
    with db.read() as conn:
        funds = conn.execute("SELECT coins FROM economy_treasury WHERE singleton = 1").fetchone()[0]
        levels = dict(conn.execute("SELECT facility, level FROM economy_facilities"))
    return funds, levels


def leaderboard(db: Database, category: str):
    queries = {
        "藩の石高": "SELECT han, rice FROM economy_domains WHERE rice > 0 ORDER BY rice DESC, han",
        "個人の功績": "SELECT user_id, merit FROM economy_purses WHERE merit > 0 ORDER BY merit DESC, user_id",
        "個人の寄進": "SELECT user_id, contributions FROM economy_purses WHERE contributions > 0 "
                    "ORDER BY contributions DESC, user_id",
    }
    if category not in queries:
        raise GameError("番付の種別を選んでください。")
    with db.read() as conn:
        return [tuple(row) for row in conn.execute(queries[category] + " LIMIT 10")]
