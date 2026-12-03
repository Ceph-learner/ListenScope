"""Pure helpers for Windows 11 Snap Layout hit-testing (no ctypes)."""

from __future__ import annotations

from typing import Sequence

HTCLIENT = 1
HTCAPTION = 2
HTMAXBUTTON = 9
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17


def logical_rect_to_device(rect, dpr: float) -> tuple[int, int, int, int]:
    """Scale a logical QRect-like (x, y, w, h) to device pixels using round."""
    x = int(round(rect.x() * dpr))
    y = int(round(rect.y() * dpr))
    w = int(round(rect.width() * dpr))
    h = int(round(rect.height() * dpr))
    return (x, y, w, h)


def _point_in_rect(x: int, y: int, rect: Sequence[int]) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def snap_hit_test(
    x_px: int,
    y_px: int,
    width_px: int,
    height_px: int,
    max_button_rect_px: Sequence[int],
    *,
    border_px: int = 7,
) -> int:
    """Return Win32 WM_NCHITTEST codes for a point in device pixels."""
    if _point_in_rect(x_px, y_px, max_button_rect_px):
        return HTMAXBUTTON

    left = x_px < border_px
    right = x_px >= width_px - border_px
    top = y_px < border_px
    bottom = y_px >= height_px - border_px

    if top and left:
        return HTTOPLEFT
    if top and right:
        return HTTOPRIGHT
    if bottom and left:
        return HTBOTTOMLEFT
    if bottom and right:
        return HTBOTTOMRIGHT
    if left:
        return HTLEFT
    if right:
        return HTRIGHT
    if top:
        return HTTOP
    if bottom:
        return HTBOTTOM

    if y_px < 48:
        return HTCAPTION

    return HTCLIENT