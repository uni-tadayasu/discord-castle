"""Single-message, private menus for the castle's guild commands."""

import logging
import re
from functools import partial

import discord

from .db import GameError
from .panel_catalog import SECTIONS

log = logging.getLogger(__name__)
TIMEOUT = 600
PAGE_SIZE = 25
CASTLE_COLOR = 0x315564
DENIED = "この操作は将軍（現在のサーバー所有者）専用です。"


def _card(title, description=""):
    return discord.Embed(title=title, description=description, color=CASTLE_COLOR)


def _can_use(action, interaction):
    return not action.owner_only or interaction.guild.owner_id == interaction.user.id


def _optional(field):
    return field.optional or field.default is not None


def _field_groups(fields):
    """One picker per step, or up to five adjacent text inputs in one modal."""
    groups = []
    for field in fields:
        if (field.kind in ("int", "text") and groups and
                groups[-1][0].kind in ("int", "text") and len(groups[-1]) < 5):
            groups[-1].append(field)
        else:
            groups.append([field])
    return groups


def _parse(field, raw):
    value = raw.strip()
    if not value and _optional(field):
        return field.default
    if not field.min_length <= len(value) <= field.max_length:
        raise GameError(f"「{field.label}」は{field.min_length}〜{field.max_length}文字で入力してください。")
    if field.kind == "text":
        return value
    if not re.fullmatch(r"[+-]?\d+", value):
        raise GameError(f"「{field.label}」は整数で入力してください。")
    number = int(value)
    if field.min_value is not None and number < field.min_value:
        raise GameError(f"「{field.label}」は{field.min_value}以上で入力してください。")
    if field.max_value is not None and number > field.max_value:
        raise GameError(f"「{field.label}」は{field.max_value}以下で入力してください。")
    return number


def _display(field, value):
    if value is None:
        return "指定なし"
    if field.kind == "select":
        return next((label for label, option in field.options if option == value), str(value))
    if field.kind == "member":
        return value.mention
    return discord.utils.escape_markdown(str(value))


class PanelView(discord.ui.View):
    def __init__(self, panel, section, action=None):
        super().__init__(timeout=TIMEOUT)
        self.panel = panel
        self.section = section
        self.action = action

    def bind(self, item, callback):
        async def on_click(interaction):
            await self.panel.dispatch(self, interaction, callback)

        item.callback = on_click
        self.add_item(item)

    def button(self, label, callback, *, row=0, style=discord.ButtonStyle.secondary):
        self.bind(discord.ui.Button(label=label, style=style, row=row), callback)

    def return_buttons(self):
        self.button(f"{SECTIONS[self.section][0]}へ戻る", partial(self.panel.menu, section=self.section),
                    row=4, style=discord.ButtonStyle.primary)
        self.button("大手門へ", partial(self.panel.menu, section="b"), row=4)

    async def on_timeout(self):
        if self.panel.current is not self or self.panel.busy:
            return
        self.panel.current = None
        try:
            await self.panel.last_edit.edit_original_response(
                content="操作期限が過ぎました。/b で大手門をもう一度開けます。", view=None)
        except discord.HTTPException:
            log.debug("パネルの期限表示を更新できませんでした。", exc_info=True)


