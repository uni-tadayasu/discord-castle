"""Discord幕府の辞令交付、任免記録と公式ロール同期。"""
import discord
from discord import app_commands

from bakufu.db import GameError
from bakufu.roles import CATEGORIES, CATEGORY_OF, SHOGUN, SINGLE_SEATS


def register(client):
    async def suggest(interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{group}　{title}", value=title)
                for title, group in CATEGORY_OF.items() if current in title or current in group][:25]

    async def suggest_dismiss(interaction: discord.Interaction, current: str):
        target = getattr(interaction.namespace, "対象", None)
        if not getattr(target, "id", None):
            return await suggest(interaction, current)
        return [app_commands.Choice(name=f"{CATEGORY_OF[t]}　{t}", value=t)
                for t in client.role_service.titles(target.id) if current in t or current in CATEGORY_OF[t]][:25]

    @client.tree.command(name="任命", description="将軍が藩士の家格・位階・太政官・幕府役職を任命する")
    @app_commands.rename(target="対象", title="役職")
    @app_commands.describe(title="役職名または分類を入力。各分類につき一つまで兼任できます")
    @app_commands.autocomplete(title=suggest)
    async def appoint(interaction: discord.Interaction, target: discord.Member, title: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await client.role_service.appoint(interaction.guild, interaction.user.id, target, title)
        await interaction.followup.send(
            f"<@{target.id}> を **{title}** に任命し、公式ロールに反映しました。",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    @client.tree.command(name="解任", description="将軍が指定した藩士の任官を解き、対応する公式ロールを外す")
    @app_commands.rename(target="対象", title="役職")
    @app_commands.autocomplete(title=suggest_dismiss)
    async def dismiss(interaction: discord.Interaction, target: discord.Member, title: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await client.role_service.dismiss(interaction.guild, interaction.user.id, target, title)
        await interaction.followup.send(
            f"<@{target.id}> を **{title}** から解任しました。",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    @client.tree.command(name="役職一覧", description="家格・位階・官職と、一名制の現職者を表示する")
    async def offices(interaction: discord.Interaction):
        card = discord.Embed(title="ディスコード城　役職帳", color=0x74512D)
        card.description = f"**{SHOGUN}**　<@{interaction.guild.owner_id}>\n家格・幕府・太政官・位階を一つずつ兼任できます。"
        with client.db.read() as conn:
            occupants = {r[0]: r[1] for r in conn.execute("SELECT title,user_id FROM offices")
                         if r[0] in SINGLE_SEATS}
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
        await interaction.response.send_message(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @client.tree.command(name="任免記録", description="幕府の辞令と将軍継承の記録を新しい順に十二件読む")
    async def records(interaction: discord.Interaction):
        card = discord.Embed(title="幕府任免録", color=0x74512D)
        lines = []
        for record in client.role_service.history():
            lines.append(f"<t:{record['ts']}:d>　{record['action']}　**{record['title']}**　<@{record['user_id']}>")
        card.description = "\n".join(lines) or "任免の記録はまだありません。"
        await interaction.response.send_message(embed=card, allowed_mentions=discord.AllowedMentions.none())

    @client.tree.command(name="役職同期", description="自分の所属藩と幕府の公式ロールを台帳と合わせる。将軍は他の藩士も指定可能")
    @app_commands.rename(target="対象")
    async def resync(interaction: discord.Interaction, target: discord.Member | None = None):
        member = target or interaction.user
        if member.id != interaction.user.id and interaction.user.id != interaction.guild.owner_id:
            raise GameError("他の藩士を指定できるのは将軍だけです。")
        if member.bot:
            raise GameError("藩士を指定してください。")
        await interaction.response.defer(ephemeral=True, thinking=True)
        await client.role_service.sync_member(member)
        await interaction.followup.send("所属藩と役職を公式ロールに反映しました。", ephemeral=True)

    @client.tree.command(name="空席整理", description="将軍が退会済みの藩士のDiscordユーザーIDを指定して役職を空席に戻す")
    @app_commands.rename(member_id="ユーザーid")
    async def clear_absent(interaction: discord.Interaction, member_id: str):
        if not member_id.isascii() or not member_id.isdigit() or len(member_id) > 19:
            raise GameError("DiscordのユーザーIDを数字で入力してください。")
        user_id = int(member_id)
        if not 0 < user_id < 2**63:
            raise GameError("有効なDiscordユーザーIDを指定してください。")
        await interaction.response.defer(ephemeral=True, thinking=True)
        await client.role_service.release_absent(interaction.guild, interaction.user.id, user_id)
        await interaction.followup.send("退会を確認し、その藩士の役職を空席に戻しました。", ephemeral=True)
