from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    owner_id: int
    printer_name: str
    cloudconvert_api_key: str
    db_path: Path
    work_dir: Path
    default_paper: str


def load_config() -> Config:
    load_dotenv()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    owner_id = os.getenv("OWNER_ID", "").strip()
    cloudconvert_api_key = os.getenv("CLOUDCONVERT_API_KEY", "").strip()

    missing = [
        name
        for name, value in (
            ("TELEGRAM_BOT_TOKEN", token),
            ("OWNER_ID", owner_id),
            ("CLOUDCONVERT_API_KEY", cloudconvert_api_key),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    return Config(
        telegram_bot_token=token,
        owner_id=int(owner_id),
        printer_name=os.getenv("PRINTER_NAME", "HP_LaserJet_P1102").strip(),
        cloudconvert_api_key=cloudconvert_api_key,
        db_path=Path(os.getenv("BOT_DB_PATH", "printer_bot.sqlite3")).expanduser(),
        work_dir=Path(os.getenv("BOT_WORK_DIR", "work")).expanduser(),
        default_paper=os.getenv("DEFAULT_PAPER", "A4").strip(),
    )
