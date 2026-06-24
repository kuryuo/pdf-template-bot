import json
import mimetypes
import os
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont, ImageOps

from template_config import (
    BACKGROUND_COLOR,
    BORDER_COLOR,
    CARD_COLOR,
    HEADER_FALLBACK_COLOR,
    HEADER_HEIGHT,
    HEADER_IMAGE,
    HEADER_BOX,
    HEADER_SUBTITLE,
    HEADER_TEXT_COLOR,
    HEADER_TITLE,
    IMAGE_BOX,
    IMAGE_RADIUS,
    MUTED_TEXT_COLOR,
    PAGE_BOX,
    OUTPUT_DIR,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    PDF_DPI,
    RUBIK_FONT,
    TEMP_DIR,
    TEXT_BOX,
    TEXT_COLOR,
    TEXT_FONT_SIZE,
    TEXT_LINE_SPACING,
    TEXT_PADDING,
    TEMPLATE_IMAGE,
    TITLE_BODY_GAP,
    TITLE_FONT_SIZE,
    TITLE_LINE_SPACING,
)


ENV_PATH = Path(__file__).resolve().parent / ".env"
MAX_TELEGRAM_RETRIES = 3
ONE_CARD_LABEL = "1 карточка"
TWO_CARDS_LABEL = "2 карточки на A4"


@dataclass
class CardDraft:
    image_path: Path
    title: str
    text: str


@dataclass
class UserDraft:
    step: str = "mode"
    target_cards: int = 0
    cards: list[CardDraft] = field(default_factory=list)
    current_image_path: Path | None = None
    current_title: str | None = None


drafts: dict[int, UserDraft] = {}


def load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def require_token() -> str:
    load_env_file(ENV_PATH)
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or token == "1234567890:replace_me":
        raise RuntimeError("Add BOT_TOKEN to .env or environment variables.")
    return token


