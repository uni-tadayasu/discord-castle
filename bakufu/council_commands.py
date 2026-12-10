"""ディスコード城の評定所。議案・投票・裁可の操作窓口。"""

import asyncio
import time

import discord
from discord import app_commands

from . import council

VOTES = [app_commands.Choice(name="賛成", value="for"), app_commands.Choice(name="反対", value="against")]
DECISIONS = [app_commands.Choice(name="採択", value="adopted"), app_commands.Choice(name="却下", value="rejected")]
STAGES = [
    app_commands.Choice(name="全件", value="all"),
    app_commands.Choice(name="投票受付中", value="voting"),
    app_commands.Choice(name="裁可待ち", value="awaiting"),
    app_commands.Choice(name="終結した議案", value="closed"),
]


def _display(text):
    text = discord.utils.escape_mentions(text).replace("<", "＜").replace(">", "＞")
    return discord.utils.escape_markdown(text, ignore_links=False)


def _detail_card(petition):
    progress = council.status(petition, int(time.time()))
    card = discord.Embed(
        title=f"評定所　第{petition['id']}号　{_display(petition['title'])}",
        description=_display(petition["body"]),
        color=0x9F7535,
    )
    card.add_field(name="提出", value=f"{petition['han']}　<@{petition['author_id']}>")
    card.add_field(name="状況", value=council.STATUS_LABEL[progress])
    card.add_field(name="票数", value=f"賛成 {petition['votes_for']} ・ 反対 {petition['votes_against']}")
    card.add_field(name="投票締切", value=f"<t:{petition['closes_at']}:F>")
    if petition["reason"] is not None:
        card.add_field(name="将軍の裁可理由", value=_display(petition["reason"]), inline=False)
    if petition["resolved_at"] is not None:
        card.add_field(name="記録", value=f"<@{petition['resolved_by']}>　<t:{petition['resolved_at']}:f>")
    if progress == "voting":
        card.set_footer(text="藩士は /評定 投票 から議案番号を指定して投票できます。")
    return card


def register(client):
    group = app_commands.Group(name="評定", description="藩士が議案を届け出て、将軍が裁可する評定所")

    @group.command(name="提出", description="議案を提出して48時間の投票を開く（一人につき受付中の議案一件）")
    @app_commands.rename(title="件名", body="本文")
    @app_commands.describe(title="60文字以内", body="400文字以内")
    async def submit(interaction: discord.Interaction, title: str, body: str):
        await interaction.response.defer(thinking=True)
        number = await asyncio.to_thread(council.submit, client.db, interaction.user.id, title, body)
        petition = await asyncio.to_thread(council.detail, client.db, number)
        await interaction.followup.send(embed=_detail_card(petition), allowed_mentions=discord.AllowedMentions.none())

    @group.command(name="投票", description="議案に賛成・反対を投じる。締切までは変更可能")
    @app_commands.rename(number="番号", choice="賛否")
    @app_commands.choices(choice=VOTES)
    async def vote(interaction: discord.Interaction, number: app_commands.Range[int, 1], choice: app_commands.Choice[str]):
        await interaction.response.defer(thinking=True, ephemeral=True)
        await asyncio.to_thread(council.vote, client.db, interaction.user.id, number, choice.value)
        await interaction.followup.send(
            f"第{number}号に「{choice.name}」の票を記録しました。締切までは変更できます。",
            ephemeral=True,
        )

    @group.command(name="議案", description="議案の本文、票数、裁可の内容を読む")
    @app_commands.rename(number="番号")
    async def view(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        card = _detail_card(council.detail(client.db, number))
        await interaction.response.send_message(embed=card, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @group.command(name="一覧", description="評定の議案を新しい順に表示する")
    @app_commands.rename(stage="区分", page="頁")
    @app_commands.choices(stage=STAGES)
    async def listing(interaction: discord.Interaction, stage: app_commands.Choice[str] | None = None,
                      page: app_commands.Range[int, 1, 100_000] = 1):
        rows, more, now = council.list_petitions(client.db, stage.value if stage else "all", page)
        card = discord.Embed(title=f"評定所　{stage.name if stage else '全件'}　第{page}頁", color=0x9F7535)
        if not rows:
            card.description = "この頁には議案がありません。藩士は /評定 提出 から議案を提出できます。"
        for petition in rows:
            progress = council.STATUS_LABEL[council.status(petition, now)]
            card.add_field(name=f"第{petition['id']}号　{_display(petition['title'])}",
                           value=f"{petition['han']}　・　{progress}", inline=False)
        footer = "本文と票数を見るには /評定 議案 で番号を指定してください。"
        if more:
            footer += f"　次の頁は {page + 1} です。"
        card.set_footer(text=footer)
        await interaction.response.send_message(embed=card, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @group.command(name="裁可", description="将軍が投票締切後の議案を採択または却下し、理由を記録する")
    @app_commands.rename(number="番号", result="結果", reason="理由")
    @app_commands.describe(reason="200文字以内")
    @app_commands.choices(result=DECISIONS)
    async def decide(interaction: discord.Interaction, number: app_commands.Range[int, 1],
                     result: app_commands.Choice[str], reason: str):
        await interaction.response.defer(thinking=True)
        await asyncio.to_thread(council.decide, client.db, interaction.user.id, interaction.guild.owner_id,
                                number, result.value, reason)
        petition = await asyncio.to_thread(council.detail, client.db, number)
        await interaction.followup.send(embed=_detail_card(petition), allowed_mentions=discord.AllowedMentions.none())

    @group.command(name="取下げ", description="投票締切の前に自分の議案を取り下げる")
    @app_commands.rename(number="番号")
    async def withdraw(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        await interaction.response.defer(thinking=True)
        await asyncio.to_thread(council.withdraw, client.db, interaction.user.id, number)
        await interaction.followup.send(f"評定所の第{number}号は提出者が取り下げました。")

    client.tree.add_command(group)
