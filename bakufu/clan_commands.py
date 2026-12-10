import asyncio

import discord
from discord import app_commands

from . import clans
from .db import GameError


def register(client):
    group = app_commands.Group(name="藩", description="全国から所属する藩を選び、藩士名簿を開く")

    async def suggest_han(interaction: discord.Interaction, current: str):
        return [
            app_commands.Choice(name=f"{han.name}（{han.region}・{han.kana}）", value=han.name)
            for han in clans.matching_han(current)[:25]
        ]

    @group.command(name="一覧", description="全国の収録藩を地域別に見る")
    @app_commands.describe(region="絞り込む地域。省略すると全国を表示します")
    @app_commands.rename(region="地域")
    @app_commands.choices(region=[app_commands.Choice(name=r, value=r) for r in clans.REGIONS])
    async def list_han(interaction: discord.Interaction, region: str | None = None):
        regions = (region,) if region else clans.REGIONS
        embed = discord.Embed(title="全国藩帳", color=0x375A72)
        for name in regions:
            names = [han.name for han in clans.CATALOG.values() if han.region == name]
            embed.add_field(name=f"{name}（{len(names)}藩）", value="・".join(names), inline=False)
        embed.description = "気になる藩は /藩 名簿 で確認できます。初めて仕官する方は /藩 所属 からどうぞ。"
        if "沖縄" in regions:
            embed.set_footer(text="琉球藩は明治5年（1872年）設置。時代を越えた参加枠として収録しています。")
        await interaction.response.send_message(embed=embed)

    @group.command(name="所属", description="初めて仕官する藩を選ぶ。次の転藩は7日後から")
    @app_commands.rename(han_name="藩名")
    @app_commands.describe(han_name="藩名か読みを入力して候補を選びます")
    @app_commands.autocomplete(han_name=suggest_han)
    async def join(interaction: discord.Interaction, han_name: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        han = await asyncio.to_thread(clans.enroll, client.db, interaction.user.id, han_name)
        warning = await client.sync_player(interaction.user)
        message = f"**{han.name}**に仕官しました。/藩 藩籍 で所属を確認できます。"
        if warning:
            message += f"\n{warning}"
        await interaction.followup.send(message, ephemeral=True)

    @group.command(name="転藩", description="現在の藩に所属して7日経ったら、仕官先を変更する")
    @app_commands.rename(han_name="転藩先")
    @app_commands.describe(han_name="新しく仕官する藩")
    @app_commands.autocomplete(han_name=suggest_han)
    async def move(interaction: discord.Interaction, han_name: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        old_name, han = await asyncio.to_thread(clans.transfer, client.db, interaction.user.id, han_name)
        warning = await client.sync_player(interaction.user)
        message = f"**{old_name}**から**{han.name}**に転藩しました。"
        if warning:
            message += f"\n{warning}"
        await interaction.followup.send(message, ephemeral=True)

    @group.command(name="藩籍", description="自分や指定した藩士の所属・官職・位階を見る")
    @app_commands.describe(member="省略すると自分の藩籍を表示します")
    @app_commands.rename(member="藩士")
    async def profile(interaction: discord.Interaction, member: discord.Member | None = None):
        await interaction.response.defer(thinking=True)
        target = member or interaction.user
        row = await asyncio.to_thread(clans.enrollment, client.db, target.id)
        official = list(await asyncio.to_thread(client.role_service.titles, target.id))
        if target.id == interaction.guild.owner_id:
            official.insert(0, "征夷大将軍")
        embed = discord.Embed(title=f"{target.display_name}の藩籍", color=0x375A72)
        if row:
            embed.add_field(name="所属藩", value=row["han"])
            embed.add_field(name="この藩への仕官日", value=f"<t:{row['joined_at']}:D>")
            if target.id == interaction.user.id:
                next_move = row["joined_at"] + clans.TRANSFER_INTERVAL
                embed.add_field(name="転藩解禁", value=f"<t:{next_move}:F>", inline=False)
        else:
            embed.add_field(name="所属藩", value="未所属（/藩 所属 で仕官）")
        embed.add_field(name="家格・位階・官職", value=" ／ ".join(official) or "任官なし", inline=False)
        await interaction.followup.send(embed=embed)

    @group.command(name="名簿", description="自藩または指定した藩の藩士数・名簿を見る")
    @app_commands.describe(han_name="省略すると自分の所属藩", page="名簿のページ番号")
    @app_commands.rename(han_name="藩名", page="ページ")
    @app_commands.autocomplete(han_name=suggest_han)
    async def show_roster(
        interaction: discord.Interaction, han_name: str | None = None, page: app_commands.Range[int, 1] = 1
    ):
        await interaction.response.defer(thinking=True)
        if han_name is None:
            record = await asyncio.to_thread(clans.enrollment, client.db, interaction.user.id)
            if not record:
                raise GameError("藩名を選択してください。/藩 所属 で仕官すると自藩の名簿を開けます。")
            han_name = record["han"]
        han, total, pages, members = await asyncio.to_thread(clans.roster, client.db, han_name, page)
        text = "\n".join(f"<@{row['user_id']}>　仕官 <t:{row['joined_at']}:d>" for row in members)
        embed = discord.Embed(
            title=f"{han.name}の藩士名簿", description=text or "この藩の最初の藩士を募集中です。", color=0x375A72
        )
        embed.set_footer(text=f"{han.region}　｜　登録藩士 {total}人　｜　{page} / {pages} ページ")
        await interaction.followup.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    client.tree.add_command(group)
