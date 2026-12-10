"""Official appointments and ID-bound Discord roles for one shogunate."""
import asyncio
import logging
import time

import discord

from bakufu.db import GameError

log = logging.getLogger(__name__)
SHOGUN = "征夷大将軍"
HOUSES = ("御三家・尾張徳川家", "御三家・紀伊徳川家", "御三家・水戸徳川家")
CATEGORIES = {
    "家格": (*HOUSES, "親藩", "譜代大名", "外様大名"),
    "幕府": ("大老", "老中首座", "老中", "若年寄", "大目付", "目付", "寺社奉行",
           "勘定奉行", "町奉行", "作事奉行", "京都所司代", "大坂城代", "奏者番", "書院番頭"),
    "太政官": ("太政大臣", "左大臣", "右大臣", "内大臣", "大納言", "中納言", "参議"),
    "位階": tuple(prefix + numeral + "位"
                for numeral in "一二三四五六七八" for prefix in ("正", "従")),
}
CATEGORY_OF = {title: group for group, titles in CATEGORIES.items() for title in titles}
SINGLE_SEATS = frozenset((*HOUSES, "大老", "老中首座", "京都所司代", "大坂城代",
                          "太政大臣", "左大臣", "右大臣", "内大臣"))


def install(db):
    tables = (
        """CREATE TABLE IF NOT EXISTS offices (
           user_id INTEGER NOT NULL, category TEXT NOT NULL, title TEXT NOT NULL,
           PRIMARY KEY(user_id, category))""",
        """CREATE INDEX IF NOT EXISTS offices_title ON offices(title)""",
        """CREATE TABLE IF NOT EXISTS official_roles (
           role_key TEXT PRIMARY KEY, role_id INTEGER UNIQUE NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS official_role_queue (
           user_id INTEGER PRIMARY KEY, attempted_at INTEGER NOT NULL DEFAULT 0,
           generation INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS official_state (
           setting TEXT PRIMARY KEY, value INTEGER NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS appointments_log (
           id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, actor_id INTEGER NOT NULL,
           user_id INTEGER NOT NULL, action TEXT NOT NULL, title TEXT NOT NULL)""",
    )
    with db.transaction() as conn:
        for statement in tables:
            conn.execute(statement)


def queue_member_sync(conn, user_id):
    conn.execute("""INSERT INTO official_role_queue(user_id) VALUES (?)
                 ON CONFLICT(user_id) DO UPDATE SET generation=generation+1""", (user_id,))


def _record(conn, actor, user, action, title):
    conn.execute("INSERT INTO appointments_log(ts,actor_id,user_id,action,title) VALUES (?,?,?,?,?)",
                 (int(time.time()), actor, user, action, title))


