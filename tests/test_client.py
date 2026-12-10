import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from bakufu.__main__ import load_settings
from bakufu.client import BakufuClient, open_castle
from bakufu.db import GameError


class CastleStartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "bakufu.sqlite3"
        self.guild_id = 123456789012345678
        self.client = BakufuClient(open_castle(self.path, self.guild_id), self.guild_id)
        self.guild = SimpleNamespace(id=self.guild_id, unavailable=False)

    def test_data_is_bound_to_one_guild_on_restart(self):
        open_castle(self.path, self.guild_id)
        with self.assertRaises(GameError):
            open_castle(self.path, self.guild_id + 1)
        with self.client.db.read() as conn:
            self.assertEqual(conn.execute("SELECT value FROM metadata WHERE key='guild_id'").fetchone()[0],
                             str(self.guild_id))

    def test_discord_schema_contains_only_target_guild_commands(self):
        self.assertEqual(self.client.tree.get_commands(), [])
        self.assertEqual(self.client.tree.get_commands(guild=discord.Object(id=self.guild_id+1)), [])
        commands = self.client.tree.get_commands(guild=self.guild)
        payload = [command.to_dict(self.client.tree) for command in commands]
        self.assertEqual({item["name"] for item in payload}, set("bhecrd"))
        self.assertTrue(all(not item.get("options") for item in payload))
        from bakufu.panel_catalog import SECTIONS
        self.assertEqual(sum(len(actions) for _, actions in SECTIONS.values()), 27)
        self.assertFalse(self.client.intents.members)
        self.assertFalse(self.client.intents.message_content)

    async def test_each_initial_opens_its_own_section(self):
        interaction = object()
        with patch("bakufu.client.panel.open_panel", new_callable=AsyncMock) as opened:
            for key in "bhecrd":
                await self.client.tree.get_command(key, guild=self.guild).callback(interaction)
                opened.assert_awaited_with(self.client, interaction, section=key)

    async def test_upkeep_registers_and_recovers_then_keeps_commands(self):
        with patch.object(self.client, "get_guild", return_value=self.guild), \
             patch.object(self.client.tree, "sync", AsyncMock(return_value=[])) as sync, \
             patch.object(self.client.role_service, "reconcile_owner", AsyncMock()) as owner, \
             patch.object(self.client.role_service, "retry", AsyncMock()) as retry, \
             patch.object(self.client.role_service, "audit", AsyncMock()):
            await self.client.upkeep()
            await self.client.upkeep()
        sync.assert_awaited_once_with(guild=self.guild)
        self.assertEqual([item.kwargs["force"] for item in owner.await_args_list], [True, False])
        self.assertEqual(retry.await_count, 2)

    async def test_channel_maintenance_recovers_after_permission_is_granted(self):
        results = [GameError("チャンネルの管理が必要です。"), 8]
        with patch.object(self.client, "get_guild", return_value=self.guild), \
             patch.object(self.client.channel_service, "reconcile", AsyncMock(side_effect=results)) as sync:
            with self.assertLogs("bakufu.client", level="WARNING"):
                await self.client.maintain_channels()
            with self.assertLogs("bakufu.client", level="INFO"):
                await self.client.maintain_channels()
        self.assertEqual(sync.await_count, 2)
        self.assertEqual(self.client._channel_status, "ready")

    async def test_rejects_interactions_from_dms_other_guilds_and_bots(self):
        def request(guild_id, bot=False):
            return SimpleNamespace(guild_id=guild_id, guild=self.guild if guild_id else None,
                                   user=SimpleNamespace(bot=bot), type=discord.InteractionType.application_command,
                                   response=SimpleNamespace(send_message=AsyncMock(), autocomplete=AsyncMock()))
        for interaction in (request(None), request(self.guild_id+1), request(self.guild_id, True)):
            self.assertFalse(await self.client.tree.interaction_check(interaction))
            interaction.response.send_message.assert_awaited_once()
        self.assertTrue(await self.client.tree.interaction_check(request(self.guild_id)))

    def test_validate_host_settings_without_echoing_token(self):
        with self.assertRaises(GameError):
            load_settings({"DISCORD_GUILD_ID": str(self.guild_id)})
        with self.assertRaises(GameError):
            load_settings({"DISCORD_TOKEN": "example", "DISCORD_GUILD_ID": "Discord幕府"})
        self.assertEqual(load_settings({"DISCORD_TOKEN": "example", "DISCORD_GUILD_ID": str(self.guild_id)})[1],
                         self.guild_id)
