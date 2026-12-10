import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from bakufu.db import GameError
from bakufu.panel import SECTIONS, open_panel
from bakufu.panel_types import Action, Field


class PanelUITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.guild = SimpleNamespace(id=123, owner_id=7)
        self.client = SimpleNamespace(guild_id=self.guild.id)
        self.user = SimpleNamespace(id=7, bot=False)
        self.message = {}
        self.created = 0

    def interaction(self, guild=None, user=None):
        guild = guild or self.guild
        response = Mock()
        response.is_done.return_value = False

        async def send(**payload):
            self.assertFalse(response.is_done())
            self.created += 1
            self.assertTrue(payload["ephemeral"])
            response.is_done.return_value = True
            self.message.update(payload)

        async def edit(**payload):
            self.assertFalse(response.is_done())
            response.is_done.return_value = True
            self.message.update(payload)

        async def defer(*, ephemeral=False, thinking=False):
            if thinking:
                self.assertTrue(ephemeral)
                self.created += 1
            self.assertFalse(response.is_done())
            response.is_done.return_value = True

        async def send_modal(modal):
            await defer()

        response.send_message = AsyncMock(side_effect=send)
        response.edit_message = AsyncMock(side_effect=edit)
        response.defer = AsyncMock(side_effect=defer)
        response.send_modal = AsyncMock(side_effect=send_modal)
        return SimpleNamespace(user=user or self.user, guild=guild, guild_id=guild.id, response=response,
                               edit_original_response=AsyncMock(side_effect=lambda **kwargs: self.message.update(kwargs)))

    def use_actions(self, *actions):
        replacement = {"h": ("藩", tuple(actions))}
        mock = patch.dict(SECTIONS, replacement)
        mock.start()
        self.addCleanup(mock.stop)

    def button(self, label):
        return next(item for item in self.message["view"].children if getattr(item, "label", None) == label)

    async def click(self, label):
        interaction = self.interaction()
        await self.button(label).callback(interaction)
        return interaction

    async def modal(self):
        opener = await self.click("入力する")
        return opener.response.send_modal.await_args.args[0]

    async def submit(self, modal, **values):
        for field, item in modal.inputs:
            if field.key in values:
                item._value = values[field.key]
        await modal.on_submit(self.interaction())

    async def select(self, selected):
        picker = next(item for item in self.message["view"].children
                      if isinstance(item, (discord.ui.Select, discord.ui.UserSelect)))
        picker._values = [selected]
        interaction = self.interaction()
        await picker.callback(interaction)
        return interaction

    async def test_home_navigation_result_and_timeout_edit_one_private_message(self):
        handler = AsyncMock(return_value=discord.Embed(title="城下の様子"))
        self.use_actions(Action("status", "城下を見る", handler))
        opening = self.interaction()
        await open_panel(self.client, opening)
        opening.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        self.assertEqual([item.label for item in self.message["view"].children],
                         ["藩", "内政", "評定", "役職", "御触書"])
        old = self.message["view"]
        jump = await self.click("藩")
        jump.response.edit_message.assert_awaited_once()
        result = await self.click("城下を見る")
        result.response.defer.assert_awaited_once_with()
        result.edit_original_response.assert_awaited_once()
        self.assertEqual(self.message["embed"].title, "城下の様子")
        await old.on_timeout()
        self.assertIsNotNone(self.message["view"])
        await self.click("藩へ戻る")
        latest = await self.click("大手門へ")
        await self.message["view"].on_timeout()
        latest.edit_original_response.assert_awaited_once()
        self.assertIsNone(self.message["view"])
        self.assertEqual(self.created, 1)

    async def test_paged_choices_reject_invalid_values_and_review_before_execution(self):
        handler = AsyncMock(return_value="完了しました。")
        options = tuple((f"藩 {n}", str(n)) for n in range(104))
        self.use_actions(Action("move", "転藩", handler, (Field("han", "転藩先", "select", options),), confirm=True))
        await open_panel(self.client, self.interaction(), "h")
        await self.click("転藩")
        for n in range(4):
            self.assertEqual(len(self.message["view"].children[0].options), 25)
            await self.click("次の候補")
        picker = self.message["view"].children[0]
        self.assertEqual([item.value for item in picker.options], ["100", "101", "102", "103"])
        await self.select("9")
        self.assertIn("候補", self.message["embed"].fields[-1].value)
        await self.select("103")
        self.assertEqual(self.message["embed"].fields[0].value, "藩 103")
        handler.assert_not_awaited()
        confirm = self.button("確定する")
        await self.click("一つ戻る")
        await confirm.callback(self.interaction())
        handler.assert_not_awaited()
        await self.select("1")
        commit = await self.click("確定する")
        handler.assert_awaited_once_with(self.client, commit, han="1")
        self.assertEqual(self.created, 1)

    async def test_form_retains_invalid_input_and_accepts_400_character_body(self):
        handler = AsyncMock(return_value="受理しました。")
        self.use_actions(Action("petition", "提出", handler, (
            Field("number", "番号", "int", min_value=1, max_value=30),
            Field("body", "本文", min_length=1, max_length=400))))
        await open_panel(self.client, self.interaction(), "h")
        await self.click("提出")
        body = "幕" * 400
        for bad in ["0", "31", "1.5"]:
            modal = await self.modal()
            self.assertEqual(modal.to_components()[1]["component"]["max_length"], 400)
            await self.submit(modal, number=bad, body=body)
            self.assertIn("番号", self.message["embed"].fields[-1].value)
            handler.assert_not_awaited()
        modal = await self.modal()
        self.assertEqual(modal.inputs[1][1].value, body)
        await self.submit(modal, number="30")
        self.assertEqual(handler.await_args.kwargs, {"number": 30, "body": body})

    async def test_owner_transfer_user_and_guild_checks_cover_components_and_modal(self):
        handler = AsyncMock(return_value="決裁しました。")
        self.use_actions(Action("decide", "裁可", handler, (Field("reason", "理由"),), owner_only=True))
        await open_panel(self.client, self.interaction(), "h")
        button = self.button("裁可")
        outsiders = (self.interaction(user=SimpleNamespace(id=8, bot=False)),
                     self.interaction(guild=SimpleNamespace(id=321, owner_id=7)),
                     self.interaction(user=SimpleNamespace(id=7, bot=True)))
        for outsider in outsiders:
            await button.callback(outsider)
            outsider.response.defer.assert_awaited_once_with()
        await self.click("裁可")
        modal = await self.modal()
        outsider = self.interaction(user=SimpleNamespace(id=8, bot=False))
        self.assertFalse(await modal.interaction_check(outsider))
        self.guild.owner_id = 9
        await self.submit(modal, reason="了承")
        self.assertIn("将軍", self.message["embed"].fields[0].value)
        self.assertNotIn("裁可", [item.label for item in self.message["view"].children])
        handler.assert_not_awaited()
        self.assertEqual(self.created, 1)

    async def test_stale_modal_after_cancel_or_reopening_does_not_execute(self):
        handler = AsyncMock(return_value="受理しました。")
        self.use_actions(Action("submit", "提出", handler, (Field("title", "件名"),)))
        await open_panel(self.client, self.interaction(), "h")
        await self.click("提出")
        first = await self.modal()
        second = await self.modal()
        await self.submit(first, title="古い入力")
        handler.assert_not_awaited()
        await self.click("取り消す")
        await self.submit(second, title="取り消した入力")
        handler.assert_not_awaited()
        self.assertEqual(self.message["embed"].title, "藩")

    async def test_native_member_selection_and_optional_defaults(self):
        handler = AsyncMock(return_value="役職を確認しました。")
        self.use_actions(Action("roster", "名簿", handler, (
            Field("member", "藩士", "member", optional=True),
            Field("page", "ページ", "int", default=1, min_value=1))))
        await open_panel(self.client, self.interaction(), "h")
        await self.click("名簿")
        self.assertIsInstance(self.message["view"].children[0], discord.ui.UserSelect)
        await self.click("省略して進む")
        await self.click("初期値で進む")
        self.assertEqual(handler.await_args.kwargs, {"member": None, "page": 1})
        await self.click("藩へ戻る")
        await self.click("名簿")
        foreign = Mock(spec=discord.Member, guild=SimpleNamespace(id=222))
        await self.select(foreign)
        self.assertIn("このサーバー", self.message["embed"].fields[0].value)
        member = Mock(spec=discord.Member, guild=self.guild, id=80)
        self.guild.get_member = Mock(return_value=None)
        self.guild.fetch_member = AsyncMock(return_value=member)
        selection = await self.select(SimpleNamespace(id=80))
        selection.response.defer.assert_awaited_once_with()
        self.guild.fetch_member.assert_awaited_once_with(80)
        await self.click("初期値で進む")
        self.assertEqual(handler.await_args.kwargs, {"member": member, "page": 1})

    async def test_duplicate_clicks_during_slow_action_or_after_failure_execute_once(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(client, interaction):
            started.set()
            await release.wait()
            raise GameError("今日は既に受領しました。")

        handler = AsyncMock(side_effect=slow)
        self.use_actions(Action("stipend", "俸禄", handler))
        await open_panel(self.client, self.interaction(), "h")
        button = self.button("俸禄")
        task = asyncio.create_task(button.callback(self.interaction()))
        await asyncio.wait_for(started.wait(), timeout=2)
        second = self.interaction()
        await button.callback(second)
        second.response.defer.assert_awaited_once()
        release.set()
        await task
        self.assertIn("受領", self.message["embed"].fields[0].value)
        await button.callback(self.interaction())
        handler.assert_awaited_once()
        self.assertEqual(self.created, 1)
