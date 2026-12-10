"""Panel actions for the castle's civil administration."""

import asyncio
import time

import discord

from . import economy as game
from .db import GameError
from .panel_types import Action, Field


def _options(names):
    return tuple((name, name) for name in names)


def _price(facility, level):
    if level >= game.MAX_LEVEL:
        return "上限到達"
    return f"次の普請 {game.upgrade_cost(facility, level):,} 両"


def _edict_embed(edict):
    embed = discord.Embed(title="幕府御触書　出仕の公金配分", color=0x88703D)
    embed.description = (
        f"出仕の総俸給から **幕府 {edict.tax_rate}%**、**所属藩 10%** を公金に納め、残額を藩士に支給します。"
        "それぞれ1両未満を切り捨てます。"
    )
    reason = discord.utils.escape_markdown(discord.utils.escape_mentions(edict.reason))
    embed.add_field(name="発布理由", value=reason, inline=False)
    if edict.issuer is not None:
        embed.add_field(name="発布者・日時", value=f"<@{edict.issuer}> ｜ <t:{edict.issued_at}:f>")
    return embed


async def stipend(client, interaction) -> str:
    amount = await asyncio.to_thread(game.collect_stipend, client.db, interaction.user.id, interaction.id)
    return f"勘定所より俸禄 **{amount:,} 両** を受け取りました。"


async def serve(client, interaction, duty: str) -> str:
    result = await asyncio.to_thread(game.serve, client.db, interaction.user.id, duty, interaction.id)
    return (
        f"**{duty}** を終え、俸給 **{result.pay:,} 両** と功績 **{result.merit} 点** を得ました。\n"
        f"{result.han}の石高 +{result.rice} 石、藩庫 +{result.han_tax} 両、幕府の公金 +{result.castle_tax} 両。\n"
        f"次の出仕は <t:{result.next_duty}:R> です。"
    )


async def purse(client, interaction) -> str:
    account = await asyncio.to_thread(game.wallet, client.db, interaction.user.id)
    duty_ready = "受付中" if account["next_duty"] <= time.time() else f"<t:{account['next_duty']}:R>"
    stipend_status = "受取可能" if account["stipend_ready"] else "本日受取済み"
    return (
        f"**{account['han']}の勘定帳**\n所持金 {account['coins']:,} 両 ｜ 功績 {account['merit']:,} 点\n"
        f"累計寄進 {account['contributions']:,} 両 ｜ 俸禄 {stipend_status} ｜ 出仕 {duty_ready}"
    )


async def donation(client, interaction, target: str, amount: int) -> str:
    name = await asyncio.to_thread(game.donate, client.db, interaction.user.id, target, amount, interaction.id)
    return f"**{name}** に **{amount:,} 両** を納めました。"


async def domain(client, interaction) -> str:
    han, members, (coins, rice, level) = await asyncio.to_thread(game.domain_book, client.db, interaction.user.id)
    return (
        f"**{han}の藩勘定**\n藩士 {members:,} 人 ｜ 石高 {rice:,} 石 ｜ 藩庫 {coins:,} 両\n"
        f"用水路 Lv.{level} ｜ {_price(game.HAN_FACILITY, level)}\n"
        f"用水路の整備により、藩士が一度出仕するごとに石高 +{5 * level} 石の加算があります。"
    )


async def castle(client, interaction) -> discord.Embed:
    funds, levels = await asyncio.to_thread(game.castle_book, client.db)
    embed = discord.Embed(title="ディスコード城 御普請帳", description=f"幕府の公金 **{funds:,} 両**", color=0x88703D)
    for duty_name, duty in game.DUTIES.items():
        level = levels[duty.facility]
        effects = f"{duty_name}の総俸給 +{level * 10} 両"
        if duty.facility == "勘定所":
            effects += f"、毎日の俸禄 +{level * 10} 両"
        embed.add_field(name=f"{duty.facility} Lv.{level}", value=f"{effects}\n{_price(duty.facility, level)}")
    return embed


async def works(client, interaction, facility: str) -> str:
    if interaction.guild is None:
        raise GameError("Discord幕府で実行してください。")
    level, cost = await asyncio.to_thread(
        game.upgrade, client.db, interaction.user.id, interaction.guild.owner_id, facility, interaction.id,
    )
    return f"普請に **{cost:,} 両** を充て、**{facility}** を **Lv.{level}** に拡張しました。"


RANK_UNITS = {"藩の石高": "石", "個人の功績": "点", "個人の寄進": "両"}


async def ranks(client, interaction, category: str) -> str:
    rows = await asyncio.to_thread(game.leaderboard, client.db, category)
    lines = [
        f"{place}. {name if category == '藩の石高' else f'<@{name}>'}　{score:,} {RANK_UNITS[category]}"
        for place, (name, score) in enumerate(rows, 1)
    ]
    return f"**{category} 番付**\n" + ("\n".join(lines) or "まだ記録がありません。")


async def show_edict(client, interaction) -> discord.Embed:
    return _edict_embed(await asyncio.to_thread(game.current_edict, client.db))


async def proclaim(client, interaction, rate: int, reason: str) -> discord.Embed:
    if interaction.guild is None or interaction.user.id != interaction.guild.owner_id:
        raise GameError("御触書を発布できるのは将軍（サーバー所有者）のみです。")
    edict = await asyncio.to_thread(
        game.issue_edict, client.db, interaction.user.id, interaction.guild.owner_id, rate, reason, interaction.id,
    )
    return _edict_embed(edict)


ACTIONS = (
    Action("stipend", "俸禄", stipend),
    Action("duty", "出仕", serve, (Field("duty", "務め", "select", options=_options(game.DUTIES)),)),
    Action("purse", "財布", purse),
    Action("donation", "寄進", donation, (
        Field("target", "寄進先", "select", options=_options(("所属藩", "ディスコード城"))),
        Field("amount", "金額（両）", "int", min_value=1, max_value=game.MAX_DONATION),
    ), confirm=True),
    Action("domain", "藩勘定", domain),
    Action("castle", "城下", castle),
    Action("works", "普請", works, (
        Field("facility", "施設", "select", options=_options((game.HAN_FACILITY, *game.CASTLE_FACILITIES))),
    ), confirm=True),
    Action("ranks", "番付", ranks, (Field("category", "種別", "select", options=_options(RANK_UNITS)),)),
)

EDICTS = (
    Action("show_edict", "確認", show_edict),
    Action("proclaim", "発布", proclaim, (
        Field("rate", "幕府の取り分（%）", "int", min_value=0, max_value=game.MAX_CASTLE_TAX),
        Field("reason", "発布理由", max_length=game.MAX_EDICT_REASON),
    ), owner_only=True, confirm=True),
)
