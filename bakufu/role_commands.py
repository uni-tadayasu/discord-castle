"""役職パネルの辞令交付、任免記録と公式ロール同期。"""
import asyncio

import discord

from .db import GameError
from .panel_types import Action, Field
from .roles import CATEGORIES, CATEGORY_OF, SHOGUN, SINGLE_SEATS


async def appoint(client, interaction: discord.Interaction, target: discord.Member, title: str) -> str:
    await client.role_service.appoint(interaction.guild, interaction.user.id, target, title)
    return f"<@{target.id}> を **{title}** に任命し、公式ロールに反映しました。"


async def dismiss(client, interaction: discord.Interaction, target: discord.Member, title: str) -> str:
    await client.role_service.dismiss(interaction.guild, interaction.user.id, target, title)
    return f"<@{target.id}> を **{title}** から解任しました。"


async def offices(client, interaction: discord.Interaction) -> discord.Embed:
    card = discord.Embed(title="ディスコード城　役職帳", color=0x74512D)
    card.description = f"**{SHOGUN}**　<@{interaction.guild.owner_id}>\n家格・幕府・太政官・位階を一つずつ兼任できます。"
    with client.db.read() as conn:
        occupants = {row["title"]: row["user_id"] for row in conn.execute("SELECT title,user_id FROM offices")
                     if row["title"] in SINGLE_SEATS}
    for category, titles in CATEGORIES.items():
        seats = []
        general = []
        for title in titles:
            if title in SINGLE_SEATS:
                holder = f"<@{occupants[title]}>" if title in occupants else "空席"
                seats.append(f"{title}（{holder}）")
            else:
                general.append(title)
        value = "\n".join(seats + (["・".join(general)] if general else []))
        card.add_field(name=category, value=value, inline=False)
    return card


async def records(client, interaction: discord.Interaction) -> discord.Embed:
    card = discord.Embed(title="幕府任免録", color=0x74512D)
    history = await asyncio.to_thread(client.role_service.history)
    lines = [f"<t:{row['ts']}:d>　{row['action']}　**{row['title']}**　<@{row['user_id']}>" for row in history]
    card.description = "\n".join(lines) or "任免の記録はまだありません。"
    return card


async def resync(client, interaction: discord.Interaction, target: discord.Member | None = None) -> str:
    member = target or interaction.user
    if member.id != interaction.user.id and interaction.user.id != interaction.guild.owner_id:
        raise GameError("他の藩士を指定できるのは将軍だけです。")
    if member.bot:
        raise GameError("藩士を指定してください。")
    await client.role_service.sync_member(member)
    return "所属藩と役職を公式ロールに反映しました。"


async def clear_absent(client, interaction: discord.Interaction, member_id: str) -> str:
    if not member_id.isascii() or not member_id.isdigit() or len(member_id) > 19:
        raise GameError("DiscordのユーザーIDを数字で入力してください。")
    user_id = int(member_id)
    if not 0 < user_id < 2**63:
        raise GameError("有効なDiscordユーザーIDを指定してください。")
    await client.role_service.release_absent(interaction.guild, interaction.user.id, user_id)
    return "退会を確認し、その藩士の役職を空席に戻しました。"


APPOINTMENT_FIELDS = (
    Field("target", "対象の藩士", "member"),
    Field("title", "役職", "select", options=tuple((f"{group}　{title}", title) for title, group in CATEGORY_OF.items())),
)
ACTIONS = (
    Action("offices", "役職一覧", offices),
    Action("records", "任免記録", records),
    Action("sync", "役職同期", resync, (Field("target", "藩士（省略すると自分）", "member", optional=True),)),
    Action("appoint", "任命", appoint, APPOINTMENT_FIELDS, owner_only=True, confirm=True),
    Action("dismiss", "解任", dismiss, APPOINTMENT_FIELDS, owner_only=True, confirm=True),
    Action("clear_absent", "空席整理", clear_absent, (
        Field("member_id", "退会済みの藩士のDiscordユーザーID", max_length=19, placeholder="数字で入力"),
    ), owner_only=True, confirm=True),
)
