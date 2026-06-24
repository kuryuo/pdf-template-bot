"""Локальная генерация PDF/PNG без Telegram-бота."""

from __future__ import annotations

import argparse
from pathlib import Path

from bot import CardDraft, build_pdf_stem, render_pdf, render_template_image
from template_config import OUTPUT_DIR


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Собрать PDF или PNG из шаблона локально.")
    parser.add_argument("image", type=Path, help="Путь к картинке (JPG/PNG)")
    parser.add_argument("title", help="Заголовок карточки")
    parser.add_argument(
        "--text",
        default="-",
        help="Текст карточки или '-' чтобы прочитать из stdin",
    )
    parser.add_argument(
        "--text-file",
        type=Path,
        help="Файл с основным текстом (удобно для длинного lorem ipsum)",
    )
    parser.add_argument(
        "--format",
        choices=("pdf", "png"),
        default="pdf",
        help="Формат результата (по умолчанию: pdf)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Куда сохранить файл (по умолчанию: generated/preview.pdf или .png)",
    )
    return parser.parse_args()


def read_text(args: argparse.Namespace) -> str:
    if args.text_file is not None:
        return args.text_file.read_text(encoding="utf-8").strip()

    if args.text != "-":
        return args.text

    import sys

    if sys.stdin.isatty():
        raise SystemExit("Укажите --text, --text-file или передайте текст через pipe.")
    return sys.stdin.read().strip()


def main() -> None:
    args = parse_args()
    image_path = args.image.expanduser().resolve()
    if not image_path.exists():
        raise SystemExit(f"Картинка не найдена: {image_path}")

    text = read_text(args)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.format == "png":
        output = args.output or (OUTPUT_DIR / f"{build_pdf_stem([CardDraft(image_path, args.title, text)])}.png")
        render_template_image(image_path, args.title, text).save(output)
    else:
        cards = [CardDraft(image_path=image_path, title=args.title, text=text)]
        pdf_path = render_pdf(cards, chat_id=0)
        output = args.output or pdf_path
        if output != pdf_path:
            output.write_bytes(pdf_path.read_bytes())
            pdf_path.unlink(missing_ok=True)

    print(output)


if __name__ == "__main__":
    main()
