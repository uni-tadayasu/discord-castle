import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import discord

from bakufu import channels, clans, roles
from bakufu.db import Database, GameError


class FakeGuild:
    def __init__(self, guild_id):
        self.id = guild_id
        self.me = SimpleNamespace(guild_permissions=discord.Permissions(manage_channels=True))
        self.channels = []
        self.next_id = 1000

    async def fetch_channels(self):
        return list(self.channels)

    def add(self, name, kind, category=None, topic=None):
        channel = SimpleNamespace(id=self.next_id, name=name, type=kind, topic=topic,
                                  category_id=category.id if category else None)
        self.next_id += 1
        self.channels.append(channel)
        return channel

    async def create_category(self, *, name):
        return self.add(name, discord.ChannelType.category)

    async def create_text_channel(self, *, name, category, topic):
        # Omitting permission overwrites is what makes new channels inherit from the category.
        return self.add(name, discord.ChannelType.text, category, topic)


class ChannelTests(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "bakufu.sqlite3"
        self.guild = FakeGuild(100)
        self.db = Database(self.path)
        self.db.initialize(self.guild.id)
        roles.install(self.db)
        channels.install(self.db)
        self.service = channels.ChannelService(self.db, self.guild.id)

    def restart(self):
        reopened = Database(self.path)
        reopened.initialize(self.guild.id)
        channels.install(reopened)
        return channels.ChannelService(reopened, self.guild.id)

    def channel(self, name):
        found = [ch for ch in self.guild.channels if ch.name == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    async def test_empty_castle_has_two_categories_and_six_shortcut_topics(self):
        self.assertEqual(await self.service.reconcile(self.guild), 8)
        expected = {
            "ディスコード城": {"大手門": "/b", "御触書": "/d", "役職帳": "/r"},
            "幕府政庁": {"藩籍所": "/h", "勘定所": "/e", "評定所": "/c"},
        }
        for category_name, shortcuts in expected.items():
            category = self.channel(category_name)
            self.assertEqual(category.type, discord.ChannelType.category)
            for name, shortcut in shortcuts.items():
                with self.subTest(name=name):
                    room = self.channel(name)
                    self.assertEqual(room.type, discord.ChannelType.text)
                    self.assertEqual(room.category_id, category.id)
                    self.assertIn(shortcut, room.topic)
        with patch.object(self.guild, "fetch_channels") as fetch:
            self.assertEqual(await self.restart().reconcile(self.guild), 0)
            fetch.assert_not_awaited()
        self.assertEqual(len(self.guild.channels), 8)

    async def test_residences_follow_enrollments_and_preserve_vacated_rooms(self):
        clans.enroll(self.db, 1, "尾張", now=0)
        clans.enroll(self.db, 2, "尾張", now=0)
        clans.enroll(self.db, 3, "岡崎", now=0)
        self.assertEqual(await self.service.reconcile(self.guild), 11)
        tokai = self.channel("藩邸・東海")
        owari = self.channel("尾張藩屋敷")
        self.assertEqual(owari.category_id, tokai.id)
        self.assertEqual(self.channel("岡崎藩屋敷").category_id, tokai.id)
        for member_id in (1, 2):
            clans.transfer(self.db, member_id, "水戸", now=clans.TRANSFER_INTERVAL)
        self.assertEqual(await self.restart().reconcile(self.guild), 2)
        self.assertEqual(self.channel("水戸藩屋敷").category_id, self.channel("藩邸・関東").id)
        self.assertIs(self.channel("尾張藩屋敷"), owari)
        clans.enroll(self.db, 4, "尾張")
        self.assertEqual(await self.service.reconcile(self.guild), 0)

    async def test_reuses_exact_siblings_and_preserves_admin_changes_after_restart(self):
        castle = self.guild.add("ディスコード城", discord.ChannelType.category)
        gate = self.guild.add("大手門", discord.ChannelType.text, castle, "管理者の案内")
        elsewhere = self.guild.add("雑談", discord.ChannelType.category)
        homonym = self.guild.add("役職帳", discord.ChannelType.text, elsewhere, "別の記録")
        voice = self.guild.add("御触書", discord.ChannelType.voice, castle)
        self.assertEqual(await self.service.reconcile(self.guild), 6)
        new_text = [ch for ch in self.guild.channels if ch.category_id == castle.id
                    and ch.type == discord.ChannelType.text]
        self.assertEqual({ch.name for ch in new_text}, {"大手門", "役職帳", "御触書"})
        castle.name = "城郭"
        gate.name = "登城口"
        gate.category_id = elsewhere.id
        self.assertEqual(await self.restart().reconcile(self.guild), 0)
        self.assertEqual((gate.name, gate.category_id, gate.topic), ("登城口", elsewhere.id, "管理者の案内"))
        self.assertEqual((homonym.category_id, homonym.topic), (elsewhere.id, "別の記録"))
        self.assertIn(voice, self.guild.channels)
        self.assertEqual(len(self.guild.channels), 11)

    async def test_only_configured_guild_is_provisioned(self):
        foreign = FakeGuild(self.guild.id + 1)
        with patch.object(foreign, "fetch_channels") as fetch, self.assertRaises(GameError):
            await self.service.reconcile(foreign)
        fetch.assert_not_awaited()
        self.assertEqual(foreign.channels, [])
        self.assertEqual(await self.service.reconcile(self.guild), 8)

    async def test_ambiguous_existing_room_can_be_resolved_by_renaming_one(self):
        castle = self.guild.add("ディスコード城", discord.ChannelType.category)
        gate = self.guild.add("大手門", discord.ChannelType.text, castle, "入口")
        extra = self.guild.add("大手門", discord.ChannelType.text, castle, "会議録")
        with self.assertRaisesRegex(GameError, "同名"):
            await self.service.reconcile(self.guild)
        self.assertEqual({ch.id for ch in self.guild.channels if ch.name == "大手門"},
                         {gate.id, extra.id})
        extra.name = "旧大手門"
        await self.restart().reconcile(self.guild)
        self.assertIs(self.channel("大手門"), gate)
        self.assertIs(self.channel("旧大手門"), extra)
        self.assertEqual(len(self.guild.channels), 9)

    async def test_permission_recovery_includes_already_enrolled_han(self):
        self.guild.me.guild_permissions.manage_channels = False
        clans.enroll(self.db, 1, "加賀")
        with self.assertRaisesRegex(GameError, "チャンネルの管理"):
            await self.service.reconcile(self.guild)
        self.assertEqual(self.guild.channels, [])
        self.guild.me.guild_permissions.manage_channels = True
        self.assertEqual(await self.restart().reconcile(self.guild), 10)
        self.assertEqual(self.channel("加賀藩屋敷").category_id, self.channel("藩邸・北陸・甲信越").id)

    async def test_recovers_create_with_lost_response_without_duplicate(self):
        create = self.guild.create_text_channel

        async def lost_response(**kwargs):
            await create(**kwargs)
            raise discord.HTTPException(SimpleNamespace(status=503, reason="Unavailable"), "lost response")

        with patch.object(self.guild, "create_text_channel", side_effect=lost_response), \
             self.assertRaises(discord.HTTPException):
            await self.service.reconcile(self.guild)
        self.assertEqual(len(self.guild.channels), 2)
        committed = list(self.guild.channels)
        self.assertEqual(await self.restart().reconcile(self.guild), 6)
        for channel in committed:
            self.assertIs(self.channel(channel.name), channel)
        self.assertEqual(len(self.guild.channels), 8)

    async def test_replaces_only_a_missing_managed_room(self):
        await self.service.reconcile(self.guild)
        old_room = self.channel("評定所")
        self.guild.channels.remove(old_room)
        remaining_ids = {ch.id for ch in self.guild.channels}
        self.assertEqual(await self.restart().reconcile(self.guild), 1)
        new_room = self.channel("評定所")
        self.assertNotEqual(old_room.id, new_room.id)
        self.assertEqual(new_room.category_id, self.channel("幕府政庁").id)
        self.assertEqual({ch.id for ch in self.guild.channels}, remaining_ids | {new_room.id})

    async def test_concurrent_passes_share_the_first_created_layout(self):
        create = self.guild.create_category

        async def delayed_create(**kwargs):
            await asyncio.sleep(0)
            return await create(**kwargs)

        with patch.object(self.guild, "create_category", side_effect=delayed_create):
            counts = await asyncio.gather(self.service.reconcile(self.guild), self.service.reconcile(self.guild))
        self.assertEqual(sorted(counts), [0, 8])
        self.assertEqual(len(self.guild.channels), 8)