class RoleService:
    def __init__(self, db, guild_id=None):
        self.db = db
        self.guild_id = guild_id
        self.lock = asyncio.Lock()

    def _guild(self, guild):
        if guild is None or (self.guild_id is not None and guild.id != self.guild_id):
            raise GameError("この操作はDiscord幕府で行ってください。")

    def _owner(self, guild, actor_id):
        self._guild(guild)
        if actor_id != guild.owner_id:
            raise GameError("任免権は、現在のサーバー所有者である将軍が持っています。")

    def titles(self, user_id):
        with self.db.read() as conn:
            rows = dict(conn.execute("SELECT category,title FROM offices WHERE user_id=?", (user_id,)))
        return tuple(rows[category] for category in CATEGORIES if category in rows)

    def history(self, limit=12):
        with self.db.read() as conn:
            return conn.execute("SELECT * FROM appointments_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def _target(self, guild, actor_id, target, title):
        self._owner(guild, actor_id)
        if target.guild.id != guild.id or target.bot:
            raise GameError("Discord幕府のプレイヤーを指定してください。")
        if title == SHOGUN:
            raise GameError("征夷大将軍はサーバー所有者の継承に合わせて自動で交代します。")
        if title not in CATEGORY_OF:
            raise GameError("「役職」の一覧から正式な役職名を選んでください。")
        return CATEGORY_OF[title]

    async def appoint(self, guild, actor_id, target, title):
        async with self.lock:
            category = self._target(guild, actor_id, target, title)
            if target.id == guild.owner_id and category == "幕府":
                raise GameError("将軍の幕府役職は征夷大将軍です。")
            with self.db.transaction() as conn:
                if not conn.execute("SELECT 1 FROM players WHERE user_id=?", (target.id,)).fetchone():
                    raise GameError("対象の方は、先に藩に所属してください。")
                occupant = conn.execute("SELECT user_id FROM offices WHERE title=? AND user_id!=?",
                                        (title, target.id)).fetchone()
                if title in SINGLE_SEATS and occupant:
                    raise GameError("この役職は一名制です。現在の就任者を解任してから任命してください。")
                previous = conn.execute("SELECT title FROM offices WHERE user_id=? AND category=?",
                                        (target.id, category)).fetchone()
                if previous and previous[0] == title:
                    raise GameError("すでにその役職に就いています。")
                if previous:
                    _record(conn, actor_id, target.id, "交代", previous[0])
                conn.execute("""INSERT INTO offices(user_id,category,title) VALUES(?,?,?)
                             ON CONFLICT(user_id,category) DO UPDATE SET title=excluded.title""",
                             (target.id, category, title))
                _record(conn, actor_id, target.id, "任命", title)
                queue_member_sync(conn, target.id)
            await self._apply_recorded(guild, target.id)

    async def dismiss(self, guild, actor_id, target, title):
        async with self.lock:
            self._target(guild, actor_id, target, title)
            with self.db.transaction() as conn:
                deleted = conn.execute("DELETE FROM offices WHERE user_id=? AND title=?", (target.id, title))
                if not deleted.rowcount:
                    raise GameError("対象の方はその役職に就いていません。")
                _record(conn, actor_id, target.id, "解任", title)
                queue_member_sync(conn, target.id)
            await self._apply_recorded(guild, target.id)

    async def _apply_recorded(self, guild, user_id):
        try:
            await self._apply(guild, user_id)
        except (discord.HTTPException, GameError) as error:
            detail = "Discordとの接続と、Botのロール管理権限をご確認ください。"
            if isinstance(error, GameError):
                detail = str(error)
            elif error.code == 30005:
                detail = "サーバーのロール数が上限です。公式ロール用の空きを確保してください。"
            raise GameError(f"任免を幕府の台帳に記録しました。Discordロールへの反映を再試行します。{detail}") from error

    async def reconcile_owner(self, guild, force=False):
        self._guild(guild)
        if not guild.owner_id:
            return
        async with self.lock:
            current = guild.owner_id
            recipients = [current]
            with self.db.transaction() as conn:
                old = conn.execute("SELECT value FROM official_state WHERE setting='shogun'").fetchone()
                changed = not old or old[0] != current
                if not changed and not force:
                    return
                if changed:
                    if old:
                        _record(conn, current, old[0], "将軍退任", SHOGUN)
                        recipients.insert(0, old[0])
                    former = conn.execute("SELECT title FROM offices WHERE user_id=? AND category='幕府'",
                                          (current,)).fetchone()
                    if former:
                        conn.execute("DELETE FROM offices WHERE user_id=? AND category='幕府'", (current,))
                        _record(conn, current, current, "交代", former[0])
                    conn.execute("INSERT OR REPLACE INTO official_state(setting,value) VALUES('shogun',?)",
                                 (current,))
                    _record(conn, current, current, "将軍就任", SHOGUN)
                for user_id in recipients:
                    queue_member_sync(conn, user_id)
            for user_id in recipients:
                await self._attempt(guild, user_id)

    async def audit(self, guild, limit=3):
        """Repair externally changed roles and returning players without a member gateway intent."""
        self._guild(guild)
        with self.db.transaction() as conn:
            state = dict(conn.execute("SELECT setting,value FROM official_state WHERE setting LIKE 'audit_%'"))
            now = int(time.time())
            if now - state.get("audit_at", 0) < 300:
                return
            rows = conn.execute("""SELECT user_id FROM players WHERE user_id != ?
                                ORDER BY CASE WHEN user_id > ? THEN 0 ELSE 1 END, user_id LIMIT ?""",
                                (guild.owner_id, state.get("audit_cursor", 0), limit)).fetchall()
            ids = ([guild.owner_id] if guild.owner_id else []) + [r[0] for r in rows]
            for user_id in ids:
                queue_member_sync(conn, user_id)
            cursor = rows[-1][0] if rows else 0
            conn.executemany("INSERT OR REPLACE INTO official_state(setting,value) VALUES(?,?)",
                             [("audit_at", now), ("audit_cursor", cursor)])
        for user_id in ids:
            async with self.lock:
                await self._attempt(guild, user_id)

    async def sync_member(self, member):
        self._guild(member.guild)
        if member.bot:
            return
        async with self.lock:
            with self.db.transaction() as conn:
                queue_member_sync(conn, member.id)
            await self._apply(member.guild, member.id)

    async def retry(self, guild, limit=20):
        self._guild(guild)
        with self.db.read() as conn:
            role_ids = conn.execute("SELECT role_id FROM official_roles").fetchall()
            rows = conn.execute("""SELECT user_id FROM official_role_queue
                                ORDER BY attempted_at,user_id LIMIT ?""", (limit,)).fetchall()
        # A vacant office or han still has a Discord role even with no members queued.
        for (role_id,) in role_ids:
            role = guild.get_role(role_id)
            if role is None or (role.hoist and role.mentionable):
                continue
            try:
                self._editable(guild, role)
                await role.edit(hoist=True, mentionable=True, reason="Discord幕府・公式ロールの表示とメンション設定")
            except (GameError, discord.HTTPException) as error:
                log.warning("公式ロール設定の再試行待ち role=%s: %s", role_id, error)
        for row in rows:
            async with self.lock:
                await self._attempt(guild, row[0])

    async def _attempt(self, guild, user_id):
        try:
            await self._apply(guild, user_id)
        except (GameError, discord.HTTPException) as error:
            log.warning("Discordロールの再試行待ち user=%s: %s", user_id, error)

    def _departed(self, user_id):
        with self.db.transaction() as conn:
            for row in conn.execute("SELECT title FROM offices WHERE user_id=?", (user_id,)):
                _record(conn, 0, user_id, "離脱退任", row[0])
            conn.execute("DELETE FROM offices WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM official_role_queue WHERE user_id=?", (user_id,))

    async def forget_departed(self, guild, user_id):
        self._guild(guild)
        async with self.lock:
            self._departed(user_id)

    async def release_absent(self, guild, actor_id, user_id):
        """Allow the shogun to free seats vacated while the bot was offline."""
        async with self.lock:
            self._owner(guild, actor_id)
            if not self.titles(user_id):
                raise GameError("このIDの方は幕府の役職に就いていません。")
            try:
                await guild.fetch_member(user_id)
            except discord.NotFound as error:
                if error.code != 10007:  # Unknown Member, not Unknown Guild
                    raise
                self._departed(user_id)
                return
            raise GameError("このプレイヤーは在籍中です。「解任」で役職を選んでください。")

    async def _apply(self, guild, user_id):
        """Re-read desired state and Discord membership for each attempt."""
        with self.db.transaction() as conn:
            entry = conn.execute("""UPDATE official_role_queue SET attempted_at=? WHERE user_id=?
                                 RETURNING generation""", (time.time_ns(), user_id)).fetchone()
            if not entry:
                return
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound as error:
            if error.code != 10007 or user_id == guild.owner_id:
                raise
            self._departed(user_id)
            return
        with self.db.read() as conn:
            bindings = dict(conn.execute("SELECT role_key,role_id FROM official_roles"))
            player = conn.execute("SELECT han FROM players WHERE user_id=?", (user_id,)).fetchone()
            titles = [row[0] for row in conn.execute("SELECT title FROM offices WHERE user_id=?", (user_id,))]
        desired = {f"title/{title}": title for title in titles}
        if user_id == guild.owner_id:
            desired["shogun"] = SHOGUN
        if player:
            desired["han/" + player[0]] = player[0]

        by_id = {role.id: role for role in member.roles}
        # Remove only Discord IDs owned by this installation. Same-name pre-existing
        # roles never enter the registry and are neither adopted nor removed.
        for key, bound in bindings.items():
            if key not in desired and bound in by_id:
                role = by_id[bound]
                self._editable(guild, role)
                await member.remove_roles(role, reason="Discord幕府・台帳に基づく退任／転藩")
        server_roles = None
        for key, label in desired.items():
            bound = bindings.get(key)
            role = guild.get_role(bound) if bound else None
            if bound and role is None:
                if server_roles is None:
                    server_roles = {r.id: r for r in await guild.fetch_roles()}
                role = server_roles.get(bound)
            if role is None:
                self._editable(guild)
                role = await guild.create_role(name=label, permissions=discord.Permissions.none(),
                                               hoist=True, mentionable=True, reason="Discord幕府・公式ロールの新設")
                with self.db.transaction() as conn:
                    conn.execute("""INSERT INTO official_roles(role_key,role_id) VALUES(?,?)
                                 ON CONFLICT(role_key) DO UPDATE SET role_id=excluded.role_id""",
                                 (key, role.id))
            if role.id not in by_id:
                self._editable(guild, role)
                if role.name != label or role.permissions.value or any(
                    channel.overwrites_for(role).pair()[0].value for channel in guild.channels
                ):
                    raise GameError(f"公式ロール「{label}」の名前または権限設定を元に戻してください。")
                await member.add_roles(role, reason="Discord幕府・台帳に基づく就任／所属")
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM official_role_queue WHERE user_id=? AND generation=?", (user_id, entry[0]))

    @staticmethod
    def _editable(guild, role=None):
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles:
            raise GameError("bakufu bot に「ロールの管理」権限を付与してください。")
        if role is not None and (role.managed or role.is_default() or role >= me.top_role):
            raise GameError("サーバー設定で bakufu bot のロールを公式ロールより上に配置してください。")
