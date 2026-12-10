"""ディスコード城の評定所。議案・投票・裁可のパネル操作。"""

import asyncio
import time

import discord

from . import council
from .db import GameError
from .panel_types import Action, Field

VOTES = {"for": "賛成", "against": "反対"}
DECISIONS = (("採択", "adopted"), ("却下", "rejected"))
STAGES = {"all": "全件", "voting": "投票受付中", "awaiting": "裁可待ち", "closed": "終結した議案"}
NUMBER = Field("number", "議案番号", "int", min_value=1, max_value=2**63 - 1)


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
        card.set_footer(text="「評定」の「投票」で議案番号を指定して投票できます。")
    return card


async def submit(client, interaction, title, body):
    number = await asyncio.to_thread(council.submit, client.db, interaction.user.id, title, body)
    return await view(client, interaction, number)


async def vote(client, interaction, number, choice):
    await asyncio.to_thread(council.vote, client.db, interaction.user.id, number, choice)
    return f"第{number}号に「{VOTES[choice]}」の票を記録しました。締切までは変更できます。"


async def view(client, interaction, number):
    petition = await asyncio.to_thread(council.detail, client.db, number)
    return _detail_card(petition)


async def listing(client, interaction, stage="all", page=1):
    rows, more, now = await asyncio.to_thread(council.list_petitions, client.db, stage, page)
    card = discord.Embed(title=f"評定所　{STAGES[stage]}　第{page}頁", color=0x9F7535)
    if not rows:
        card.description = "この頁には議案がありません。「評定」の「提出」で議案を提出できます。"
    for petition in rows:
        progress = council.STATUS_LABEL[council.status(petition, now)]
        card.add_field(name=f"第{petition['id']}号　{_display(petition['title'])}",
                       value=f"{petition['han']}　・　{progress}", inline=False)
    footer = "本文と票数を見るには「評定」の「議案」で番号を指定してください。"
    if more:
        footer += f"　次の頁は {page + 1} です。"
    card.set_footer(text=footer)
    return card


async def decide(client, interaction, number, result, reason):
    if interaction.guild is None or interaction.user.id != interaction.guild.owner_id:
        raise GameError("議案の裁可は将軍（サーバー所有者）専用です。")
    await asyncio.to_thread(council.decide, client.db, interaction.user.id, interaction.guild.owner_id,
                            number, result, reason)
    return await view(client, interaction, number)


async def withdraw(client, interaction, number):
    await asyncio.to_thread(council.withdraw, client.db, interaction.user.id, number)
    return f"評定所の第{number}号は提出者が取り下げました。"


ACTIONS = (
    Action("submit", "提出", submit, (Field("title", "件名", max_length=60), Field("body", "本文", max_length=400))),
    Action("vote", "投票", vote, (
        NUMBER, Field("choice", "賛否", "select", options=tuple((label, key) for key, label in VOTES.items())),
    ), confirm=True),
    Action("view", "議案", view, (NUMBER,)),
    Action("list", "一覧", listing, (
        Field("stage", "区分", "select", options=tuple((label, key) for key, label in STAGES.items()),
              default="all", optional=True),
        Field("page", "頁", "int", default=1, optional=True, min_value=1, max_value=100_000),
    )),
    Action("decide", "裁可", decide, (
        NUMBER, Field("result", "結果", "select", options=DECISIONS), Field("reason", "裁可理由", max_length=200),
    ), owner_only=True, confirm=True),
    Action("withdraw", "取下げ", withdraw, (NUMBER,), confirm=True),
)