class FormView(PanelView):
    def __init__(self, panel, section, action, values, step, page=0, draft=None):
        super().__init__(panel, section, action)
        self.values = values
        self.groups = _field_groups(action.fields)
        self.step = step
        self.page = page
        self.draft = draft or {}

    def draw(self, notice=None):
        if self.step == len(self.groups):
            embed = _card(self.action.label, "内容を確認して「確定する」を押してください。")
            for field in self.action.fields:
                embed.add_field(name=field.label, value=_display(field, self.values[field.key]), inline=False)
            self.button("確定する", partial(self.panel.run, view=self), style=discord.ButtonStyle.primary)
        else:
            fields = self.groups[self.step]
            field = fields[0]
            embed = _card(self.action.label)
            if field.kind == "select":
                self.add_picker(field, embed)
            elif field.kind == "member":
                picker = discord.ui.UserSelect(placeholder=field.placeholder or f"{field.label}を選ぶ", row=0)
                self.bind(picker, partial(self.pick_member, field=field, picker=picker))
                embed.description = f"「{field.label}」をサーバーのメンバーから選んでください。"
            else:
                labels = "・".join(item.label for item in fields)
                embed.description = f"「入力する」を押して{labels}を記入してください。"
                self.button("入力する", self.open_modal, style=discord.ButtonStyle.primary)
            if all(_optional(item) for item in fields):
                defaults = {item.key: item.default for item in fields}
                self.button("初期値で進む" if any(v is not None for v in defaults.values()) else "省略して進む",
                            partial(self.advance, additions=defaults), row=2)
            embed.set_footer(text=f"{SECTIONS[self.section][0]}　｜　入力 {self.step + 1} / {len(self.groups)}")
        if self.step:
            self.button("一つ戻る", partial(self.go, step=self.step - 1), row=4)
        self.button("取り消す", partial(self.panel.menu, section=self.section), row=4)
        if notice:
            embed.add_field(name="入力を確認してください", value=notice, inline=False)
        return embed

    def add_picker(self, field, embed):
        pages = (len(field.options) + PAGE_SIZE - 1) // PAGE_SIZE
        start = self.page * PAGE_SIZE
        options = field.options[start:start + PAGE_SIZE]
        selected = self.values.get(field.key, field.default)
        picker = discord.ui.Select(placeholder=field.placeholder or f"{field.label}を選ぶ", row=0,
                                   options=[discord.SelectOption(label=label, value=value, default=value == selected)
                                            for label, value in options])
        self.bind(picker, partial(self.pick_option, field=field, picker=picker, options=options))
        embed.description = f"「{field.label}」を選んでください。"
        if pages > 1:
            embed.description += f"\n候補 {self.page + 1} / {pages} ページ　｜　{options[0][0]} 〜 {options[-1][0]}"
        if self.page:
            self.button("前の候補", partial(self.go, step=self.step, page=self.page - 1), row=1)
        if self.page + 1 < pages:
            self.button("次の候補", partial(self.go, step=self.step, page=self.page + 1), row=1)

    async def go(self, interaction, *, step, page=0, notice=None, draft=None):
        await self.panel.form(interaction, self.section, self.action, self.values, step, page, notice, draft)

    async def advance(self, interaction, *, additions):
        await self.panel.form(interaction, self.section, self.action, self.values | additions, self.step + 1)

    async def pick_option(self, interaction, *, field, picker, options):
        if len(picker.values) != 1 or picker.values[0] not in {option for _, option in options}:
            await self.go(interaction, step=self.step, page=self.page, notice="表示された候補から選んでください。")
            return
        await self.advance(interaction, additions={field.key: picker.values[0]})

    async def pick_member(self, interaction, *, field, picker):
        if len(picker.values) != 1:
            await self.go(interaction, step=self.step, notice="一人選んでください。")
            return
        member = picker.values[0]
        guild = interaction.guild
        if not isinstance(member, discord.Member):
            await interaction.response.defer()
            member_id = member.id
            member = guild.get_member(member_id)
            if member is None:
                try:
                    member = await guild.fetch_member(member_id)
                except discord.NotFound:
                    member = None
        if not isinstance(member, discord.Member) or member.guild.id != guild.id:
            await self.go(interaction, step=self.step, notice="このサーバーに参加中のメンバーを選んでください。")
            return
        await self.advance(interaction, additions={field.key: member})

    async def open_modal(self, interaction):
        modal = FieldModal(self)
        self.panel.modal = modal
        await interaction.response.send_modal(modal)


class FieldModal(discord.ui.Modal):
    def __init__(self, view):
        super().__init__(title=view.action.label, timeout=TIMEOUT)
        self.source = view
        self.inputs = []
        for field in view.groups[view.step]:
            value = view.draft.get(field.key, view.values.get(field.key, field.default))
            item = discord.ui.TextInput(
                style=discord.TextStyle.paragraph if field.kind == "text" and field.max_length > 100
                else discord.TextStyle.short,
                default=str(value) if value is not None else None, required=not _optional(field),
                min_length=0 if _optional(field) else field.min_length, max_length=field.max_length,
                placeholder=field.placeholder)
            self.add_item(discord.ui.Label(text=field.label, component=item))
            self.inputs.append((field, item))

    async def interaction_check(self, interaction):
        # A rejected submission must not consume another player's modal in discord.py.
        if not self.source.panel.is_current(self.source, interaction, self):
            await interaction.response.defer()
            return False
        return True

    async def on_submit(self, interaction):
        await self.source.panel.dispatch(self.source, interaction, self.submit, modal=self)

    async def submit(self, interaction):
        draft = {field.key: item.value for field, item in self.inputs}
        try:
            values = {field.key: _parse(field, item.value) for field, item in self.inputs}
        except GameError as error:
            await self.source.go(interaction, step=self.source.step, notice=str(error), draft=draft)
            return
        await self.source.advance(interaction, additions=values)


