from functools import total_ordering
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import discord

from bakufu.db import Database, GameError
from bakufu.roles import SHOGUN, RoleService, install, queue_member_sync


@total_ordering
class FakeRole:
    def __init__(self, role_id, name, position=1):
        self.id = role_id
        self.name = name
        self.position = position
        self.permissions = discord.Permissions.none()
        self.managed = False
        self.hoist = False
        self.mentionable = False

    def __lt__(self, other):
        return (self.position, self.id) < (other.position, other.id)

    def is_default(self):
        return self.position == 0

    async def edit(self, *, hoist, mentionable, reason):
        self.hoist = hoist
        self.mentionable = mentionable


class FakeMember:
    def __init__(self, guild, user_id, bot=False):
        self.guild = guild
        self.id = user_id
        self.bot = bot
        self.roles = [guild.default_role]
        self.fail_next_add = False

    @property
    def top_role(self):
        return max(self.roles)

    async def add_roles(self, *roles, **kwargs):
        if self.fail_next_add:
            self.fail_next_add = False
            response = SimpleNamespace(status=503, reason="Unavailable")
            raise discord.HTTPException(response, "simulated outage")
        self.roles.extend(role for role in roles if role not in self.roles)

    async def remove_roles(self, *roles, **kwargs):
        self.roles = [role for role in self.roles if role not in roles]


class FakeGuild:
    def __init__(self):
        self.id = 100
        self.owner_id = 101
        self.default_role = FakeRole(self.id, "@everyone", position=0)
        self.roles = [self.default_role]
        self.channels = []
        self.me = FakeMember(self, 999, bot=True)
        self.me.roles.append(FakeRole(1000, "bakufu bot", position=100))
        self.me.guild_permissions = discord.Permissions(manage_roles=True)
        self.members_by_id = {
            user_id: FakeMember(self, user_id) for user_id in (101, 102, 103)
        }

    async def fetch_member(self, user_id):
        return self.members_by_id[user_id]

    def get_role(self, role_id):
        return next((role for role in self.roles if role.id == role_id), None)

    async def fetch_roles(self):
        return list(self.roles)

    async def create_role(self, *, name, permissions, hoist=False, mentionable=False, **kwargs):
        role = FakeRole(2000 + len(self.roles), name)
        role.permissions = permissions
        role.hoist = hoist
        role.mentionable = mentionable
        self.roles.append(role)
        return role


class GovernanceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.guild = FakeGuild()
        self.db = Database(Path(temp_dir.name) / "bakufu.db")
        self.db.initialize(self.guild.id)
        install(self.db)
        self.owner, self.first, self.second = self.guild.members_by_id.values()
        with self.db.transaction() as connection:
            connection.executemany(
                "INSERT INTO players(user_id, han, joined_at) VALUES (?, ?, ?)",
                [(101, "水戸藩", 1), (102, "尾張藩", 1), (103, "紀州藩", 1)],
            )
        self.service = RoleService(self.db, guild_id=self.guild.id)

    async def test_owner_id_authorizes_even_when_another_member_wears_shogun(self):
        badge = FakeRole(7000, SHOGUN)
        self.first.roles.append(badge)
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.first.id, self.second, "老中")
        self.assertFalse(self.service.titles(self.second.id))
        await self.service.appoint(self.guild, self.owner.id, self.second, "老中")
        with self.assertRaises(GameError):
            await self.service.dismiss(self.guild, self.first.id, self.second, "老中")
        self.assertIn("老中", self.service.titles(self.second.id))

    async def test_only_one_holder_per_gosanke_seat_and_one_class_per_member(self):
        seat = "御三家・尾張徳川家"
        await self.service.appoint(self.guild, self.owner.id, self.first, seat)
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.owner.id, self.second, seat)
        await self.service.appoint(self.guild, self.owner.id, self.first, "譜代大名")
        self.assertNotIn(seat, self.service.titles(self.first.id))
        self.assertNotIn(seat, [role.name for role in self.first.roles])
        await self.service.appoint(self.guild, self.owner.id, self.second, seat)
        self.assertIn(seat, self.service.titles(self.second.id))

    async def test_existing_roles_with_the_same_name_are_never_reused_or_removed(self):
        existing = await self.guild.create_role(
            name="老中", permissions=discord.Permissions(administrator=True)
        )
        self.first.roles.append(existing)
        await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        managed = [r for r in self.first.roles if r.name == "老中" and r.id != existing.id]
        self.assertEqual(len(managed), 1)
        self.assertEqual(managed[0].permissions.value, 0)
        await self.service.dismiss(self.guild, self.owner.id, self.first, "老中")
        self.assertIn(existing, self.first.roles)
        self.assertNotIn(managed[0], self.first.roles)

    async def test_new_shogun_title_and_han_roles_are_hoisted_and_mentionable(self):
        await self.service.reconcile_owner(self.guild)
        await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        created = [r for r in self.guild.roles if r != self.guild.default_role]
        self.assertEqual({r.name for r in created}, {SHOGUN, "老中", "水戸藩", "尾張藩"})
        self.assertTrue(all(r.hoist and r.mentionable for r in created))

    async def test_idle_retry_repairs_registered_roles_including_vacant_offices(self):
        await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        await self.service.dismiss(self.guild, self.owner.id, self.first, "老中")
        vacant = next(r for r in self.guild.roles if r.name == "老中")
        held = next(r for r in self.first.roles if r.name == "尾張藩")
        unrelated = await self.guild.create_role(name=vacant.name, permissions=discord.Permissions.none())
        vacant.hoist = False
        held.mentionable = False
        restarted = RoleService(self.db, guild_id=self.guild.id)
        with patch.object(vacant, "edit", wraps=vacant.edit) as vacant_edit, \
             patch.object(held, "edit", wraps=held.edit) as held_edit, \
             patch.object(self.guild, "fetch_member") as fetch_member:
            await restarted.retry(self.guild)
            await restarted.retry(self.guild)
        for role in (vacant, held):
            self.assertTrue(role.hoist and role.mentionable)
        vacant_edit.assert_awaited_once()
        held_edit.assert_awaited_once()
        fetch_member.assert_not_awaited()
        self.assertFalse(unrelated.hoist)
        self.assertFalse(unrelated.mentionable)

    async def test_failed_role_settings_retry_leaves_other_roles_updatable(self):
        await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        elder = next(r for r in self.first.roles if r.name == "老中")
        han = next(r for r in self.first.roles if r.name == "尾張藩")
        elder.mentionable = False
        han.hoist = False
        outage = discord.HTTPException(SimpleNamespace(status=503, reason="Unavailable"), "simulated outage")
        with patch.object(elder, "edit", side_effect=outage), self.assertLogs("bakufu.roles", level="WARNING"):
            await self.service.retry(self.guild)
        self.assertFalse(elder.mentionable)
        self.assertTrue(han.hoist)
        await self.service.retry(self.guild)
        self.assertTrue(elder.mentionable)

    async def test_changed_role_permissions_block_new_grants_until_repaired(self):
        await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        role = next(r for r in self.first.roles if r.name == "老中")
        role.permissions = discord.Permissions(administrator=True)
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.owner.id, self.second, "老中")
        self.assertNotIn(role, self.second.roles)
        role.permissions = discord.Permissions.none()
        await self.service.retry(self.guild)
        self.assertIn(role, self.second.roles)

    async def test_other_server_and_manual_shogun_appointment_are_rejected(self):
        foreign_guild = FakeGuild()
        foreign_guild.id = self.guild.id + 1
        with self.assertRaises(GameError):
            await self.service.sync_member(foreign_guild.members_by_id[102])
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.owner.id, self.first, SHOGUN)
        self.assertFalse(self.service.titles(self.first.id))

    async def test_failed_write_is_reconciled_from_persistent_desired_state(self):
        self.first.fail_next_add = True
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.owner.id, self.first, "老中")
        self.assertIn("老中", self.service.titles(self.first.id))
        recovered = RoleService(self.db)
        await recovered.retry(self.guild, limit=20)
        self.assertIn("老中", [role.name for role in self.first.roles])

    async def test_han_transfer_during_discord_write_survives_restart(self):
        add_roles = self.first.add_roles

        async def transfer_in_flight(*roles, **kwargs):
            with self.db.transaction() as connection:
                connection.execute("UPDATE players SET han=? WHERE user_id=?",
                                   ("松江藩", self.first.id))
                queue_member_sync(connection, self.first.id)
            await add_roles(*roles, **kwargs)

        with patch.object(self.first, "add_roles", side_effect=transfer_in_flight):
            await self.service.sync_member(self.first)
        recovered = RoleService(self.db)
        await recovered.retry(self.guild)
        names = [role.name for role in self.first.roles]
        self.assertIn("松江藩", names)
        self.assertNotIn("尾張藩", names)

    async def test_ownership_transfer_moves_shogun_and_revokes_previous_authority(self):
        await self.service.reconcile_owner(self.guild)
        self.assertIn(SHOGUN, [r.name for r in self.owner.roles])
        self.guild.owner_id = self.second.id
        await RoleService(self.db).reconcile_owner(self.guild)
        self.assertNotIn(SHOGUN, [r.name for r in self.owner.roles])
        self.assertIn(SHOGUN, [r.name for r in self.second.roles])
        with self.assertRaises(GameError):
            await self.service.appoint(self.guild, self.owner.id, self.first, "老中")

    async def test_periodic_audit_repairs_owner_and_resumes_its_player_rotation(self):
        await self.service.reconcile_owner(self.guild)
        await self.service.appoint(self.guild, self.owner.id, self.second, "老中")
        shogun = next(role for role in self.owner.roles if role.name == SHOGUN)
        elder = next(role for role in self.second.roles if role.name == "老中")
        self.owner.roles.remove(shogun)
        self.second.roles.remove(elder)

        with patch("bakufu.roles.time.time", return_value=1000):
            await self.service.audit(self.guild, limit=1)
        self.assertIn(shogun, self.owner.roles)
        self.assertNotIn(elder, self.second.roles)
        recovered = RoleService(self.db)
        with patch("bakufu.roles.time.time", return_value=1001):
            await recovered.audit(self.guild, limit=1)
        self.assertNotIn(elder, self.second.roles)
        with patch("bakufu.roles.time.time", return_value=1301):
            await recovered.audit(self.guild, limit=1)
        self.assertIn(elder, self.second.roles)
