from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest, NetworkError, TimedOut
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
    job_failed,
    manual_duplex_passes,
    pdf_page_count,
    printer_available,
    submit_pdf,
)
from .i18n import language_for_user, t
from .settings import PrintSettings
from .storage import Storage

LOGGER = logging.getLogger(__name__)


@dataclass
class PendingDocument:
    id: str
    user_id: int
    chat_id: int
    lang: str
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
        app = (
            Application.builder()
            .token(self.config.telegram_bot_token)
            .connect_timeout(30)
            .read_timeout(30)
            .write_timeout(30)
            .pool_timeout(30)
            .post_init(self.post_init)
            .build()
        )
        app.add_handler(CommandHandler("start", self.start))
        app.add_handler(CommandHandler("adduser", self.add_user))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, self.receive_file))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.receive_text))
        app.add_error_handler(self.error_handler)
        return app

    async def post_init(self, app: Application) -> None:
        await app.bot.set_my_commands(
            [
                BotCommand("start", t("en", "cmd_start")),
                BotCommand("adduser", t("en", "cmd_adduser")),
            ]
        )
        await app.bot.set_my_commands(
            [
                BotCommand("start", t("ru", "cmd_start")),
                BotCommand("adduser", t("ru", "cmd_adduser")),
            ],
            language_code="ru",
        )

    def _is_allowed(self, user_id: int) -> bool:
        return self.storage.is_allowed(user_id, self.config.owner_id)

    async def _reject_if_unauthorized(self, update: Update) -> bool:
        user = update.effective_user
        if user is None or not self._is_allowed(user.id):
            target = update.effective_message
            if target:
                await self._reply_text(target, t(language_for_user(user), "not_allowed"))
            return True
        return False

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        lang = language_for_user(update.effective_user)
        settings = self.storage.get_settings(update.effective_user.id)
        await self._reply_text(
            update.effective_message,
            t(lang, "start", settings=settings.summary(self.config.default_paper, lang)),
        )

    async def add_user(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        lang = language_for_user(user)
        if user is None or user.id != self.config.owner_id:
            await self._reply_text(update.effective_message, t(lang, "owner_only"))
            return
        if len(context.args) != 1 or not context.args[0].isdigit():
            await self._reply_text(update.effective_message, t(lang, "adduser_usage"))
            return
        user_id = int(context.args[0])
        self.storage.allow_user(user_id)
        await self._reply_text(update.effective_message, t(lang, "user_added", user_id=user_id))

    async def receive_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return

        user = update.effective_user
        lang = language_for_user(user)
        message = update.effective_message
        chat_id = message.chat_id
        try:
            await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram chat action failed: %s", exc)

        doc_id = uuid.uuid4().hex[:12]
        job_dir = self.config.work_dir / doc_id
        job_dir.mkdir(parents=True, exist_ok=True)

        telegram_file, original_name = await self._extract_file(update, context)
        if telegram_file is None:
            await self._reply_text(message, t(lang, "send_image_as_file"))
            return

        source_path = job_dir / original_name
        await telegram_file.download_to_drive(source_path)

        status_message = await self._reply_text(message, t(lang, "preparing_file"))

        async def status_cb(text: str) -> None:
            if status_message is not None:
                await self._edit_text(status_message, text)

        settings = self.storage.get_settings(user.id)
        try:
            converted = await convert_to_pdf(
                source_path,
                original_name,
                job_dir,
                settings.paper,
                self.config.cloudconvert_api_key,
                lang,
                status_cb,
            )
            page_count = pdf_page_count(converted.pdf_path)
        except UnsupportedFileError as exc:
            if status_message is not None:
                await self._edit_text(status_message, str(exc))
            shutil.rmtree(job_dir, ignore_errors=True)
            return
        except Exception as exc:
            LOGGER.exception("conversion failed")
            if status_message is not None:
                await self._edit_text(status_message, t(lang, "could_not_prepare", error=exc))
            shutil.rmtree(job_dir, ignore_errors=True)
            return

        pending = PendingDocument(
            id=doc_id,
            user_id=user.id,
            chat_id=chat_id,
            lang=lang,
            source_path=source_path,
            pdf_path=converted.pdf_path,
            original_name=original_name,
            settings=settings,
            page_count=page_count,
        )
        self.pending[doc_id] = pending
        if status_message is not None:
            await self._edit_text(status_message, self._document_summary(pending), self._main_keyboard(doc_id, lang))
        else:
            await self._send_message(
                context,
                chat_id=chat_id,
                text=self._document_summary(pending),
                reply_markup=self._main_keyboard(doc_id, lang),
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
            f"{t(pending.lang, 'pages')}: {pending.page_count}\n\n"
            f"{pending.settings.summary(self.config.default_paper, pending.lang)}"
        )

    def _main_keyboard(self, doc_id: str, lang: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(t(lang, "print"), callback_data=f"print:{doc_id}")],
                [InlineKeyboardButton(t(lang, "settings"), callback_data=f"settings:{doc_id}")],
                [InlineKeyboardButton(t(lang, "cancel"), callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _settings_keyboard(self, pending: PendingDocument) -> InlineKeyboardMarkup:
        settings = pending.settings
        paper_next = "Letter" if settings.paper.upper() == "A4" else "A4"
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(t(pending.lang, "print"), callback_data=f"print:{pending.id}")],
                [
                    InlineKeyboardButton(t(pending.lang, "minus_copies"), callback_data=f"copies:-:{pending.id}"),
                    InlineKeyboardButton(f"{settings.copies}", callback_data=f"noop:{pending.id}"),
                    InlineKeyboardButton(t(pending.lang, "plus_copies"), callback_data=f"copies:+:{pending.id}"),
                ],
                [
                    InlineKeyboardButton(
                        t(
                            pending.lang,
                            "manual_duplex",
                            state=t(pending.lang, "on") if settings.manual_duplex else t(pending.lang, "off"),
                        ),
                        callback_data=f"toggle:duplex:{pending.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        t(
                            pending.lang,
                            "fit_to_page",
                            state=t(pending.lang, "on") if settings.fit_to_page else t(pending.lang, "off"),
                        ),
                        callback_data=f"toggle:fit:{pending.id}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        t(pending.lang, "paper_next", paper=settings.paper, next_paper=paper_next),
                        callback_data=f"paper:{pending.id}",
                    )
                ],
                [InlineKeyboardButton(t(pending.lang, "reset_defaults"), callback_data=f"defaults:{pending.id}")],
                [InlineKeyboardButton(t(pending.lang, "back"), callback_data=f"back:{pending.id}")],
            ]
        )

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        try:
            await query.answer()
        except BadRequest as exc:
            LOGGER.info("callback query could not be answered: %s", exc)
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("callback query answer failed: %s", exc)
        if query.from_user is None or not self._is_allowed(query.from_user.id):
            await self._query_edit(query, t(language_for_user(query.from_user), "not_allowed"))
            return

        parts = query.data.split(":")
        action = parts[0]
        doc_id = parts[-1]
        pending = self.pending.get(doc_id)
        if pending is None:
            await self._query_edit(query, t(language_for_user(query.from_user), "request_missing"))
            return

        if action == "noop":
            return
        if action == "cancel":
            self._discard(doc_id)
            await self._query_edit(query, t(pending.lang, "canceled"))
            return
        if action == "back":
            await self._query_edit(query, self._document_summary(pending), self._main_keyboard(doc_id, pending.lang))
            return
        if action == "settings":
            await self._query_edit(query, self._document_summary(pending), self._settings_keyboard(pending))
            return
        if action == "defaults":
            pending.settings = PrintSettings.defaults(self.config.default_paper)
            self.storage.save_settings(pending.user_id, pending.settings)
            await self._query_edit(query, self._document_summary(pending), self._settings_keyboard(pending))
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
            await self._query_edit(query, self._document_summary(pending), self._settings_keyboard(pending))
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
            await self._query_edit(query, self._document_summary(pending), self._settings_keyboard(pending))
            return
        if action == "paper":
            pending.settings = PrintSettings(
                copies=pending.settings.copies,
                manual_duplex=pending.settings.manual_duplex,
                paper="Letter" if pending.settings.paper.upper() == "A4" else "A4",
                fit_to_page=pending.settings.fit_to_page,
            )
            self.storage.save_settings(pending.user_id, pending.settings)
            await self._query_edit(query, self._document_summary(pending), self._settings_keyboard(pending))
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
            await self._reply_text(query.message, t(pending.lang, "write_last_page"))
            return

    async def _start_print(self, query, context: ContextTypes.DEFAULT_TYPE, pending: PendingDocument) -> None:
        available, status = printer_available(self.config.printer_name)
        if not available:
            await self._query_edit(
                query,
                t(pending.lang, "turn_on_retry", problem=self._printer_problem(status, pending.lang)),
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
            await self._query_edit(
                query,
                t(pending.lang, "turn_on_retry", problem=self._printer_problem(status, pending.lang)),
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
            await self._query_edit(
                query,
                t(pending.lang, "turn_on_retry", problem=self._printer_problem(status, pending.lang)),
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
            await self._query_edit(query, self._failure_text(str(exc), pending.lang), self._failure_keyboard(pending.id, pending.lang))
            return

        await self._query_edit(query, t(pending.lang, "submitted", job_id=submitted.job_id))
        failed, details = await self._watch_job(submitted.job_id)
        if failed:
            await self._send_message(
                context,
                chat_id=pending.chat_id,
                text=self._failure_text(details or t(pending.lang, "printer_failure"), pending.lang),
                reply_markup=self._failure_keyboard(pending.id, pending.lang),
            )
            return

        if after_first_duplex:
            await self._send_message(
                context,
                chat_id=pending.chat_id,
                text=t(pending.lang, "duplex_first_done"),
                reply_markup=InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton(t(pending.lang, "duplex_second"), callback_data=f"duplex2:{pending.id}")],
                        [InlineKeyboardButton(t(pending.lang, "cancel"), callback_data=f"cancel:{pending.id}")],
                    ]
                ),
            )
        else:
            await self._send_message(context, chat_id=pending.chat_id, text=t(pending.lang, "finished"))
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
        pending = self.pending.get(doc_id)
        lang = pending.lang if pending else "en"
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(t(lang, "retry"), callback_data=f"{retry_action}:{doc_id}")],
                [InlineKeyboardButton(t(lang, "cancel"), callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _failure_keyboard(self, doc_id: str, lang: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(t(lang, "retry"), callback_data=f"retry:{doc_id}")],
                [InlineKeyboardButton(t(lang, "retry_page"), callback_data=f"retrypage:{doc_id}")],
                [InlineKeyboardButton(t(lang, "cancel"), callback_data=f"cancel:{doc_id}")],
            ]
        )

    def _failure_text(self, details: str, lang: str) -> str:
        problem = self._printer_problem(details, lang)
        if problem in {t(lang, "problem_off"), t(lang, "problem_unavailable")}:
            return t(lang, "job_failed", details=details)
        return t(lang, "job_failed_problem", problem=problem, details=details)

    async def receive_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        user_id = update.effective_user.id
        lang = language_for_user(update.effective_user)
        doc_id = self.waiting_retry_page.pop(user_id, None)
        if doc_id is None:
            await self._reply_text(update.effective_message, t(lang, "send_file"))
            return
        pending = self.pending.get(doc_id)
        if pending is None:
            await self._reply_text(update.effective_message, t(lang, "request_missing"))
            return
        try:
            last_printed = int(update.effective_message.text.strip())
        except ValueError:
            self.waiting_retry_page[user_id] = doc_id
            await self._reply_text(update.effective_message, t(pending.lang, "send_page_number"))
            return

        pages = self._remaining_pages_after(pending, last_printed)
        if not pages:
            await self._reply_text(update.effective_message, t(pending.lang, "no_remaining_pages"))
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

    def _printer_problem(self, status_text: str | None, lang: str) -> str:
        if not status_text:
            return t(lang, "problem_off")
        lowered = status_text.lower()
        if "media-empty" in lowered or "out of paper" in lowered or ("paper" in lowered and "empty" in lowered):
            return t(lang, "problem_paper")
        if "usb device is not visible" in lowered or "cannot see the printer over usb" in lowered:
            return t(lang, "problem_usb")
        if "toner" in lowered:
            return t(lang, "problem_toner")
        if "door" in lowered or "cover" in lowered:
            return t(lang, "problem_cover")
        if "jam" in lowered:
            return t(lang, "problem_jam")
        return t(lang, "problem_unavailable")

    async def _reply_text(self, message, text: str, reply_markup=None):
        try:
            return await message.reply_text(text, reply_markup=reply_markup)
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram reply failed: %s", exc)
            return None

    async def _edit_text(self, message, text: str, reply_markup=None) -> bool:
        try:
            await message.edit_text(text, reply_markup=reply_markup)
            return True
        except BadRequest as exc:
            LOGGER.info("telegram edit rejected: %s", exc)
            return False
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram edit failed: %s", exc)
            return False

    async def _query_edit(self, query, text: str, reply_markup=None) -> bool:
        try:
            await query.edit_message_text(text, reply_markup=reply_markup)
            return True
        except BadRequest as exc:
            LOGGER.info("telegram callback edit rejected: %s", exc)
            return False
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram callback edit failed: %s", exc)
            return False

    async def _send_message(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, reply_markup=None) -> bool:
        try:
            await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
            return True
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram send_message failed: %s", exc)
            return False

    async def error_handler(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        error = context.error
        if isinstance(error, (NetworkError, TimedOut, BadRequest)):
            LOGGER.warning("telegram update failed: %s", error)
            return
        LOGGER.exception("unhandled telegram update error", exc_info=error)

    def _discard(self, doc_id: str) -> None:
        pending = self.pending.pop(doc_id, None)
        if pending:
            shutil.rmtree(pending.pdf_path.parent, ignore_errors=True)


class _MessageQuery:
    def __init__(self, message) -> None:
        self.message = message

    async def edit_message_text(self, text: str, reply_markup=None) -> None:
        try:
            await self.message.reply_text(text, reply_markup=reply_markup)
        except (NetworkError, TimedOut) as exc:
            LOGGER.warning("telegram retry-page reply failed: %s", exc)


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
