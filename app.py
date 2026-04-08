from __future__ import annotations

from io import BytesIO
from typing import Iterable

from flask import Flask, render_template, request, send_file
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024


def parse_pages(pages_raw: str, total_pages: int) -> list[int]:
    pages_raw = (pages_raw or "").strip().lower()
    if pages_raw in {"", "last", "последняя", "последняя страница"}:
        return [total_pages - 1]
    if pages_raw in {"all", "все", "all pages"}:
        return list(range(total_pages))

    result: set[int] = set()
    for chunk in pages_raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            left, right = chunk.split("-", 1)
            start = int(left)
            end = int(right)
            if start <= 0 or end <= 0:
                raise ValueError("Номера страниц должны быть больше 0.")
            if start > end:
                raise ValueError("Диапазон страниц должен быть от меньшего к большему.")
            for page_number in range(start, end + 1):
                if page_number > total_pages:
                    raise ValueError(f"Страница {page_number} не существует.")
                result.add(page_number - 1)
        else:
            page_number = int(chunk)
            if page_number <= 0:
                raise ValueError("Номера страниц должны быть больше 0.")
            if page_number > total_pages:
                raise ValueError(f"Страница {page_number} не существует.")
            result.add(page_number - 1)

    if not result:
        raise ValueError("Не удалось распознать страницы.")
    return sorted(result)


def clamp_percent(value: str, field_name: str) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name}: нужно число от 0 до 100.") from exc
    if numeric < 0 or numeric > 100:
        raise ValueError(f"{field_name}: должно быть в диапазоне 0..100.")
    return numeric


def build_overlay_page(
    page_width: float,
    page_height: float,
    stamp_img_bytes: bytes,
    x_percent: float,
    y_percent: float,
    stamp_width_percent: float,
) -> BytesIO:
    with Image.open(BytesIO(stamp_img_bytes)) as img:
        img = img.convert("RGBA")
        img_w, img_h = img.size
        aspect = img_h / img_w if img_w else 1.0

        target_w = page_width * (stamp_width_percent / 100.0)
        target_h = target_w * aspect
        x = page_width * (x_percent / 100.0)
        y = page_height * (y_percent / 100.0)

        # If the stamp would leave the page at the right/top borders,
        # shift it so the full image remains visible.
        if x + target_w > page_width:
            x = max(0.0, page_width - target_w)
        if y + target_h > page_height:
            y = max(0.0, page_height - target_h)

        overlay_stream = BytesIO()
        pdf_canvas = canvas.Canvas(overlay_stream, pagesize=(page_width, page_height))
        pdf_canvas.drawImage(
            ImageReader(img),
            x,
            y,
            width=target_w,
            height=target_h,
            mask="auto",
            preserveAspectRatio=True,
            anchor="sw",
        )
        pdf_canvas.save()
        overlay_stream.seek(0)
        return overlay_stream


def apply_stamp(
    pdf_bytes: bytes,
    stamp_img_bytes: bytes,
    target_pages: Iterable[int],
    x_percent: float,
    y_percent: float,
    stamp_width_percent: float,
) -> bytes:
    reader = PdfReader(BytesIO(pdf_bytes))
    writer = PdfWriter()

    target_page_set = set(target_pages)
    for page_index, page in enumerate(reader.pages):
        if page_index in target_page_set:
            page_width = float(page.mediabox.width)
            page_height = float(page.mediabox.height)
            overlay_stream = build_overlay_page(
                page_width=page_width,
                page_height=page_height,
                stamp_img_bytes=stamp_img_bytes,
                x_percent=x_percent,
                y_percent=y_percent,
                stamp_width_percent=stamp_width_percent,
            )
            overlay_page = PdfReader(overlay_stream).pages[0]
            page.merge_page(overlay_page)
        writer.add_page(page)

    output_stream = BytesIO()
    writer.write(output_stream)
    output_stream.seek(0)
    return output_stream.read()


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/stamp")
def stamp():
    pdf_file = request.files.get("pdf_file")
    stamp_file = request.files.get("stamp_file")
    pages_raw = request.form.get("pages", "last")
    x_percent = request.form.get("x_percent", "75")
    y_percent = request.form.get("y_percent", "5")
    stamp_width_percent = request.form.get("stamp_width_percent", "20")

    if not pdf_file or not stamp_file:
        return render_template("index.html", error="Загрузите PDF и изображение печати.")
    if not pdf_file.filename.lower().endswith(".pdf"):
        return render_template("index.html", error="Первый файл должен быть PDF.")

    try:
        x_percent_value = clamp_percent(x_percent, "X")
        y_percent_value = clamp_percent(y_percent, "Y")
        stamp_width_percent_value = clamp_percent(stamp_width_percent, "Размер печати")
        if stamp_width_percent_value == 0:
            raise ValueError("Размер печати не может быть 0.")

        pdf_bytes = pdf_file.read()
        stamp_bytes = stamp_file.read()
        reader_for_count = PdfReader(BytesIO(pdf_bytes))
        total_pages = len(reader_for_count.pages)
        page_indexes = parse_pages(pages_raw, total_pages)
        result_pdf = apply_stamp(
            pdf_bytes=pdf_bytes,
            stamp_img_bytes=stamp_bytes,
            target_pages=page_indexes,
            x_percent=x_percent_value,
            y_percent=y_percent_value,
            stamp_width_percent=stamp_width_percent_value,
        )
    except Exception as exc:
        return render_template("index.html", error=f"Ошибка: {exc}")

    return send_file(
        BytesIO(result_pdf),
        as_attachment=True,
        download_name="stamped.pdf",
        mimetype="application/pdf",
    )


if __name__ == "__main__":
    app.run(debug=True)
