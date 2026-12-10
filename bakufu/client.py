"""Discord gateway entry points for the configured castle."""
import logging

import discord
from discord import app_commands
from discord.ext import tasks

from . import channels, council, economy, panel, roles
from .panel_catalog import SECTIONS
from .db import Database, GameError

log = logging.getLogger(__name__)


class CastleTree(app_commands.CommandTree):
    async def interaction_check(self, interaction):
        if interaction.guild_id == self.client.guild_id and interaction.guild and not interaction.user.bot:
            return True
        if interaction.type == discord.InteractionType.autocomplete:
            await interaction.response.autocomplete([])
        else:
            await interaction.response.send_message("このコマンドは「Discord幕府」の参加者専用です。", ephemeral=True)
        return False

    async def on_error(self, interaction, error):
        cause = getattr(error, "original", error)
        if isinstance(cause, GameError):
            message = str(cause)
        elif isinstance(cause, discord.Forbidden):
            message = "Discordから権限不足と応答がありました。チャンネル権限とBotのロール位置をご確認ください。"
        else:
            log.error("コマンド失敗 %s", getattr(interaction.command, "qualified_name", "?"), exc_info=cause)
            message = "操作を完了できませんでした。台帳で現在の状態を確認してください。"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


def open_castle(path, guild_id):
    db = Database(path)
    db.initialize(guild_id)
    roles.install(db)
    economy.install(db)
    council.install(db)
    channels.install(db)
    return db


class BakufuClient(discord.Client):
    def __init__(self, db, guild_id):
        intents = discord.Intents.none()
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none(),
                         activity=discord.Game(name="ディスコード城 ｜ /b"))
        self.guild_id = guild_id
        self.db = db
        self.role_service = roles.RoleService(db, guild_id)
        self.channel_service = channels.ChannelService(db, guild_id)
        self._channel_status = None
        self.tree = CastleTree(self, fallback_to_global=False)
        target = discord.Object(id=guild_id)
        self.tree.add_command(self.panel_command("b", "ディスコード城の大手門"), guild=target)
        for key, (title, _) in SECTIONS.items():
            self.tree.add_command(self.panel_command(key, title), guild=target)
        self.commands_synced = False
        self._repair_owner = True
        self._reported_absence = False

    async def setup_hook(self):
        self.upkeep.start()
        self.maintain_channels.start()

    async def on_ready(self):
        self._repair_owner = True
        log.info("Gateway接続完了 bot=%s サーバーID=%s", self.user.id, self.guild_id)

    async def on_guild_remove(self, guild):
        if guild.id == self.guild_id:
            self.commands_synced = False
            self._repair_owner = True

    async def on_guild_update(self, before, after):
        if after.id == self.guild_id and before.owner_id != after.owner_id:
            await self.role_service.reconcile_owner(after)

    async def sync_player(self, member):
        try:
            await self.role_service.sync_member(member)
        except (GameError, discord.HTTPException):
            log.warning("所属ロールの反映待ち user=%s", member.id)
            return "藩籍を保存しました。所属ロールは自動で再試行します。役職の「役職同期」でも反映を確認できます。"
        return None

    @tasks.loop(seconds=60)
    async def upkeep(self):
        guild = self.get_guild(self.guild_id)
        if guild is None:
            if not self._reported_absence:
                log.warning("対象サーバーが見つかりません。Discordへの招待と DISCORD_GUILD_ID を確認してください。")
                self._reported_absence = True
            return
        self._reported_absence = False
        if guild.unavailable:
            return
        try:
            if not self.commands_synced:
                registered = await self.tree.sync(guild=guild)
                self.commands_synced = True
                log.info("幕府の専用コマンドを登録しました（トップレベル %d 件）", len(registered))
            await self.role_service.reconcile_owner(guild, force=self._repair_owner)
            self._repair_owner = False
            await self.role_service.retry(guild)
            await self.role_service.audit(guild)
        except (discord.HTTPException, GameError) as error:
            log.warning("幕府の定期同期を次回再試行します: %s", error)
        except Exception:
            log.exception("幕府の定期同期に失敗しました。次回再試行します。")

    @tasks.loop(seconds=60)
    async def maintain_channels(self):
        guild = self.get_guild(self.guild_id)
        if guild is None or guild.unavailable:
            return
        try:
            created = await self.channel_service.reconcile(guild)
        except (GameError, discord.HTTPException) as error:
            message = str(error)
            if self._channel_status != message:
                log.warning("城内チャンネルの整備は再試行します。%s", message)
            self._channel_status = message
        except Exception:
            log.exception("城内チャンネル整備でエラーが発生しました。")
            self._channel_status = None
        else:
            if self._channel_status != "ready" or created:
                log.info("城内チャンネルの整備完了（今回の新設 %d 件）", created)
            self._channel_status = "ready"

    @maintain_channels.before_loop
    @upkeep.before_loop
    async def wait_for_castle(self):
        await self.wait_until_ready()

    async def close(self):
        self.maintain_channels.cancel()
        self.upkeep.cancel()
        await super().close()

    def panel_command(self, key, title):
        async def open_section(interaction: discord.Interaction):
            await panel.open_panel(self, interaction, section=key)

        return app_commands.Command(name=key, description=f"{title}を操作パネルで開く", callback=open_section)
