# Raspberry Pi Telegram Printer Bot

Telegram bot for printing PDF, image, text, and DOCX files on an HP LaserJet P1102 through CUPS.

## Setup

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:

- `TELEGRAM_BOT_TOKEN`: bot token from BotFather.
- `OWNER_ID`: numeric Telegram user ID of the owner.
- `PRINTER_NAME`: CUPS queue name, default `HP_LaserJet_P1102`.
- `CLOUDCONVERT_API_KEY`: required for DOCX to PDF conversion.

The existing `setup-hp-p1102-pi-zero.sh` script can prepare the Pi Zero W, CUPS queue, and HP P1102 driver.

## Run

```sh
. .venv/bin/activate
python -m telegram_printer_bot
```

On startup the bot registers these Telegram commands:

- `/start` - show current settings.
- `/adduser <telegram_user_id>` - owner only, grants print permission.

Only the owner and explicitly added users can print.

The bot chooses English or Russian from the Telegram user's `language_code`.
Russian is used for `ru`; all other locales use English.

## systemd service

Adjust paths in `telegram-printer-bot.service` if this repo is not deployed at `/home/pi/rp`,
then install it as `/etc/systemd/system/telegram-printer-bot.service`.

Enable it:

```sh
sudo cp telegram-printer-bot.service /etc/systemd/system/telegram-printer-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-printer-bot
```

## Notes

For manual duplex the bot prints odd pages first, then asks the user to reinsert the stack and prints even pages in reverse order. If a second-side job fails, "retry from specific page" accepts either the page just printed or the page on the back of that sheet.
