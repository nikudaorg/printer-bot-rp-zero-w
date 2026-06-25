from __future__ import annotations

import asyncio
import mimetypes
import tempfile
from dataclasses import dataclass
from pathlib import Path
from textwrap import wrap

import httpx
from PIL import Image
from reportlab.lib.pagesizes import A4, LETTER
from reportlab.pdfgen import canvas

from .i18n import t


@dataclass(frozen=True)
class ConvertedDocument:
    pdf_path: Path
    original_name: str
    page_hint: str | None = None


class UnsupportedFileError(Exception):
    pass


def _paper_size(paper: str) -> tuple[float, float]:
    return LETTER if paper.upper() == "LETTER" else A4


async def convert_to_pdf(
    source_path: Path,
    original_name: str,
    work_dir: Path,
    paper: str,
    cloudconvert_api_key: str,
    lang: str,
    status_cb,
) -> ConvertedDocument:
    suffix = source_path.suffix.lower()
    output_path = work_dir / f"{source_path.stem}.pdf"

    if suffix == ".pdf":
        if source_path != output_path:
            output_path.write_bytes(source_path.read_bytes())
        return ConvertedDocument(output_path, original_name)

    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}:
        await asyncio.to_thread(_image_to_pdf, source_path, output_path)
        return ConvertedDocument(output_path, original_name)

    if suffix in {".txt", ".log", ".csv"}:
        await asyncio.to_thread(_text_to_pdf, source_path, output_path, paper)
        return ConvertedDocument(output_path, original_name)

    if suffix == ".docx":
        await _docx_to_pdf_cloudconvert(
            source_path,
            output_path,
            cloudconvert_api_key,
            lang,
            status_cb,
        )
        return ConvertedDocument(output_path, original_name)

    mime, _ = mimetypes.guess_type(original_name)
    raise UnsupportedFileError(t(lang, "unsupported_type", kind=suffix or mime or "unknown"))


def _image_to_pdf(source: Path, output: Path) -> None:
    with Image.open(source) as image:
        frames = []
        for frame_index in range(getattr(image, "n_frames", 1)):
            image.seek(frame_index)
            frame = image.convert("RGB")
            frames.append(frame.copy())
        first, rest = frames[0], frames[1:]
        first.save(output, "PDF", resolution=100.0, save_all=True, append_images=rest)


def _text_to_pdf(source: Path, output: Path, paper: str) -> None:
    page_width, page_height = _paper_size(paper)
    margin = 42
    line_height = 13
    max_chars = 96 if paper.upper() == "A4" else 88
    pdf = canvas.Canvas(str(output), pagesize=(page_width, page_height))
    pdf.setFont("Courier", 10)
    y = page_height - margin
    text = source.read_text(errors="replace")
    for raw_line in text.splitlines() or [""]:
        lines = wrap(raw_line, max_chars, replace_whitespace=False, drop_whitespace=False) or [""]
        for line in lines:
            if y < margin:
                pdf.showPage()
                pdf.setFont("Courier", 10)
                y = page_height - margin
            pdf.drawString(margin, y, line)
            y -= line_height
    pdf.save()


async def _docx_to_pdf_cloudconvert(
    source: Path,
    output: Path,
    api_key: str,
    lang: str,
    status_cb,
) -> None:
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=90) as client:
        await status_cb(t(lang, "cloud_upload"))
        create = await client.post(
            "https://api.cloudconvert.com/v2/jobs",
            headers=headers,
            json={
                "tasks": {
                    "import-file": {"operation": "import/upload"},
                    "convert-file": {
                        "operation": "convert",
                        "input": "import-file",
                        "input_format": "docx",
                        "output_format": "pdf",
                    },
                    "export-file": {"operation": "export/url", "input": "convert-file"},
                }
            },
        )
        create.raise_for_status()
        job = create.json()["data"]
        upload_task = next(task for task in job["tasks"] if task["name"] == "import-file")
        form = upload_task["result"]["form"]

        with source.open("rb") as handle:
            files = {"file": (source.name, handle)}
            data = form["parameters"]
            upload = await client.post(form["url"], data=data, files=files)
            upload.raise_for_status()

        job_id = job["id"]
        previous_status = None
        while True:
            poll = await client.get(f"https://api.cloudconvert.com/v2/jobs/{job_id}", headers=headers)
            poll.raise_for_status()
            job = poll.json()["data"]
            status = job["status"]
            if status != previous_status:
                await status_cb(t(lang, "cloud_status", status=status))
                previous_status = status
            if status == "finished":
                break
            if status == "error":
                raise RuntimeError(t(lang, "cloud_failed"))
            await asyncio.sleep(3)

        export_task = next(task for task in job["tasks"] if task["name"] == "export-file")
        file_url = export_task["result"]["files"][0]["url"]
        await status_cb(t(lang, "cloud_download"))
        async with client.stream("GET", file_url) as response:
            response.raise_for_status()
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                async for chunk in response.aiter_bytes():
                    tmp.write(chunk)
                temp_name = tmp.name
        Path(temp_name).replace(output)
