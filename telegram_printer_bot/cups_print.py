from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from pypdf import PdfReader, PdfWriter

from .settings import PrintSettings


@dataclass(frozen=True)
class PrintFailure(Exception):
    message: str
    details: str | None = None

    def __str__(self) -> str:
        return self.message if self.details is None else f"{self.message}: {self.details}"


@dataclass(frozen=True)
class SubmittedJob:
    job_id: str
    pages: list[int]
    pdf_path: Path


def _run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            args=args,
            returncode=124,
            stdout=exc.stdout or "",
            stderr=f"Command timed out after {timeout}s: {' '.join(args)}",
        )


def printer_available(printer_name: str) -> tuple[bool, str | None]:
    proc = _run(["lpstat", "-p", printer_name, "-l"])
    text = (proc.stdout + proc.stderr).strip()
    lowered = text.lower()
    if proc.returncode != 0:
        return False, text or "CUPS did not report the printer."
    unavailable_markers = (
        "disabled",
        "not connected",
        "offline",
        "turned off",
        "unplugged",
        "unable to locate printer",
        "waiting for printer to become available",
    )
    if any(marker in lowered for marker in unavailable_markers):
        return False, text

    uri_proc = _run(["lpstat", "-v", printer_name])
    uri_text = (uri_proc.stdout + uri_proc.stderr).strip()
    match = re.search(r":\s*(\S+)", uri_text)
    if match and match.group(1).startswith("usb://"):
        configured_uri = unquote(match.group(1)).split("?", 1)[0].lower()
        visible = _run(["lpinfo", "-v"], timeout=8)
        visible_text = unquote((visible.stdout + visible.stderr)).lower()
        if visible.returncode == 124:
            usb = _run(["lsusb"], timeout=5)
            usb_text = (usb.stdout + usb.stderr).lower()
            if "hewlett" not in usb_text and " hp " not in f" {usb_text} " and "03f0:" not in usb_text:
                return False, "The printer USB device is not visible to the Raspberry Pi."
            return False, visible_text or uri_text or text
        if configured_uri not in visible_text:
            usb = _run(["lsusb"], timeout=5)
            usb_text = (usb.stdout + usb.stderr).lower()
            if "hewlett" not in usb_text and " hp " not in f" {usb_text} " and "03f0:" not in usb_text:
                return False, "The printer USB device is not visible to the Raspberry Pi."
            return False, "The printer USB device is not visible to CUPS."
    return True, text


def explain_printer_problem(status_text: str | None) -> str:
    if not status_text:
        return "The printer appears to be turned off."
    lowered = status_text.lower()
    if "media-empty" in lowered or "out of paper" in lowered or "paper" in lowered and "empty" in lowered:
        return "The printer appears to be out of paper."
    if "toner" in lowered:
        return "The printer is reporting a toner problem."
    if "door" in lowered or "cover" in lowered:
        return "The printer is reporting an open door or cover."
    if "jam" in lowered:
        return "The printer is reporting a paper jam."
    return "The printer appears to be turned off or unavailable."


def pdf_page_count(pdf_path: Path) -> int:
    return len(PdfReader(str(pdf_path)).pages)


def write_pdf_subset(source_pdf: Path, pages: list[int], output_pdf: Path) -> None:
    reader = PdfReader(str(source_pdf))
    writer = PdfWriter()
    for page_number in pages:
        if 1 <= page_number <= len(reader.pages):
            writer.add_page(reader.pages[page_number - 1])
    with output_pdf.open("wb") as handle:
        writer.write(handle)


def manual_duplex_passes(page_count: int) -> tuple[list[int], list[int]]:
    first = list(range(1, page_count + 1, 2))
    second = list(range(page_count if page_count % 2 == 0 else page_count - 1, 0, -2))
    return first, second


def submit_pdf(
    printer_name: str,
    pdf_path: Path,
    settings: PrintSettings,
    work_dir: Path,
    pages: list[int] | None = None,
) -> SubmittedJob:
    selected_pages = pages or list(range(1, pdf_page_count(pdf_path) + 1))
    if not selected_pages:
        raise PrintFailure("No pages remain to print.")

    output_pdf = work_dir / f"print-{int(time.time() * 1000)}.pdf"
    write_pdf_subset(pdf_path, selected_pages, output_pdf)

    args = [
        "lp",
        "-d",
        printer_name,
        "-n",
        str(settings.copies),
        "-o",
        f"media={settings.paper}",
    ]
    if settings.fit_to_page:
        args.extend(["-o", "fit-to-page"])
    args.append(str(output_pdf))

    proc = _run(args, timeout=60)
    text = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        raise PrintFailure("CUPS rejected the print job.", text or None)

    match = re.search(r"request id is\s+(\S+)", text)
    job_id = match.group(1) if match else text
    return SubmittedJob(job_id=job_id, pages=selected_pages, pdf_path=output_pdf)


def job_failed(job_id: str) -> tuple[bool, str | None]:
    proc = _run(["lpstat", "-W", "not-completed", "-l"])
    text = (proc.stdout + proc.stderr).strip()
    if job_id not in text:
        return False, None
    lowered = text.lower()
    failure_markers = ("held", "stopped", "aborted", "canceled", "error", "filter failed")
    return any(marker in lowered for marker in failure_markers), text
