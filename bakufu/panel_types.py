"""Inputs and game operations available inside the castle panel."""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"
    options: tuple[tuple[str, str], ...] = ()
    default: object = None
    optional: bool = False
    min_value: int | None = None
    max_value: int | None = None
    min_length: int = 1
    max_length: int = 100
    placeholder: str | None = None


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    handler: Callable[..., Awaitable[str | discord.Embed]]
    fields: tuple[Field, ...] = ()
    owner_only: bool = False
    confirm: bool = False
