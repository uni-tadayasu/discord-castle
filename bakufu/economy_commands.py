"""Discord entry points for the castle's civil administration."""
import asyncio
import time

import discord
from discord import app_commands

from . import economy as game
from .db import GameError


def _choices(options):
    return [app_commands.Choice(name=option, value=option) for option in options]


async def _run(interaction, function, *args, private=True):
    await interaction.response.defer(ephemeral=private, thinking=True)
    return await asyncio.to_thread(function, *args)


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
    embed.add_field(name="発布理由", value=discord.utils.escape_markdown(edict.reason), inline=False)
    if edict.issuer is not None:
        embed.add_field(name="発布者・日時", value=f"<@{edict.issuer}> ｜ <t:{edict.issued_at}:f>")
    return embed


def register(client):
    group = app_commands.Group(name="内政", description="ディスコード城と全国の藩の勘定・出仕・普請")

    @group.command(name="俸禄", description="日本時間で一日一回、勘定所から俸禄を受け取ります")
    async def stipend(itx: discord.Interaction):
        amount = await _run(itx, game.collect_stipend, client.db, itx.user.id, itx.id)
        await itx.followup.send(f"勘定所より俸禄 **{amount:,} 両** を受け取りました。")

    @group.command(name="出仕", description="20分に一度のお務め。俸給・功績を得て、藩の石高と城の公金を増やします")
    @app_commands.rename(duty="務め")
    @app_commands.describe(duty="新田開発は石高が高く、商いの取締りは俸給が高いお務めです")
    @app_commands.choices(duty=_choices(game.DUTIES))
    async def duty(itx: discord.Interaction, duty: str):
        result = await _run(itx, game.serve, client.db, itx.user.id, duty, itx.id)
        await itx.followup.send(
            f"**{duty}** を終え、俸給 **{result.pay:,} 両** と功績 **{result.merit} 点** を得ました。\n"
            f"{result.han}の石高 +{result.rice} 石、藩庫 +{result.han_tax} 両、幕府の公金 +{result.castle_tax} 両。\n"
            f"次の出仕は <t:{result.next_duty}:R> です。"
        )

    @group.command(name="財布", description="自分の所持金・功績・寄進額と、次にできるお務めを調べます")
    async def purse(itx: discord.Interaction):
        account = await _run(itx, game.wallet, client.db, itx.user.id)
        duty_ready = "受付中" if account["next_duty"] <= time.time() else f"<t:{account['next_duty']}:R>"
        stipend = "受取可能" if account["stipend_ready"] else "本日受取済み"
        await itx.followup.send(
            f"**{account['han']}の勘定帳**\n所持金 {account['coins']:,} 両 ｜ 功績 {account['merit']:,} 点\n"
            f"累計寄進 {account['contributions']:,} 両 ｜ 俸禄 {stipend} ｜ 出仕 {duty_ready}"
        )

    @group.command(name="寄進", description="手持ちの両を所属藩の藩庫または城の公金に納めます")
    @app_commands.rename(target="寄進先", amount="金額")
    @app_commands.describe(amount="寄進する両の数")
    @app_commands.choices(target=_choices(("所属藩", "ディスコード城")))
    async def donation(itx: discord.Interaction, target: str, amount: app_commands.Range[int, 1, game.MAX_DONATION]):
        name = await _run(itx, game.donate, client.db, itx.user.id, target, amount, itx.id)
        await itx.followup.send(f"**{name}** に **{amount:,} 両** を納めました。")

    @group.command(name="藩勘定", description="所属藩の人数・石高・藩庫と用水路の普請費を確認します")
    async def domain(itx: discord.Interaction):
        han, members, (coins, rice, level) = await _run(itx, game.domain_book, client.db, itx.user.id)
        await itx.followup.send(
            f"**{han}の藩勘定**\n藩士 {members:,} 人 ｜ 石高 {rice:,} 石 ｜ 藩庫 {coins:,} 両\n"
            f"用水路 Lv.{level} ｜ {_price(game.HAN_FACILITY, level)}\n"
            f"用水路の整備により、藩士が一度出仕するごとに石高 +{5 * level} 石の加算があります。"
        )

    @group.command(name="城下", description="ディスコード城の公金・各施設の効果と次の普請費を閲覧します")
    async def castle(itx: discord.Interaction):
        funds, levels = await _run(itx, game.castle_book, client.db, private=False)
        embed = discord.Embed(title="ディスコード城 御普請帳", description=f"幕府の公金 **{funds:,} 両**", color=0x88703D)
        for duty_name, duty in game.DUTIES.items():
            level = levels[duty.facility]
            effects = f"{duty_name}の総俸給 +{level * 10} 両"
            if duty.facility == "勘定所":
                effects += f"、毎日の俸禄 +{level * 10} 両"
            embed.add_field(name=f"{duty.facility} Lv.{level}", value=f"{effects}\n{_price(duty.facility, level)}")
        await itx.followup.send(embed=embed)

    @group.command(name="普請", description="藩士は藩庫で用水路を、将軍は幕府の公金で城の施設を一段階拡張します")
    @app_commands.rename(facility="施設")
    @app_commands.choices(facility=_choices((game.HAN_FACILITY, *game.CASTLE_FACILITIES)))
    async def works(itx: discord.Interaction, facility: str):
        if itx.guild is None:
            raise GameError("Discord幕府で実行してください。")
        level, cost = await _run(itx, game.upgrade, client.db, itx.user.id, itx.guild.owner_id, facility, itx.id)
        await itx.followup.send(f"普請に **{cost:,} 両** を充て、**{facility}** を **Lv.{level}** に拡張しました。")

    @group.command(name="番付", description="全国の藩の石高、個人の功績・累計寄進額の上位10件を発表します")
    @app_commands.rename(category="種別")
    @app_commands.choices(category=_choices(("藩の石高", "個人の功績", "個人の寄進")))
    async def ranks(itx: discord.Interaction, category: str):
        rows = await _run(itx, game.leaderboard, client.db, category, private=False)
        units = {"藩の石高": "石", "個人の功績": "点", "個人の寄進": "両"}
        lines = [
            f"{place}. {name if category == '藩の石高' else f'<@{name}>'}　{score:,} {units[category]}"
            for place, (name, score) in enumerate(rows, 1)
        ]
        await itx.followup.send(
            f"**{category} 番付**\n" + ("\n".join(lines) or "まだ記録がありません。"),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    client.tree.add_command(group)

    edicts = app_commands.Group(name="御触書", description="将軍が定める出仕の公金配分を発布・確認")

    @edicts.command(name="確認", description="現在の幕府の取り分と直近の発布理由を閲覧します")
    async def show_edict(itx: discord.Interaction):
        edict = await _run(itx, game.current_edict, client.db)
        await itx.followup.send(embed=_edict_embed(edict), allowed_mentions=discord.AllowedMentions.none())

    @edicts.command(name="発布", description="将軍が幕府の取り分を全国一律で定め、発布理由をこのチャンネルに掲示します")
    @app_commands.rename(rate="幕府の取り分", reason="発布理由")
    @app_commands.describe(rate="今後の出仕に適用する割合（0〜30%、所属藩の取り分は一律10%）",
                           reason="この割合を定める理由")
    async def proclaim(itx: discord.Interaction, rate: app_commands.Range[int, 0, game.MAX_CASTLE_TAX],
                       reason: app_commands.Range[str, 1, game.MAX_EDICT_REASON]):
        if itx.guild is None or itx.user.id != itx.guild.owner_id:
            raise GameError("御触書を発布できるのは将軍（サーバー所有者）のみです。")
        edict = await _run(itx, game.issue_edict, client.db, itx.user.id, itx.guild.owner_id,
                           rate, reason, itx.id, private=False)
        await itx.followup.send(embed=_edict_embed(edict), allowed_mentions=discord.AllowedMentions.none())

    client.tree.add_command(edicts)
