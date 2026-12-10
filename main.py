"""File entry point for hosts that launch a Python script, including PCS."""

import os
from pathlib import Path

from dotenv import load_dotenv

from bakufu.__main__ import main


def launch():
    root = Path(__file__).resolve().parent
    load_dotenv(root / ".env", override=False, interpolate=False, encoding="utf-8-sig")
    os.environ.setdefault("BAKUFU_DB", str(root / "data" / "bakufu.sqlite3"))
    main()


if __name__ == "__main__":
    launch()
