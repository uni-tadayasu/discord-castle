"""Provision the castle and occupied han residences in the configured guild."""
import asyncio
from dataclasses import dataclass

import discord

from .clans import CATALOG
from .db import GameError


@dataclass(frozen=True)
class _Room:
    key: str
    name: str
    parent_key: str | None = None
    topic: str | None = None

    @property
    def channel_type(self):
        return discord.ChannelType.text if self.parent_key else discord.ChannelType.category


_CASTLE = (
    _Room("category:castle", "ディスコード城"),
    _Room("room:b", "大手門", "category:castle", "初めての方は /b で大手門を開き、城内の行き先を選んでください。"),
    _Room("room:d", "御触書", "category:castle", "/d で幕府の御触書を確認できます。"),
    _Room("room:r", "役職帳", "category:castle", "/r で幕府の役職や任免の記録を確認できます。"),
    _Room("category:administration", "幕府政庁"),
    _Room("room:h", "藩籍所", "category:administration", "/h で所属する藩を選び、藩士の名簿を確認できます。"),
    _Room("room:e", "勘定所", "category:administration", "/e で藩の財政を確認し、内政を進められます。"),
    _Room("room:c", "評定所", "category:administration", "/c で議案を提出し、評定に参加できます。"),
)
_PERMISSION_NOTICE = "bakufu bot に「チャンネルの管理」権限を付与してください。"


def install(db):
    with db.transaction() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS castle_channels (
            channel_key TEXT PRIMARY KEY, channel_id INTEGER NOT NULL UNIQUE
        )""")


def _layout(active_han):
    rooms = list(_CASTLE)
    regions = set()
    for han in CATALOG.values():
        if han.name not in active_han:
            continue
        parent_key = f"region:{han.region}"
        if han.region not in regions:
            regions.add(han.region)
            rooms.append(_Room(parent_key, f"藩邸・{han.region}"))
        rooms.append(_Room(f"han:{han.name}", f"{han.name}屋敷", parent_key,
                           f"{han.name}の藩邸です。/h で所属や藩士の名簿を確認できます。"))
    return rooms


def _match_existing(room, parent, channels, reserved_ids):
    matches = [ch for ch in channels if ch.type == room.channel_type and ch.name == room.name
               and (parent is None or ch.category_id == parent.id)]
    if len(matches) > 1:
        location = parent.name if parent else "サーバー"
        raise GameError(f"「{location}」内に同名の「{room.name}」が複数あります。"
                        "城で使うものが一つになるように名前を変更してください。")
    if matches and matches[0].id in reserved_ids:
        raise GameError(f"「{room.name}」は別の城内施設として台帳に登録されています。"
                        "Discordで施設の名前を確認してください。")
    return matches[0] if matches else None


class ChannelService:
    def __init__(self, db, guild_id: int):
        self.db = db
        self.guild_id = guild_id
        self.lock = asyncio.Lock()

    async def reconcile(self, guild) -> int:
        """Return the number of categories and text channels created on this pass."""
        if guild is None or guild.id != self.guild_id:
            raise GameError("この操作はDiscord幕府で行ってください。")
        async with self.lock:
            if guild.me is None or not guild.me.guild_permissions.manage_channels:
                raise GameError(_PERMISSION_NOTICE)
            with self.db.read() as conn:
                bindings = dict(conn.execute("SELECT channel_key, channel_id FROM castle_channels"))
                active_han = {row[0] for row in conn.execute("SELECT DISTINCT han FROM players")}
            rooms = _layout(active_han)
            cached_types = {ch.id: ch.type for ch in guild.channels}
            if all(cached_types.get(bindings.get(room.key)) == room.channel_type for room in rooms):
                return 0

            # Resolve absent IDs and recover any creation interrupted before its DB commit.
            channels = {ch.id: ch for ch in await guild.fetch_channels()}
            reserved_ids = set(bindings.values())
            created = 0
            for room in rooms:
                channel = channels.get(bindings.get(room.key))
                if channel is not None:
                    if channel.type != room.channel_type:
                        raise GameError(f"台帳にある「{room.name}」のチャンネル種別が変更されています。"
                                        "Discordで種別を確認してください。")
                    continue
                parent = channels[bindings[room.parent_key]] if room.parent_key else None
                channel = _match_existing(room, parent, channels.values(), reserved_ids)
                if channel is None:
                    if parent is None:
                        channel = await guild.create_category(name=room.name)
                    else:
                        channel = await guild.create_text_channel(name=room.name, category=parent, topic=room.topic)
                    channels[channel.id] = channel
                    created += 1
                with self.db.transaction() as conn:
                    conn.execute("""INSERT INTO castle_channels(channel_key, channel_id) VALUES (?, ?)
                                 ON CONFLICT(channel_key) DO UPDATE SET channel_id=excluded.channel_id""",
                                 (room.key, channel.id))
                bindings[room.key] = channel.id
                reserved_ids.add(channel.id)
            return created