class CastlePanel:
    def __init__(self, client, interaction):
        self.client = client
        self.user_id = interaction.user.id
        self.current = None
        self.modal = None
        self.busy = False
        self.last_edit = interaction

    def is_current(self, view, interaction, modal=None):
        return (interaction.guild_id == self.client.guild_id and interaction.guild is not None and
                interaction.guild.id == self.client.guild_id and interaction.user.id == self.user_id and
                not interaction.user.bot and self.current is view and not view.is_finished() and
                not self.busy and (modal is None or self.modal is modal))

    async def dispatch(self, view, interaction, callback, *, modal=None):
        if not self.is_current(view, interaction, modal):
            await interaction.response.defer()
            return
        # Claim the transition before the first await. Concurrent clicks and old dialogs
        # can acknowledge their interaction, but only the current screen can run a command.
        self.busy = True
        self.modal = None
        try:
            if view.action and not _can_use(view.action, interaction):
                await self.menu(interaction, view.section, notice=DENIED)
            else:
                await callback(interaction)
        except GameError as error:
            await self.menu(interaction, view.section, notice=str(error))
        except Exception:
            log.exception("城のパネル操作に失敗しました。")
            await self.menu(interaction, view.section, notice="操作結果を確認できませんでした。台帳で現在の状態を確認してください。")
        finally:
            self.busy = False

    async def show(self, interaction, view, embed):
        if self.current:
            self.current.stop()
        self.current = view
        self.last_edit = interaction
        payload = dict(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        if interaction.response.is_done():
            await interaction.edit_original_response(content=None, **payload)
        else:
            await interaction.response.edit_message(content=None, **payload)

    async def menu(self, interaction, section, *, notice=None):
        view = PanelView(self, section)
        if section == "b":
            embed = _card("ディスコード城　大手門",
                          "初めて登城した方は「藩」で仕官先を選べます。仕官後は「内政」で俸禄を受け取りましょう。")
            embed.add_field(name="城でできること", value="評定で議案を読み、役職で幕府の官職を調べ、御触書で税率を確認できます。",
                            inline=False)
            for key, (label, _) in SECTIONS.items():
                view.button(label, partial(self.menu, section=key), style=discord.ButtonStyle.primary)
        else:
            label, actions = SECTIONS[section]
            embed = _card(label, "行いたい操作を選んでください。")
            visible = [act for act in actions if _can_use(act, interaction)]
            for index, act in enumerate(visible):
                view.button(act.label, partial(self.form, section=section, action=act), row=index // 5,
                            style=discord.ButtonStyle.primary)
            view.button("大手門へ", partial(self.menu, section="b"), row=4)
        if notice:
            embed.add_field(name="お知らせ", value=notice, inline=False)
        await self.show(interaction, view, embed)

    async def form(self, interaction, section, action, values=None, step=0, page=0, notice=None, draft=None):
        if not _can_use(action, interaction):
            await self.menu(interaction, section, notice=DENIED)
            return
        view = FormView(self, section, action, values or {}, step, page, draft)
        if step == len(view.groups) and not action.confirm:
            await self.run(interaction, view=view)
            return
        await self.show(interaction, view, view.draw(notice))

    async def run(self, interaction, *, view):
        # Retire the launching screen even if the result edit fails after a commit.
        self.current.stop()
        if not interaction.response.is_done():
            await interaction.response.defer()
        if not _can_use(view.action, interaction):
            await self.menu(interaction, view.section, notice=DENIED)
            return
        result = await view.action.handler(self.client, interaction, **view.values)
        embed = result if isinstance(result, discord.Embed) else _card(view.action.label, result)
        result_view = PanelView(self, view.section)
        result_view.return_buttons()
        await self.show(interaction, result_view, embed)


async def open_panel(client, interaction, section="b"):
    if (interaction.guild is None or interaction.guild_id != client.guild_id or
            interaction.guild.id != client.guild_id or interaction.user.bot):
        await interaction.response.send_message("このコマンドは「Discord幕府」の参加者専用です。", ephemeral=True)
        return
    # Installing the first view via an edit registers it against the actual message ID,
    # just like later screens. Each replacement can then release its own callbacks.
    await interaction.response.defer(ephemeral=True, thinking=True)
    await CastlePanel(client, interaction).menu(interaction, section)
