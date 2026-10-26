"""`studio-shorts <episode> [S01 ...] [-q h] [--cta "..."]`: a 1080x1920 clip per scene."""

from __future__ import annotations

from studio.model import FRAME_HEIGHT, FRAME_WIDTH

WIDTH, HEIGHT = 1080, 1920
PICTURE_Y = 860
TITLE_GAP = 220
CAPTION_GAP = 70
MARGIN = 70
FONT = "Noto Sans"
TITLE_SIZE, CAPTION_SIZE, CTA_SIZE = 62, 60, 76
CAPTION_CHARS = 24
DIM = "#6B7280"
CTA = "Watch the full video\non YouTube"
CTA_SECONDS = 3.0
JOBS = 4

PICTURE_TOP = PICTURE_Y - WIDTH // 2
PICTURE_BOTTOM = PICTURE_Y + WIDTH // 2
TITLE_TOP = PICTURE_TOP - TITLE_GAP
CAPTION_TOP = PICTURE_BOTTOM + CAPTION_GAP


def px_to_units_y(py: float) -> float:
    return FRAME_HEIGHT / 2 - py * FRAME_HEIGHT / HEIGHT


def safe_zones() -> dict[str, tuple[float, float, float, float]]:
    """Title and caption areas of the vertical clip in the 9:16 frame's Manim units."""
    w = FRAME_WIDTH["vertical"] / 2
    return {
        "title": (-w, px_to_units_y(PICTURE_TOP), w, FRAME_HEIGHT / 2),
        "caption": (-w, -FRAME_HEIGHT / 2, w, px_to_units_y(CAPTION_TOP)),
    }