class TelegramAPI:
    def __init__(self, token: str) -> None:
        self.token = token
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.file_url = f"https://api.telegram.org/file/bot{token}"

    def request(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/{method}"
        data = urllib.parse.urlencode(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(f"Telegram API error: {result}")
        return result["result"]

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        self.request("sendMessage", payload)

    def send_document(self, chat_id: int, file_path: Path, caption: str) -> None:
        self.multipart_request(
            "sendDocument",
            fields={"chat_id": str(chat_id), "caption": caption},
            files={"document": file_path},
        )

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": 30, "allowed_updates": json.dumps(["message"])}
        if offset is not None:
            payload["offset"] = offset
        return self.request("getUpdates", payload)

    def get_file_path(self, file_id: str) -> str:
        result = self.request("getFile", {"file_id": file_id})
        return result["file_path"]

    def download_file(self, file_path: str, destination: Path) -> None:
        url = f"{self.file_url}/{file_path}"
        with urllib.request.urlopen(url, timeout=60) as response:
            destination.write_bytes(response.read())

    def multipart_request(
        self,
        method: str,
        fields: dict[str, str],
        files: dict[str, Path],
    ) -> dict[str, Any]:
        boundary = f"----pdf-template-bot-{uuid4().hex}"
        body = bytearray()

        for name, value in fields.items():
            body.extend(f"--{boundary}\r\n".encode())
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
            body.extend(value.encode("utf-8"))
            body.extend(b"\r\n")

        for name, file_path in files.items():
            filename = file_path.name
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            body.extend(f"--{boundary}\r\n".encode())
            body.extend(
                (
                    f'Content-Disposition: form-data; name="{name}"; '
                    f'filename="{filename}"\r\n'
                ).encode()
            )
            body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
            body.extend(file_path.read_bytes())
            body.extend(b"\r\n")

        body.extend(f"--{boundary}--\r\n".encode())

        req = urllib.request.Request(
            f"{self.base_url}/{method}",
            data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=90) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(f"Telegram API error: {result}")
        return result["result"]


def ensure_dirs() -> None:
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def sanitize_filename_part(text: str, max_length: int = 80) -> str:
    cleaned = "".join(" " if char in INVALID_FILENAME_CHARS else char for char in text)
    cleaned = " ".join(cleaned.split()).strip().rstrip(".")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned or "без названия"


def build_pdf_stem(cards: list[CardDraft]) -> str:
    titles = [sanitize_filename_part(card.title) for card in cards]
    if not titles:
        return "без названия"
    if len(titles) == 1:
        return titles[0]
    return " и ".join(titles)


def resolve_pdf_path(cards: list[CardDraft]) -> Path:
    stem = build_pdf_stem(cards)
    candidate = OUTPUT_DIR / f"{stem}.pdf"
    if not candidate.exists():
        return candidate

    index = 2
    while True:
        numbered = OUTPUT_DIR / f"{stem} ({index}).pdf"
        if not numbered.exists():
            return numbered
        index += 1


def find_font(bold: bool = False) -> str | None:
    candidates = [
        os.getenv("TEMPLATE_FONT"),
        RUBIK_FONT,
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibrib.ttf" if bold else r"C:\Windows\Fonts\calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = find_font(bold=bold)
    if font_path:
        font = ImageFont.truetype(font_path, size=size)
        if Path(font_path) == RUBIK_FONT and hasattr(font, "set_variation_by_axes"):
            font.set_variation_by_axes([700 if bold else 400])
        return font
    return ImageFont.load_default()


def draw_rounded_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    fill: str | None,
    outline: str | None = None,
    radius: int = 18,
    width: int = 2,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def render_header(canvas: Image.Image) -> None:
    draw = ImageDraw.Draw(canvas)
    if HEADER_IMAGE.exists():
        header = Image.open(HEADER_IMAGE).convert("RGB")
        header = ImageOps.fit(
            header,
            (HEADER_BOX.width, HEADER_BOX.height),
            method=Image.Resampling.LANCZOS,
        )
        canvas.paste(header, (HEADER_BOX.x, HEADER_BOX.y))
        return

    draw.rectangle(
        (
            HEADER_BOX.x,
            HEADER_BOX.y,
            HEADER_BOX.x + HEADER_BOX.width,
            HEADER_BOX.y + HEADER_BOX.height,
        ),
        fill=HEADER_FALLBACK_COLOR,
    )
    title_font = load_font(52, bold=True)
    subtitle_font = load_font(28)
    draw.text((HEADER_BOX.x + 60, HEADER_BOX.y + 22), HEADER_TITLE, fill=HEADER_TEXT_COLOR, font=title_font)
    draw.text((HEADER_BOX.x + 60, HEADER_BOX.y + 68), HEADER_SUBTITLE, fill="#d1d5db", font=subtitle_font)


def paste_user_image(canvas: Image.Image, image_path: Path) -> None:
    draw = ImageDraw.Draw(canvas)
    left = IMAGE_BOX.x
    top = IMAGE_BOX.y
    right = IMAGE_BOX.x + IMAGE_BOX.width
    bottom = IMAGE_BOX.y + IMAGE_BOX.height

    has_template_frame = TEMPLATE_IMAGE.exists()
    if not has_template_frame:
        draw_rounded_rect(
            draw,
            (left, top, right, bottom),
            CARD_COLOR,
            BORDER_COLOR,
            radius=IMAGE_RADIUS,
            width=1,
        )

    source = Image.open(image_path).convert("RGB")
    inset = 0
    inner_size = (IMAGE_BOX.width - inset * 2, IMAGE_BOX.height - inset * 2)
    fitted = ImageOps.fit(
        source,
        inner_size,
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )

    mask = Image.new("L", inner_size, 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        (0, 0, inner_size[0], inner_size[1]),
        radius=max(0, IMAGE_RADIUS - inset),
        fill=255,
    )
    canvas.paste(fitted, (left + inset, top + inset), mask)
    if not has_template_frame:
        draw_rounded_rect(
            draw,
            (left, top, right, bottom),
            fill=None,
            outline=BORDER_COLOR,
            radius=IMAGE_RADIUS,
            width=1,
        )


def wrap_text_by_pixels(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    lines: list[str] = []

    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue

        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            bbox = draw.textbbox((0, 0), candidate, font=font)
            if bbox[2] - bbox[0] <= max_width:
                current = candidate
                continue

            if current:
                lines.append(current)

            if draw.textbbox((0, 0), word, font=font)[2] <= max_width:
                current = word
            else:
                current = ""
                for chunk in textwrap.wrap(word, width=18, break_long_words=True):
                    lines.append(chunk)

        if current:
            lines.append(current)

    return lines


def draw_text_box(canvas: Image.Image, title: str, text: str) -> None:
    draw = ImageDraw.Draw(canvas)
    left = TEXT_BOX.x
    top = TEXT_BOX.y
    right = TEXT_BOX.x + TEXT_BOX.width
    bottom = TEXT_BOX.y + TEXT_BOX.height

    font_size = TEXT_FONT_SIZE
    available_width = TEXT_BOX.width - TEXT_PADDING * 2
    available_height = TEXT_BOX.height - TEXT_PADDING * 2

    while font_size >= 18:
        title_font_size = max(22, font_size + (TITLE_FONT_SIZE - TEXT_FONT_SIZE))
        title_font = load_font(title_font_size, bold=True)
        font = load_font(font_size)
        title_lines = wrap_text_by_pixels(title, title_font, available_width)
        lines = wrap_text_by_pixels(text, font, available_width)
        title_height = len(title_lines) * (title_font_size + TITLE_LINE_SPACING)
        body_height = len(lines) * (font_size + TEXT_LINE_SPACING)
        total_height = title_height + TITLE_BODY_GAP + body_height
        if total_height <= available_height:
            break
        font_size -= 2

    y = top + TEXT_PADDING
    for line in title_lines:
        if y + title_font_size > bottom - TEXT_PADDING:
            draw.text((left + TEXT_PADDING, y), "...", fill=MUTED_TEXT_COLOR, font=title_font)
            return
        draw.text((left + TEXT_PADDING, y), line, fill=TEXT_COLOR, font=title_font)
        y += title_font_size + TITLE_LINE_SPACING

    y += TITLE_BODY_GAP
    for line in lines:
        line_height = font_size + TEXT_LINE_SPACING
        if y + font_size > bottom - TEXT_PADDING:
            draw.text((left + TEXT_PADDING, y), "...", fill=MUTED_TEXT_COLOR, font=font)
            break
        draw.text((left + TEXT_PADDING, y), line, fill=TEXT_COLOR, font=font)
        y += line_height


def render_template_image(image_path: Path, title: str, text: str) -> Image.Image:
    if TEMPLATE_IMAGE.exists():
        canvas = Image.open(TEMPLATE_IMAGE).convert("RGB")
        canvas = ImageOps.fit(canvas, (PAGE_WIDTH, PAGE_HEIGHT), method=Image.Resampling.LANCZOS)
    else:
        canvas = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT), BACKGROUND_COLOR)
        draw = ImageDraw.Draw(canvas)
        draw.rectangle(
            (
                PAGE_BOX.x,
                PAGE_BOX.y,
                PAGE_BOX.x + PAGE_BOX.width,
                PAGE_BOX.y + PAGE_BOX.height,
            ),
            fill=CARD_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        render_header(canvas)
    paste_user_image(canvas, image_path)
    draw_text_box(canvas, title, text)
    return canvas


def render_pdf(cards: list[CardDraft], chat_id: int) -> Path:
    ensure_dirs()
    templates = [
        render_template_image(card.image_path, card.title, card.text)
        for card in cards
    ]
    page = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT * len(templates)), BACKGROUND_COLOR)

    for index, template in enumerate(templates):
        page.paste(template, (0, PAGE_HEIGHT * index))

    pdf_path = resolve_pdf_path(cards)
    preview_path = pdf_path.with_suffix(".png")
    page.save(preview_path)
    page.save(pdf_path, "PDF", resolution=PDF_DPI)
    preview_path.unlink(missing_ok=True)
    return pdf_path


def extract_photo_file_id(message: dict[str, Any]) -> str | None:
    photos = message.get("photo") or []
    if photos:
        return photos[-1]["file_id"]

    document = message.get("document")
    if document and str(document.get("mime_type", "")).startswith("image/"):
        return document["file_id"]

    return None


def mode_keyboard() -> dict[str, Any]:
    return {
        "keyboard": [[{"text": ONE_CARD_LABEL}], [{"text": TWO_CARDS_LABEL}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def remove_keyboard() -> dict[str, Any]:
    return {"remove_keyboard": True}


def parse_card_count(text: str) -> int | None:
    normalized = text.lower().replace("ё", "е").strip()
    if normalized in {"1", "одна", "одну", "1 карточка", "одна карточка"}:
        return 1
    if normalized in {"2", "две", "два", "2 карточки", "2 карточки на a4", "две карточки"}:
        return 2
    return None


def cleanup_draft(chat_id: int) -> None:
    draft = drafts.pop(chat_id, None)
    if not draft:
        return

    if draft.current_image_path:
        draft.current_image_path.unlink(missing_ok=True)
    for card in draft.cards:
        card.image_path.unlink(missing_ok=True)


def reset_current_card(draft: UserDraft) -> None:
    draft.current_image_path = None
    draft.current_title = None


def handle_message(api: TelegramAPI, message: dict[str, Any]) -> None:
    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    if text in {"/start", "/new"}:
        cleanup_draft(chat_id)
        drafts[chat_id] = UserDraft(step="mode")
        api.send_message(
            chat_id,
            "Привет! Что делаем?",
            reply_markup=mode_keyboard(),
        )
        return

    if text == "/cancel":
        cleanup_draft(chat_id)
        api.send_message(
            chat_id,
            "Ок, черновик сброшен. Чтобы начать заново, отправь /new.",
            reply_markup=remove_keyboard(),
        )
        return

    draft = drafts.setdefault(chat_id, UserDraft(step="mode"))

    if draft.step == "mode":
        target_cards = parse_card_count(text)
        if target_cards is None:
            api.send_message(
                chat_id,
                "Выбери, пожалуйста: сделать одну карточку или две карточки на A4.",
                reply_markup=mode_keyboard(),
            )
            return

        draft.target_cards = target_cards
        draft.cards.clear()
        reset_current_card(draft)
        draft.step = "photo"
        if target_cards == 1:
            api.send_message(
                chat_id,
                "Сделаем одну карточку. Начнем с картинки.",
                reply_markup=remove_keyboard(),
            )
        else:
            api.send_message(
                chat_id,
                "Сделаем две карточки на одном A4. Начнем с картинки для первой карточки.",
                reply_markup=remove_keyboard(),
            )
        return

    if draft.step == "photo":
        file_id = extract_photo_file_id(message)
        if not file_id:
            api.send_message(chat_id, "Сначала пришли фото или файл-картинку.")
            return

        ensure_dirs()
        file_path = api.get_file_path(file_id)
        suffix = Path(file_path).suffix or ".jpg"
        local_path = TEMP_DIR / f"{chat_id}_{uuid4().hex}{suffix}"
        api.download_file(file_path, local_path)

        try:
            with Image.open(local_path) as image:
                image.verify()
        except Exception:
            local_path.unlink(missing_ok=True)
            api.send_message(chat_id, "Не получилось прочитать картинку. Пришли JPG или PNG.")
            return

        draft.current_image_path = local_path
        draft.step = "title"
        api.send_message(chat_id, "Картинку получил. Теперь пришли название.")
        return

    if draft.step == "title":
        if not text:
            api.send_message(chat_id, "Пришли название обычным сообщением.")
            return

        draft.current_title = text
        draft.step = "text"
        api.send_message(chat_id, "Название получил. Теперь пришли основной текст.")
        return

    if draft.step == "text":
        if not text:
            api.send_message(chat_id, "Пришли текст обычным сообщением.")
            return

        if not draft.current_image_path:
            draft.step = "photo"
            api.send_message(chat_id, "Не нашел картинку в черновике. Пришли ее еще раз.")
            return

        if not draft.current_title:
            draft.step = "title"
            api.send_message(chat_id, "Не нашел название в черновике. Пришли название еще раз.")
            return

        draft.cards.append(
            CardDraft(
                image_path=draft.current_image_path,
                title=draft.current_title,
                text=text,
            )
        )
        reset_current_card(draft)

        if len(draft.cards) < draft.target_cards:
            draft.step = "photo"
            api.send_message(
                chat_id,
                "Чтобы сделать две карточки на A4, снова пришли картинку, название и текст для следующей карточки. Начнем с картинки.",
            )
            return

        api.send_message(chat_id, "Собираю PDF...")
        pdf_path = render_pdf(draft.cards, chat_id)
        api.send_document(
            chat_id,
            pdf_path,
            "Готово. PDF можно переслать или отправить через меню Telegram.",
        )

        cleanup_draft(chat_id)
        pdf_path.unlink(missing_ok=True)
        api.send_message(chat_id, "Чтобы сделать еще один PDF, пришли /new.")


def run_bot() -> None:
    token = require_token()
    api = TelegramAPI(token)
    offset: int | None = None
    ensure_dirs()
    print("Bot is running. Press Ctrl+C to stop.")

    while True:
        try:
            updates = api.get_updates(offset)
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message")
                if message:
                    handle_message(api, message)
        except KeyboardInterrupt:
            print("Bot stopped.")
            break
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"Network error: {error}. Retrying...")
            time.sleep(3)
        except Exception as error:
            print(f"Error: {error}")
            time.sleep(1)


if __name__ == "__main__":
    run_bot()
