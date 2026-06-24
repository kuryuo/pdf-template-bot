from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
OUTPUT_DIR = BASE_DIR / "generated"
TEMP_DIR = BASE_DIR / "tmp"

HEADER_IMAGE = ASSETS_DIR / "header.png"
TEMPLATE_IMAGE = ASSETS_DIR / "template.png"
RUBIK_FONT = FONTS_DIR / "Rubik.ttf"

PAGE_WIDTH = 2481
PAGE_HEIGHT = 1749
PDF_DPI = 144

BACKGROUND_COLOR = "#5a5a5a"
HEADER_FALLBACK_COLOR = "#1f2937"
HEADER_TEXT_COLOR = "#ffffff"
CARD_COLOR = "#ffffff"
BORDER_COLOR = "#222222"
TEXT_COLOR = "#111827"
MUTED_TEXT_COLOR = "#6b7280"

HEADER_HEIGHT = 98


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int


PAGE_BOX = Box(x=0, y=0, width=2481, height=1749)
HEADER_BOX = Box(x=0, y=0, width=2481, height=337)
IMAGE_BOX = Box(x=67, y=421, width=1215, height=1215)
TEXT_BOX = Box(x=1370, y=430, width=1091, height=1280)

IMAGE_RADIUS = 180
TEXT_PADDING = 0
TITLE_FONT_SIZE = 86
TITLE_LINE_SPACING = 12
TITLE_BODY_GAP = 36
TEXT_FONT_SIZE = 72
TEXT_LINE_SPACING = 16

HEADER_TITLE = "СТАТИЧНАЯ ШАПКА"
HEADER_SUBTITLE = "замени assets/header.png на финальный макет"
