"""The same sections are used by the castle menu and its slash shortcuts."""
from . import clan_commands, council_commands, economy_commands, role_commands

SECTIONS = {
    "h": ("藩", clan_commands.ACTIONS),
    "e": ("内政", economy_commands.ACTIONS),
    "c": ("評定", council_commands.ACTIONS),
    "r": ("役職", role_commands.ACTIONS),
    "d": ("御触書", economy_commands.EDICTS),
}
