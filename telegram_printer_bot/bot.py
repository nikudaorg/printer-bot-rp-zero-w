from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .config import Config, load_config
from .convert import UnsupportedFileError, convert_to_pdf
from .cups_print import (
    PrintFailure,
    explain_printer_problem,
    job_failed,
    manual_duplex_passes,
    pdf_page_count,
    printer_available,
    submit_pdf,
)
from .settings import PrintSettings
from .storage import Storage

LOGGER = logging.getLogger(__name__)


@dataclass
class PendingDocument:
    id: str
    user_id: int
    chat_id: int
    source_path: Path
    pdf_path: Path
    original_name: str
    settings: PrintSettings
    page_count: int
    phase: str = "single"
    active_pages: list[int] | None = None


class PrinterBot:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.storage = Storage(config.db_path, config.default_paper)
        self.pending: dict[str, PendingDocument] = {}
        self.waiting_retry_page: dict[int, str] = {}
        self.config.work_dir.mkdir(parents=True, exist_ok=True)

    def build_application(self) -> Application:
        app = Application.builder().token(self.config.telegram_bot_token).post_init(self.post_init).build()
        app.add_handler(CommandHandler("start", self.start))
        app.add_handler(CommandHandler("adduser", self.add_user))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, self.receive_file))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.receive_text))
        return app

    async def post_init(self, app: Application) -> None:
        await app.bot.set_my_commands(
            [
                BotCommand("start", "Show printer bot status"),
                BotCommand("adduser", "Owner only: allow a Telegram user ID"),
            ]
        )

    def _is_allowed(self, user_id: int) -> bool:
        return self.storage.is_allowed(user_id, self.config.owner_id)

    async def _reject_if_unauthorized(self, update: Update) -> bool:
        user = update.effective_user
        if user is None or not self._is_allowed(user.id):
            target = update.effective_message
            if target:
                await target.reply_text("You do not have permission to use this printer bot.")
            return True
        return False

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        settings = self.storage.get_settings(update.effective_user.id)
        await update.effective_message.reply_text(
            "Send a PDF, image, text file, or DOCX to print.\n\n"
            f"Current settings:\n{settings.summary(self.config.default_paper)}"
        )

    async def add_user(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if user is None or user.id != self.config.owner_id:
            await update.effective_message.reply_text("Only the owner can add print users.")
            return
        if len(context.args) != 1 or not context.args[0].isdigit():
            await update.effective_message.reply_text("Usage: /adduser <telegram_user_id>")
            return
        user_id = int(context.args[0])
        self.storage.allow_user(user_id)
        await update.effective_message.reply_text(f"User {user_id} can now print.")

    async def receive_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return

        user = update.effective_user
        message = update.effective_message
        chat_id = message.chat_id
        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)

        doc_id = uuid.uuid4().hex[:12]
        job_dir = self.config.work_dir / doc_id
        job_dir.mkdir(parents=True, exist_ok=True)

        telegram_file, original_name = await self._extract_file(update, context)
        if telegram_file is None:
            await message.reply_text("Please send the image as a file or photo.")
            return

        source_path = job_dir / original_name
        await telegram_file.download_to_drive(source_path)

        status_message = await message.reply_text("Preparing file...")

        async def status_cb(text: str) -> None:
            await status_message.edit_text(text)

        settings = self.storage.get_settings(user.id)
        try:
            converted = await convert_to_pdf(
                source_path,
                original_name,
                job_dir,
                settings.paper,
                self.config.cloudconvert_api_key,
                status_cb,
            )
            page_count = pdf_page_count(converted.pdf_path)
        except UnsupportedFileError as exc:
            await status_message.edit_text(str(exc))
            shutil.rmtree(job_dir, ignore_errors=True)
            return
        except Exception as exc:
            LOGGER.exception("conversion failed")
            await status_message.edit_text(f"Could not prepare the file: {exc}")
            shutil.rmtree(job_dir, ignore_errors=True)
            return

        pending = PendingDocument(
            id=doc_id,
            user_id=user.id,
            chat_id=chat_id,
            source_path=source_path,
            pdf_path=converted.pdf_path,
            original_name=original_name,
            settings=settings,
            page_count=page_count,
        )
        self.pending[doc_id] = pending
        await status_message.edit_text(
            self._document_summary(pending),
            reply_markup=self._main_keyboard(doc_id),
        )

    async def _extract_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        message = update.effective_message
        if message.document:
            return await message.document.get_file(), _safe_name(message.document.file_name or "document")
        if message.photo:
            photo = message.photo[-1]
            return await photo.get_file(), f"photo-{photo.file_unique_id}.jpg"
        return None, ""

    def _document_summary(self, pending: PendingDocument) -> str:
        return (
            f"{pending.original_name}\n"
            f"Pages: {pending.page_count}\n\n"
            f"{pending.settings.summary(self.config.default_paper)}"
        )

    def _main_keyboard(self, doc_id: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Print", callback_data=f"print:{doc_id}")],
                [InlineKeyboardButton("Settings", callback_data=f"settings:{doc_id}")],
                [InlineKeyboardButton("Cancel", callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _settings_keyboard(self, pending: PendingDocument) -> InlineKeyboardMarkup:
        settings = pending.settings
        paper_next = "Letter" if settings.paper.upper() == "A4" else "A4"
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Print", callback_data=f"print:{pending.id}")],
                [
                    InlineKeyboardButton("- Copies", callback_data=f"copies:-:{pending.id}"),
                    InlineKeyboardButton(f"{settings.copies}", callback_data=f"noop:{pending.id}"),
                    InlineKeyboardButton("+ Copies", callback_data=f"copies:+:{pending.id}"),
                ],
                [
                    InlineKeyboardButton(
                        f"Manual duplex: {'on' if settings.manual_duplex else 'off'}",
                        callback_data=f"toggle:duplex:{pending.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        f"Fit to page: {'on' if settings.fit_to_page else 'off'}",
                        callback_data=f"toggle:fit:{pending.id}",
                    )
                ],
                [InlineKeyboardButton(f"Paper: {settings.paper} -> {paper_next}", callback_data=f"paper:{pending.id}")],
                [InlineKeyboardButton("Reset to defaults", callback_data=f"defaults:{pending.id}")],
                [InlineKeyboardButton("Back", callback_data=f"back:{pending.id}")],
            ]
        )

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        if query.from_user is None or not self._is_allowed(query.from_user.id):
            await query.edit_message_text("You do not have permission to use this printer bot.")
            return

        parts = query.data.split(":")
        action = parts[0]
        doc_id = parts[-1]
        pending = self.pending.get(doc_id)
        if pending is None:
            await query.edit_message_text("This print request is no longer available. Send the file again.")
            return

        if action == "noop":
            return
        if action == "cancel":
            self._discard(doc_id)
            await query.edit_message_text("Canceled.")
            return
        if action == "back":
            await query.edit_message_text(self._document_summary(pending), reply_markup=self._main_keyboard(doc_id))
            return
        if action == "settings":
            await query.edit_message_text(
                self._document_summary(pending),
                reply_markup=self._settings_keyboard(pending),
            )
            return
        if action == "defaults":
            pending.settings = PrintSettings.defaults(self.config.default_paper)
            self.storage.save_settings(pending.user_id, pending.settings)
            await query.edit_message_text(
                self._document_summary(pending),
                reply_markup=self._settings_keyboard(pending),
            )
            return
        if action == "copies":
            delta = 1 if parts[1] == "+" else -1
            pending.settings = PrintSettings(
                copies=max(1, min(20, pending.settings.copies + delta)),
                manual_duplex=pending.settings.manual_duplex,
                paper=pending.settings.paper,
                fit_to_page=pending.settings.fit_to_page,
            )
            self.storage.save_settings(pending.user_id, pending.settings)
            await query.edit_message_text(
                self._document_summary(pending),
                reply_markup=self._settings_keyboard(pending),
            )
            return
        if action == "toggle":
            field = parts[1]
            if field == "duplex":
                pending.settings = PrintSettings(
                    copies=pending.settings.copies,
                    manual_duplex=not pending.settings.manual_duplex,
                    paper=pending.settings.paper,
                    fit_to_page=pending.settings.fit_to_page,
                )
            elif field == "fit":
                pending.settings = PrintSettings(
                    copies=pending.settings.copies,
                    manual_duplex=pending.settings.manual_duplex,
                    paper=pending.settings.paper,
                    fit_to_page=not pending.settings.fit_to_page,
                )
            self.storage.save_settings(pending.user_id, pending.settings)
            await query.edit_message_text(
                self._document_summary(pending),
                reply_markup=self._settings_keyboard(pending),
            )
            return
        if action == "paper":
            pending.settings = PrintSettings(
                copies=pending.settings.copies,
                manual_duplex=pending.settings.manual_duplex,
                paper="Letter" if pending.settings.paper.upper() == "A4" else "A4",
                fit_to_page=pending.settings.fit_to_page,
            )
            self.storage.save_settings(pending.user_id, pending.settings)
            await query.edit_message_text(
                self._document_summary(pending),
                reply_markup=self._settings_keyboard(pending),
            )
            return
        if action == "print":
            await self._start_print(query, context, pending)
            return
        if action == "retry":
            await self._retry_print(query, context, pending)
            return
        if action == "duplex2":
            await self._print_duplex_second_pass(query, context, pending)
            return
        if action == "retrypage":
            self.waiting_retry_page[query.from_user.id] = doc_id
            await query.message.reply_text("Write the last page that was already printed.")
            return

    async def _start_print(self, query, context: ContextTypes.DEFAULT_TYPE, pending: PendingDocument) -> None:
        available, status = printer_available(self.config.printer_name)
        if not available:
            await query.edit_message_text(
                f"{explain_printer_problem(status)} Turn it on, then press Retry.",
                reply_markup=self._retry_cancel_keyboard(pending.id, "print"),
            )
            return
        if pending.settings.manual_duplex and pending.page_count > 1:
            first, _ = manual_duplex_passes(pending.page_count)
            pending.phase = "duplex-first"
            pending.active_pages = first
            await self._submit_and_monitor(query, context, pending, first, after_first_duplex=True)
            return
        pending.phase = "single"
        pending.active_pages = list(range(1, pending.page_count + 1))
        await self._submit_and_monitor(query, context, pending, pending.active_pages)

    async def _retry_print(self, query, context: ContextTypes.DEFAULT_TYPE, pending: PendingDocument) -> None:
        pages = pending.active_pages or list(range(1, pending.page_count + 1))
        await self._submit_and_monitor(query, context, pending, pages)

    async def _print_duplex_second_pass(self, query, context: ContextTypes.DEFAULT_TYPE, pending: PendingDocument) -> None:
        available, status = printer_available(self.config.printer_name)
        if not available:
            await query.edit_message_text(
                f"{explain_printer_problem(status)} Turn it on, then press Retry.",
                reply_markup=self._retry_cancel_keyboard(pending.id, "duplex2"),
            )
            return
        _, second = manual_duplex_passes(pending.page_count)
        pending.phase = "duplex-second"
        pending.active_pages = second
        await self._submit_and_monitor(query, context, pending, second)

    async def _submit_and_monitor(
        self,
        query,
        context: ContextTypes.DEFAULT_TYPE,
        pending: PendingDocument,
        pages: list[int],
        after_first_duplex: bool = False,
    ) -> None:
        available, status = printer_available(self.config.printer_name)
        if not available:
            await query.edit_message_text(
                f"{explain_printer_problem(status)} Turn it on, then press Retry.",
                reply_markup=self._retry_cancel_keyboard(pending.id, "retry"),
            )
            return
        try:
            submitted = await asyncio.to_thread(
                submit_pdf,
                self.config.printer_name,
                pending.pdf_path,
                pending.settings,
                pending.pdf_path.parent,
                pages,
            )
        except PrintFailure as exc:
            await query.edit_message_text(
                self._failure_text(str(exc)),
                reply_markup=self._failure_keyboard(pending.id),
            )
            return

        await query.edit_message_text(f"Submitted to printer: {submitted.job_id}")
        failed, details = await self._watch_job(submitted.job_id)
        if failed:
            await context.bot.send_message(
                chat_id=pending.chat_id,
                text=self._failure_text(details or "The printer reported a failure."),
                reply_markup=self._failure_keyboard(pending.id),
            )
            return

        if after_first_duplex:
            await context.bot.send_message(
                chat_id=pending.chat_id,
                text=(
                    "First side is printed.\n\n"
                    "Take the whole output stack exactly as it came out. Put it back into the input tray "
                    "with the printed side facing down and the top edge entering the printer first. "
                    "The bot will now print the back sides in reverse order."
                ),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("Proceed with second side", callback_data=f"duplex2:{pending.id}")],
                        [InlineKeyboardButton("Cancel", callback_data=f"cancel:{pending.id}")],
                    ]
                ),
            )
        else:
            await context.bot.send_message(chat_id=pending.chat_id, text="Print job finished or left the active CUPS queue.")
            self._discard(pending.id)

    async def _watch_job(self, job_id: str) -> tuple[bool, str | None]:
        for _ in range(45):
            await asyncio.sleep(2)
            failed, details = await asyncio.to_thread(job_failed, job_id)
            if details is None:
                return False, None
            if failed:
                return True, details
        return False, None

    def _retry_cancel_keyboard(self, doc_id: str, retry_action: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Retry", callback_data=f"{retry_action}:{doc_id}")],
                [InlineKeyboardButton("Cancel", callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _failure_keyboard(self, doc_id: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Retry", callback_data=f"retry:{doc_id}")],
                [InlineKeyboardButton("Retry from specific page", callback_data=f"retrypage:{doc_id}")],
                [InlineKeyboardButton("Cancel", callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _failure_text(self, details: str) -> str:
        inferred = explain_printer_problem(details)
        if inferred.startswith("The printer appears"):
            return f"Print job failed.\n\n{details}"
        return f"Print job failed: {inferred}\n\n{details}"

    async def receive_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        user_id = update.effective_user.id
        doc_id = self.waiting_retry_page.pop(user_id, None)
        if doc_id is None:
            await update.effective_message.reply_text("Send a file to print.")
            return
        pending = self.pending.get(doc_id)
        if pending is None:
            await update.effective_message.reply_text("This print request is no longer available.")
            return
        try:
            last_printed = int(update.effective_message.text.strip())
        except ValueError:
            self.waiting_retry_page[user_id] = doc_id
            await update.effective_message.reply_text("Please send a page number.")
            return

        pages = self._remaining_pages_after(pending, last_printed)
        if not pages:
            await update.effective_message.reply_text("There are no remaining pages after that page number.")
            return
        pending.active_pages = pages
        fake_query = _MessageQuery(update.effective_message)
        await self._submit_and_monitor(fake_query, context, pending, pages)

    def _remaining_pages_after(self, pending: PendingDocument, last_printed: int) -> list[int]:
        active = pending.active_pages or list(range(1, pending.page_count + 1))
        normalized = last_printed
        if pending.phase == "duplex-second":
            for page in active:
                if last_printed == page or last_printed == page - 1:
                    normalized = page
                    break
        if normalized not in active:
            return active
        return active[active.index(normalized) + 1 :]

    def _discard(self, doc_id: str) -> None:
        pending = self.pending.pop(doc_id, None)
        if pending:
            shutil.rmtree(pending.pdf_path.parent, ignore_errors=True)


class _MessageQuery:
    def __init__(self, message) -> None:
        self.message = message

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        await self.message.reply_text(text, reply_markup=reply_markup)


def _safe_name(name: str) -> str:
    clean = "".join(char for char in name if char.isalnum() or char in "._- ")
    clean = clean.strip(" .")
    return clean or "document"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()
    bot = PrinterBot(config)
    bot.build_application().run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
