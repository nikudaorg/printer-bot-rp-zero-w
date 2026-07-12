from __future__ import annotations

from typing import Any


RU_PREFIXES = ("ru",)


TEXT: dict[str, dict[str, str]] = {
    "en": {
        "cmd_start": "Show printer bot status",
        "cmd_adduser": "Owner only: allow a Telegram user ID",
        "not_allowed": "You do not have permission to use this printer bot.",
        "start": "Send a PDF, image, text file, or DOCX to print.\n\nCurrent settings:\n{settings}",
        "owner_only": "Only the owner can add print users.",
        "adduser_usage": "Usage: /adduser <telegram_user_id>",
        "user_added": "User {user_id} can now print.",
        "send_image_as_file": "Please send the image as a file or photo.",
        "preparing_file": "Preparing file...",
        "could_not_prepare": "Could not prepare the file: {error}",
        "unsupported_type": "Unsupported file type: {kind}",
        "cloud_upload": "Uploading DOCX to CloudConvert...",
        "cloud_status": "CloudConvert status: {status}",
        "cloud_download": "Downloading converted PDF...",
        "cloud_failed": "CloudConvert failed to convert the DOCX file.",
        "pages": "Pages",
        "print": "Print",
        "settings": "Settings",
        "cancel": "Cancel",
        "minus_copies": "- Copies",
        "plus_copies": "+ Copies",
        "manual_duplex": "Manual duplex: {state}",
        "fit_to_page": "Fit to page: {state}",
        "paper_next": "Paper: {paper} -> {next_paper}",
        "reset_defaults": "Reset to defaults",
        "back": "Back",
        "on": "on",
        "off": "off",
        "manual": "manual",
        "request_expired": "This button is too old. Send the file again if the action did not happen.",
        "request_missing": "This print request is no longer available. Send the file again.",
        "canceled": "Canceled.",
        "turn_on_retry": "{problem} Turn it on, then press Retry.",
        "submitted": "Submitted to printer: {job_id}",
        "job_failed": "Print job failed.\n\n{details}",
        "job_failed_problem": "Print job failed: {problem}\n\n{details}",
        "printer_failure": "The printer reported a failure.",
        "duplex_first_done": (
            "First side is printed.\n\n"
            "Take the whole output stack exactly as it came out. Put it back into the input tray "
            "with the printed side facing down and the top edge entering the printer first. "
            "The bot will now print the back sides in reverse order."
        ),
        "duplex_second": "Proceed with second side",
        "finished": "Print job finished or left the active CUPS queue.",
        "retry": "Retry",
        "retry_page": "Retry from specific page",
        "write_last_page": "Write the last page that was already printed.",
        "send_file": "Send a file to print.",
        "send_page_number": "Please send a page number.",
        "no_remaining_pages": "There are no remaining pages after that page number.",
        "copies": "Copies",
        "duplex": "Duplex",
        "paper": "Paper",
        "fit": "Fit",
        "different_defaults": "⚠️ Settings are different from the default ones.",
        "problem_off": "The printer appears to be turned off.",
        "problem_unavailable": "The printer appears to be turned off or unavailable.",
        "problem_usb": "The Raspberry Pi cannot see the printer over USB.",
        "problem_paper": "The printer appears to be out of paper.",
        "problem_toner": "The printer is reporting a toner problem.",
        "problem_cover": "The printer is reporting an open door or cover.",
        "problem_jam": "The printer is reporting a paper jam.",
    },
    "ru": {
        "cmd_start": "Показать состояние бота печати",
        "cmd_adduser": "Только владелец: разрешить пользователю печать",
        "not_allowed": "У вас нет разрешения на использование этого бота печати.",
        "start": "Отправьте PDF, изображение, текстовый файл или DOCX для печати.\n\nТекущие настройки:\n{settings}",
        "owner_only": "Только владелец может добавлять пользователей для печати.",
        "adduser_usage": "Использование: /adduser <telegram_user_id>",
        "user_added": "Пользователь {user_id} теперь может печатать.",
        "send_image_as_file": "Отправьте изображение как файл или фото.",
        "preparing_file": "Подготовка файла...",
        "could_not_prepare": "Не удалось подготовить файл: {error}",
        "unsupported_type": "Неподдерживаемый тип файла: {kind}",
        "cloud_upload": "Загружаю DOCX в CloudConvert...",
        "cloud_status": "Статус CloudConvert: {status}",
        "cloud_download": "Скачиваю преобразованный PDF...",
        "cloud_failed": "CloudConvert не смог преобразовать DOCX-файл.",
        "pages": "Страниц",
        "print": "Печать",
        "settings": "Настройки",
        "cancel": "Отмена",
        "minus_copies": "- Копии",
        "plus_copies": "+ Копии",
        "manual_duplex": "Ручная двусторонняя печать: {state}",
        "fit_to_page": "Подогнать к странице: {state}",
        "paper_next": "Бумага: {paper} -> {next_paper}",
        "reset_defaults": "Сбросить по умолчанию",
        "back": "Назад",
        "on": "вкл",
        "off": "выкл",
        "manual": "ручная",
        "request_expired": "Эта кнопка устарела. Отправьте файл заново, если действие не выполнилось.",
        "request_missing": "Этот запрос на печать больше недоступен. Отправьте файл заново.",
        "canceled": "Отменено.",
        "turn_on_retry": "{problem} Включите принтер и нажмите «Повторить».",
        "submitted": "Отправлено на принтер: {job_id}",
        "job_failed": "Задание печати завершилось с ошибкой.\n\n{details}",
        "job_failed_problem": "Задание печати завершилось с ошибкой: {problem}\n\n{details}",
        "printer_failure": "Принтер сообщил об ошибке.",
        "duplex_first_done": (
            "Первая сторона напечатана.\n\n"
            "Возьмите всю стопку листов ровно в том порядке, в котором она вышла. Положите ее обратно "
            "в лоток напечатанной стороной вниз, верхним краем вперед в принтер. "
            "Теперь бот напечатает обратные стороны в обратном порядке."
        ),
        "duplex_second": "Печатать вторую сторону",
        "finished": "Задание напечатано или вышло из активной очереди CUPS.",
        "retry": "Повторить",
        "retry_page": "Повторить с конкретной страницы",
        "write_last_page": "Напишите номер последней уже напечатанной страницы.",
        "send_file": "Отправьте файл для печати.",
        "send_page_number": "Отправьте номер страницы.",
        "no_remaining_pages": "После этой страницы больше нечего печатать.",
        "copies": "Копии",
        "duplex": "Двусторонняя",
        "paper": "Бумага",
        "fit": "Подгонка",
        "different_defaults": "⚠️ Настройки отличаются от настроек по умолчанию.",
        "problem_off": "Похоже, принтер выключен.",
        "problem_unavailable": "Похоже, принтер выключен или недоступен.",
        "problem_usb": "Raspberry Pi не видит принтер по USB.",
        "problem_paper": "Похоже, в принтере закончилась бумага.",
        "problem_toner": "Принтер сообщает о проблеме с тонером.",
        "problem_cover": "Принтер сообщает, что открыта дверца или крышка.",
        "problem_jam": "Принтер сообщает о замятии бумаги.",
    },
}


def language_for_user(user: Any | None) -> str:
    code = (user.language_code if user else "") or ""
    normalized = code.lower().replace("_", "-")
    return "ru" if normalized.startswith(RU_PREFIXES) else "en"


def t(lang: str, key: str, **kwargs: object) -> str:
    template = TEXT.get(lang, TEXT["en"]).get(key, TEXT["en"][key])
    return template.format(**kwargs)
