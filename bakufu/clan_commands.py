"""藩パネルの操作と入力項目。"""
import asyncio

import discord

from . import clans
from .db import GameError
from .panel_types import Action, Field
from .roles import SHOGUN


async def list_han(client, interaction: discord.Interaction, region: str | None = None) -> discord.Embed:
    regions = (region,) if region else clans.REGIONS
    embed = discord.Embed(title="全国藩帳", color=0x375A72)
    for name in regions:
        names = [han.name for han in clans.CATALOG.values() if han.region == name]
        embed.add_field(name=f"{name}（{len(names)}藩）", value="・".join(names), inline=False)
    embed.description = "「名簿」で各藩の藩士を確認できます。初めて仕官する方は「所属」から藩を選んでください。"
    if "沖縄" in regions:
        embed.set_footer(text="琉球藩は明治5年（1872年）設置。時代を越えた参加枠として収録しています。")
    return embed


async def join(client, interaction: discord.Interaction, han_name: str) -> str:
    han = await asyncio.to_thread(clans.enroll, client.db, interaction.user.id, han_name)
    warning = await client.sync_player(interaction.user)
    message = f"**{han.name}**に仕官しました。「藩籍」で所属を確認できます。"
    return f"{message}\n{warning}" if warning else message


async def move(client, interaction: discord.Interaction, han_name: str) -> str:
    old_name, han = await asyncio.to_thread(clans.transfer, client.db, interaction.user.id, han_name)
    warning = await client.sync_player(interaction.user)
    message = f"**{old_name}**から**{han.name}**に転藩しました。"
    return f"{message}\n{warning}" if warning else message


async def profile(client, interaction: discord.Interaction, member: discord.Member | None = None) -> discord.Embed:
    target = member or interaction.user
    row = await asyncio.to_thread(clans.enrollment, client.db, target.id)
    official = list(await asyncio.to_thread(client.role_service.titles, target.id))
    if target.id == interaction.guild.owner_id:
        official.insert(0, SHOGUN)
    embed = discord.Embed(title=f"{target.display_name}の藩籍", color=0x375A72)
    if row:
        embed.add_field(name="所属藩", value=row["han"])
        embed.add_field(name="この藩への仕官日", value=f"<t:{row['joined_at']}:D>")
        if target.id == interaction.user.id:
            next_move = row["joined_at"] + clans.TRANSFER_INTERVAL
            embed.add_field(name="転藩解禁", value=f"<t:{next_move}:F>", inline=False)
    else:
        embed.add_field(name="所属藩", value="未所属（「所属」で仕官できます）")
    embed.add_field(name="家格・位階・官職", value=" ／ ".join(official) or "任官なし", inline=False)
    return embed


async def show_roster(
    client, interaction: discord.Interaction, han_name: str | None = None, page: int = 1
) -> discord.Embed:
    if han_name is None:
        record = await asyncio.to_thread(clans.enrollment, client.db, interaction.user.id)
        if not record:
            raise GameError("藩を選択してください。「所属」で仕官すると自藩の名簿を開けます。")
        han_name = record["han"]
    han, total, pages, members = await asyncio.to_thread(clans.roster, client.db, han_name, page)
    text = "\n".join(f"<@{row['user_id']}>　仕官 <t:{row['joined_at']}:d>" for row in members)
    embed = discord.Embed(
        title=f"{han.name}の藩士名簿", description=text or "この藩の最初の藩士を募集中です。", color=0x375A72
    )
    embed.set_footer(text=f"{han.region}　｜　登録藩士 {total}人　｜　{page} / {pages} ページ")
    return embed


HAN_OPTIONS = tuple((f"{han.name}（{han.region}・{han.kana}）", han.name) for han in clans.CATALOG.values())
ACTIONS = (
    Action("list", "藩一覧", list_han, (
        Field("region", "地域（省略すると全国）", "select", options=tuple((r, r) for r in clans.REGIONS), optional=True),
    )),
    Action("join", "所属", join, (Field("han_name", "仕官する藩", "select", options=HAN_OPTIONS),)),
    Action("move", "転藩", move, (Field("han_name", "転藩先", "select", options=HAN_OPTIONS),), confirm=True),
    Action("profile", "藩籍", profile, (Field("member", "藩士（省略すると自分）", "member", optional=True),)),
    Action("roster", "名簿", show_roster, (
        Field("han_name", "藩（省略すると自藩）", "select", options=HAN_OPTIONS, optional=True),
        Field("page", "ページ", "int", default=1, optional=True, min_value=1),
    )),
)
