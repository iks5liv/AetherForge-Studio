"""AetherForge Studio — programmatic brand identity.

The module renders the application icon from pure vector primitives (no
external image assets are shipped with the project) at high resolution with
supersampling, then converts it into every icon container the supported
desktop systems consume:

* ``assets/app_icon.png`` — Linux launchers, window managers, generic use.
* ``assets/app_icon.ico`` — multi-resolution Windows 10/11 icon (16…256 px).
* ``assets/app_icon.icns`` — macOS app bundle / Dock icon (16…1024 px).

Everything is deterministic: deleting ``assets/app_icon.*`` and restarting the
application (or running ``python -m core.branding``) recreates the identical
icon.
"""

from __future__ import annotations

import logging
import math
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import platform_utils

LOGGER = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Brand constants (single source of truth for the whole application)
# ----------------------------------------------------------------------

APP_NAME = "AetherForge Studio"
APP_SHORT_NAME = "AetherForge"
APP_ORGANIZATION = "AetherForge"
APP_DIR_NAME = platform_utils.APP_FOLDER_NAME
APP_ID = "AetherForge.AetherForgeStudio.1"
APP_VERSION = "1.0.0"
APP_DESCRIPTION = "AetherForge Studio — AI Фото и Видео Студия (OpenCode Bridge)"
APP_WEBSITE = "https://aetherforge.app"

ICON_BASENAME = "app_icon"
ICON_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)
ICNS_SIZES: tuple[int, ...] = (16, 32, 64, 128, 256, 512, 1024)
MASTER_SIZE = 1024
SUPERSAMPLE = 3

# ICNS element types understood by macOS (PNG payloads are supported by every
# macOS release since 10.7, so no JPEG2000/ARGB legacy chunks are required).
_ICNS_TYPES: dict[int, bytes] = {
    16: b"icp4",
    32: b"icp5",
    64: b"icp6",
    128: b"ic07",
    256: b"ic08",
    512: b"ic09",
    1024: b"ic10",
}

# Windows 11 Fluent palette
OBSIDIAN = "#0F172A"
MIDNIGHT_INDIGO = "#1E1B4B"
NEON_BLUE = "#38BDF8"
NEON_INDIGO = "#818CF8"
NEON_TEAL = "#2DD4BF"

_ASSETS_DIRNAME = "assets"

_QICON_CACHE: dict[str, object] = {}


# ----------------------------------------------------------------------
# Locations
# ----------------------------------------------------------------------


def project_root() -> Path:
    """Return the application root (the folder that contains ``main.py``)."""

    return Path(__file__).resolve().parent.parent


def assets_dir(root: str | Path | None = None) -> Path:
    base = Path(root) if root else project_root()
    return base / _ASSETS_DIRNAME


def icon_png_path(root: str | Path | None = None) -> Path:
    return assets_dir(root) / f"{ICON_BASENAME}.png"


def icon_ico_path(root: str | Path | None = None) -> Path:
    return assets_dir(root) / f"{ICON_BASENAME}.ico"


def icon_icns_path(root: str | Path | None = None) -> Path:
    return assets_dir(root) / f"{ICON_BASENAME}.icns"


@dataclass(frozen=True)
class BrandAssets:
    """Result of :func:`ensure_icon_assets`."""

    png: Path
    ico: Path
    icns: Path
    created: bool
    sizes: tuple[int, ...]

    @property
    def native(self) -> Path:
        """The best icon container for the current operating system."""

        if platform_utils.is_windows() and self.ico.exists():
            return self.ico
        if platform_utils.is_macos() and self.icns.exists():
            return self.icns
        return self.png


# ----------------------------------------------------------------------
# Vector drawing
# ----------------------------------------------------------------------


def _qt():
    """Import Qt lazily so the brand constants stay dependency-free."""

    from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: F401
    from PySide6.QtGui import (  # noqa: F401
        QBrush,
        QColor,
        QImage,
        QLinearGradient,
        QPainter,
        QPainterPath,
        QPen,
        QRadialGradient,
    )

    return {
        "QPointF": QPointF,
        "QRectF": QRectF,
        "Qt": Qt,
        "QBrush": QBrush,
        "QColor": QColor,
        "QImage": QImage,
        "QLinearGradient": QLinearGradient,
        "QPainter": QPainter,
        "QPainterPath": QPainterPath,
        "QPen": QPen,
        "QRadialGradient": QRadialGradient,
    }


def _tinted(token: str, alpha: int, qt: dict):
    color = qt["QColor"](token)
    color.setAlpha(alpha)
    return color


def _hex_points(cx: float, cy: float, radius: float, start_deg: float, qt: dict):
    points = []
    for index in range(6):
        angle = math.radians(start_deg + index * 60.0)
        points.append(
            qt["QPointF"](
                cx + radius * math.cos(angle),
                cy + radius * math.sin(angle),
            )
        )
    return points


def _polygon_path(points, qt):
    path = qt["QPainterPath"]()
    path.moveTo(points[0])
    for point in points[1:]:
        path.lineTo(point)
    path.closeSubpath()
    return path


def _sparkle_path(cx: float, cy: float, radius: float, waist: float, qt):
    path = qt["QPainterPath"]()
    path.moveTo(cx, cy - radius)
    path.quadTo(cx + waist, cy - waist, cx + radius, cy)
    path.quadTo(cx + waist, cy + waist, cx, cy + radius)
    path.quadTo(cx - waist, cy + waist, cx - radius, cy)
    path.quadTo(cx - waist, cy - waist, cx, cy - radius)
    path.closeSubpath()
    return path


def _neon_pen(gradient, width: float, qt):
    pen = qt["QPen"](qt["QBrush"](gradient), width)
    pen.setJoinStyle(qt["Qt"].PenJoinStyle.RoundJoin)
    pen.setCapStyle(qt["Qt"].PenCapStyle.RoundCap)
    return pen


def _render_master(size: int = MASTER_SIZE, supersample: int = SUPERSAMPLE):
    """Render the icon at ``size`` pixels using ``supersample`` SSAA."""

    qt = _qt()
    QPointF = qt["QPointF"]
    QRectF = qt["QRectF"]
    Qt = qt["Qt"]
    QBrush = qt["QBrush"]
    QImage = qt["QImage"]
    QLinearGradient = qt["QLinearGradient"]
    QPainter = qt["QPainter"]
    QPainterPath = qt["QPainterPath"]
    QPen = qt["QPen"]
    QRadialGradient = qt["QRadialGradient"]

    factor = max(1, int(supersample))
    W = max(8, int(size) * factor)

    image = QImage(W, W, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # --------------------------------------------------------------
    # Geometry
    # --------------------------------------------------------------
    margin = W * 0.068
    rect = QRectF(margin, margin, W - margin * 2, W - margin * 2)
    radius = rect.width() * 0.235
    shell = QPainterPath()
    shell.addRoundedRect(rect, radius, radius)

    # --------------------------------------------------------------
    # 1. Squircle body: obsidian -> midnight indigo gradient
    # --------------------------------------------------------------
    base = QLinearGradient(rect.topLeft(), rect.bottomRight())
    base.setColorAt(0.0, qt["QColor"](OBSIDIAN))
    base.setColorAt(0.5, qt["QColor"]("#171A3B"))
    base.setColorAt(1.0, qt["QColor"](MIDNIGHT_INDIGO))
    painter.fillPath(shell, QBrush(base))

    highlight = QRadialGradient(
        QPointF(rect.left() + rect.width() * 0.27, rect.top() + rect.height() * 0.19),
        rect.width() * 0.95,
    )
    highlight.setColorAt(0.0, _tinted("#60A5FA", 105, qt))
    highlight.setColorAt(0.5, _tinted("#60A5FA", 22, qt))
    highlight.setColorAt(1.0, _tinted("#60A5FA", 0, qt))
    painter.fillPath(shell, QBrush(highlight))

    vignette = QRadialGradient(
        QPointF(rect.right() - rect.width() * 0.08, rect.bottom() + rect.height() * 0.06),
        rect.width() * 1.05,
    )
    vignette.setColorAt(0.0, _tinted("#05070F", 165, qt))
    vignette.setColorAt(0.6, _tinted("#05070F", 45, qt))
    vignette.setColorAt(1.0, _tinted("#05070F", 0, qt))
    painter.fillPath(shell, QBrush(vignette))

    # Glass sheen from the top edge
    sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.bottom()))
    sheen.setColorAt(0.0, _tinted("#FFFFFF", 46, qt))
    sheen.setColorAt(0.40, _tinted("#FFFFFF", 7, qt))
    sheen.setColorAt(1.0, _tinted("#FFFFFF", 0, qt))
    painter.fillPath(shell, QBrush(sheen))

    # --------------------------------------------------------------
    # 2. Prism / neural lens geometry
    # --------------------------------------------------------------
    center = QPointF(rect.center().x() + rect.width() * 0.012, rect.center().y() + rect.height() * 0.018)
    prism_radius = rect.width() * 0.265
    front = _hex_points(center.x(), center.y(), prism_radius, -90.0, qt)
    depth_x = -prism_radius * 0.36
    depth_y = -prism_radius * 0.32
    back = [
        QPointF(point.x() + depth_x, point.y() + depth_y) for point in front
    ]
    front_path = _polygon_path(front, qt)
    back_path = _polygon_path(back, qt)

    neon = QLinearGradient(
        QPointF(center.x() - prism_radius, center.y() - prism_radius),
        QPointF(center.x() + prism_radius, center.y() + prism_radius),
    )
    neon.setColorAt(0.0, qt["QColor"](NEON_BLUE))
    neon.setColorAt(0.5, qt["QColor"](NEON_INDIGO))
    neon.setColorAt(1.0, qt["QColor"](NEON_TEAL))

    # --------------------------------------------------------------
    # 3. Neon glow layer (blurred) — behind the crisp shapes
    # --------------------------------------------------------------
    glow = QImage(W, W, QImage.Format.Format_ARGB32_Premultiplied)
    glow.fill(Qt.GlobalColor.transparent)
    glow_painter = QPainter(glow)
    glow_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    glow_width = rect.width() * 0.05
    glow_painter.setPen(_neon_pen(neon, glow_width, qt))
    glow_painter.drawPath(back_path)
    glow_painter.drawPath(front_path)
    for index in range(6):
        glow_painter.drawLine(front[index], back[index])
    lens_center = center
    lens_outer = prism_radius * 0.44
    glow_painter.setPen(_neon_pen(neon, glow_width * 0.75, qt))
    glow_painter.drawEllipse(lens_center, lens_outer, lens_outer)
    glow_painter.end()

    blurred = _blur_image(glow, max(6, W // 190))
    painter.setOpacity(0.85)
    painter.drawImage(0, 0, blurred)
    painter.setOpacity(1.0)

    # --------------------------------------------------------------
    # 4. Solid prism body (3D)
    # --------------------------------------------------------------
    back_fill = QLinearGradient(
        QPointF(back[0].x(), back[0].y()),
        QPointF(back[3].x(), back[3].y()),
    )
    back_fill.setColorAt(0.0, _tinted("#0B1226", 236, qt))
    back_fill.setColorAt(1.0, _tinted("#111633", 244, qt))
    painter.fillPath(back_path, QBrush(back_fill))

    side_fill = QLinearGradient(
        QPointF(center.x(), center.y() - prism_radius),
        QPointF(center.x(), center.y() + prism_radius),
    )
    side_fill.setColorAt(0.0, _tinted("#1E2A55", 232, qt))
    side_fill.setColorAt(0.55, _tinted("#16203F", 236, qt))
    side_fill.setColorAt(1.0, _tinted("#101838", 238, qt))
    for index in range(6):
        nxt = (index + 1) % 6
        quad = _polygon_path(
            [front[index], front[nxt], back[nxt], back[index]],
            qt,
        )
        painter.fillPath(quad, QBrush(side_fill))
        painter.setPen(QPen(_tinted(NEON_INDIGO, 46, qt), max(1.0, rect.width() * 0.0024)))
        painter.drawPath(quad)

    front_fill = QLinearGradient(
        QPointF(front[0].x(), front[0].y()),
        QPointF(front[3].x(), front[3].y()),
    )
    front_fill.setColorAt(0.0, _tinted("#38BDF8", 62, qt))
    front_fill.setColorAt(0.5, _tinted("#818CF8", 40, qt))
    front_fill.setColorAt(1.0, _tinted("#2DD4BF", 58, qt))
    painter.fillPath(front_path, QBrush(front_fill))

    inner_glow = QRadialGradient(center, prism_radius * 0.95)
    inner_glow.setColorAt(0.0, _tinted("#FFFFFF", 52, qt))
    inner_glow.setColorAt(0.45, _tinted("#7DD3FC", 26, qt))
    inner_glow.setColorAt(1.0, _tinted("#7DD3FC", 0, qt))
    painter.fillPath(front_path, QBrush(inner_glow))

    # --------------------------------------------------------------
    # 5. Crisp neon edges
    # --------------------------------------------------------------
    painter.setPen(_neon_pen(neon, rect.width() * 0.0065, qt))
    painter.drawPath(back_path)
    painter.setPen(QPen(_tinted(NEON_INDIGO, 120, qt), rect.width() * 0.0042))
    for index in range(6):
        painter.drawLine(front[index], back[index])
    painter.setPen(_neon_pen(neon, rect.width() * 0.0085, qt))
    painter.drawPath(front_path)

    # --------------------------------------------------------------
    # 6. Neural lens core
    # --------------------------------------------------------------
    lens_radius = prism_radius * 0.44
    lens_disc = QRadialGradient(lens_center, lens_radius * 1.05)
    lens_disc.setColorAt(0.0, _tinted("#12203F", 224, qt))
    lens_disc.setColorAt(0.72, _tinted("#0C1730", 218, qt))
    lens_disc.setColorAt(1.0, _tinted("#0A1226", 150, qt))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(lens_disc))
    painter.drawEllipse(lens_center, lens_radius * 1.02, lens_radius * 1.02)

    core_glow = QRadialGradient(lens_center, lens_radius * 1.55)
    core_glow.setColorAt(0.0, _tinted(NEON_TEAL, 190, qt))
    core_glow.setColorAt(0.40, _tinted(NEON_BLUE, 72, qt))
    core_glow.setColorAt(1.0, _tinted(NEON_BLUE, 0, qt))
    painter.setBrush(QBrush(core_glow))
    painter.drawEllipse(lens_center, lens_radius * 1.55, lens_radius * 1.55)

    aperture = QLinearGradient(
        QPointF(lens_center.x() - lens_radius, lens_center.y() - lens_radius),
        QPointF(lens_center.x() + lens_radius, lens_center.y() + lens_radius),
    )
    aperture.setColorAt(0.0, qt["QColor"](NEON_BLUE))
    aperture.setColorAt(1.0, qt["QColor"](NEON_INDIGO))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_neon_pen(aperture, rect.width() * 0.0095, qt))
    painter.drawEllipse(lens_center, lens_radius, lens_radius)

    inner_ring = QPen(_tinted(NEON_TEAL, 170, qt), rect.width() * 0.0042)
    inner_ring.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(inner_ring)
    painter.drawEllipse(lens_center, lens_radius * 0.62, lens_radius * 0.62)

    blade_pen = QPen(_tinted("#E2E8FF", 235, qt), rect.width() * 0.006)
    blade_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(blade_pen)
    for index in range(3):
        angle = math.radians(-90.0 + index * 120.0)
        outer = QPointF(
            lens_center.x() + lens_radius * 0.88 * math.cos(angle),
            lens_center.y() + lens_radius * 0.88 * math.sin(angle),
        )
        inner_angle = angle + math.radians(140.0)
        inner = QPointF(
            lens_center.x() + lens_radius * 0.26 * math.cos(inner_angle),
            lens_center.y() + lens_radius * 0.26 * math.sin(inner_angle),
        )
        painter.drawLine(outer, inner)

    core_radius = lens_radius * 0.30
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_tinted("#FFFFFF", 245, qt))
    painter.drawEllipse(lens_center, core_radius, core_radius)
    painter.setBrush(_tinted(NEON_TEAL, 210, qt))
    painter.drawEllipse(
        QPointF(lens_center.x() - core_radius * 0.3, lens_center.y() + core_radius * 0.3),
        core_radius * 0.44,
        core_radius * 0.44,
    )

    # --------------------------------------------------------------
    # 7. Neural nodes on the prism rim
    # --------------------------------------------------------------
    node_tokens = (NEON_BLUE, NEON_TEAL, NEON_INDIGO, NEON_BLUE, NEON_TEAL, NEON_INDIGO)
    for index, point in enumerate(front):
        node_radius = prism_radius * (0.082 if index % 2 == 0 else 0.058)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_tinted("#0B1120", 235, qt))
        painter.drawEllipse(point, node_radius * 1.55, node_radius * 1.55)
        painter.setBrush(qt["QColor"](node_tokens[index]))
        painter.drawEllipse(point, node_radius, node_radius)
        painter.setBrush(_tinted("#FFFFFF", 235, qt))
        painter.drawEllipse(point, node_radius * 0.4, node_radius * 0.4)

    # --------------------------------------------------------------
    # 8. AI sparkles
    # --------------------------------------------------------------
    painter.setPen(Qt.PenStyle.NoPen)
    sparkle_center = QPointF(
        rect.left() + rect.width() * 0.755,
        rect.top() + rect.height() * 0.235,
    )
    painter.setBrush(_tinted("#FFFFFF", 232, qt))
    painter.drawPath(
        _sparkle_path(
            sparkle_center.x(), sparkle_center.y(),
            rect.width() * 0.072, rect.width() * 0.015, qt,
        )
    )
    small_center = QPointF(
        rect.left() + rect.width() * 0.845,
        rect.top() + rect.height() * 0.355,
    )
    painter.setBrush(_tinted(NEON_TEAL, 215, qt))
    painter.drawPath(
        _sparkle_path(
            small_center.x(), small_center.y(),
            rect.width() * 0.038, rect.width() * 0.008, qt,
        )
    )

    # --------------------------------------------------------------
    # 9. Rim light: thin luminous stroke along the squircle edge
    # --------------------------------------------------------------
    rim_offset = rect.width() * 0.004
    rim_rect = rect.adjusted(rim_offset, rim_offset, -rim_offset, -rim_offset)
    rim_path = QPainterPath()
    rim_path.addRoundedRect(rim_rect, radius - rim_offset, radius - rim_offset)
    rim_gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    rim_gradient.setColorAt(0.0, _tinted("#FFFFFF", 165, qt))
    rim_gradient.setColorAt(0.42, _tinted("#A5B4FC", 70, qt))
    rim_gradient.setColorAt(1.0, _tinted("#FFFFFF", 30, qt))
    rim_pen = QPen(QBrush(rim_gradient), rect.width() * 0.0068)
    rim_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(rim_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(rim_path)

    painter.end()

    if factor > 1:
        return image.scaled(
            int(size),
            int(size),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return image


def _blur_image(image, factor: int):
    qt = _qt()
    Qt = qt["Qt"]
    small_width = max(1, image.width() // max(2, factor))
    reduced = image.scaled(
        small_width,
        small_width,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return reduced.scaled(
        image.width(),
        image.height(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def render_image(size: int, supersample: int = 4):
    """Return a square :class:`QImage` of the brand icon at ``size`` pixels."""

    return _render_master(int(size), int(supersample))


# ----------------------------------------------------------------------
# ICO encoding
# ----------------------------------------------------------------------


def _ico_dib(image) -> bytes:
    """Encode one image as a 32-bpp bottom-up DIB (with AND mask)."""

    qt = _qt()
    img = image.convertToFormat(qt["QImage"].Format.Format_ARGB32)
    width = img.width()
    height = img.height()
    stride = img.bytesPerLine()
    raw = bytes(img.constBits())
    rows = []
    for y in range(height - 1, -1, -1):
        start = y * stride
        rows.append(raw[start : start + width * 4])
    pixels = b"".join(rows)
    mask_row = ((width + 31) // 32) * 4
    mask = b"\x00" * (mask_row * height)
    header = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height * 2,
        1,
        32,
        0,
        len(pixels),
        0,
        0,
        0,
        0,
    )
    return header + pixels + mask


def _write_ico(path: Path, images: list[tuple[int, object]]) -> None:
    entries = []
    payloads = []
    offset = 6 + 16 * len(images)
    for size, image in images:
        data = _ico_dib(image)
        entries.append(
            struct.pack(
                "<BBBBHHII",
                size if size < 256 else 0,
                size if size < 256 else 0,
                0,
                0,
                1,
                32,
                len(data),
                offset,
            )
        )
        payloads.append(data)
        offset += len(data)
    header = struct.pack("<HHH", 0, 1, len(images))
    path.write_bytes(header + b"".join(entries) + b"".join(payloads))


# ----------------------------------------------------------------------
# ICNS (macOS) encoding
# ----------------------------------------------------------------------


def _png_bytes(image) -> bytes:
    """Serialise a :class:`QImage` as PNG without touching the file system."""

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def _write_icns(path: Path, images: list[tuple[int, object]]) -> None:
    """Write an Apple Icon Image container with embedded PNG chunks.

    The format is ``b"icns"`` + big-endian total length + typed elements
    (``icp4``…``ic10``).  Every element is a complete PNG, which is exactly
    what modern macOS expects and avoids the lossy legacy masks.
    """

    elements: list[bytes] = []
    for size, image in images:
        element_type = _ICNS_TYPES.get(int(size))
        if element_type is None:
            continue
        payload = _png_bytes(image)
        if not payload:
            continue
        elements.append(
            element_type + struct.pack(">I", 8 + len(payload)) + payload
        )
    if not elements:
        raise RuntimeError("Не удалось закодировать ни одного размера ICNS.")
    body = b"".join(elements)
    path.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)


def _write_icns_with_iconutil(path: Path, size_images: dict[int, object]) -> bool:
    """macOS fallback that lets Apple's ``iconutil`` assemble the container."""

    iconutil = shutil.which("iconutil")
    if not iconutil:
        return False
    naming = (
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024),
    )
    try:
        with tempfile.TemporaryDirectory(prefix="aetherforge_iconset_") as temp:
            iconset = Path(temp) / f"{ICON_BASENAME}.iconset"
            iconset.mkdir(parents=True, exist_ok=True)
            for filename, size in naming:
                image = size_images.get(size)
                if image is None:
                    continue
                image.save(str(iconset / filename), "PNG")
            completed = subprocess.run(
                [iconutil, "-c", "icns", "-o", str(path), str(iconset)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
                check=False,
            )
            return completed.returncode == 0 and path.exists()
    except Exception as exc:  # pragma: no cover - macOS host dependent
        LOGGER.debug("iconutil fallback failed: %s", exc)
        return False


# ----------------------------------------------------------------------
# Public helpers
# ----------------------------------------------------------------------


def ensure_icon_assets(
    root: str | Path | None = None,
    force: bool = False,
) -> BrandAssets:
    """Create ``app_icon.png``, ``app_icon.ico`` and ``app_icon.icns``.

    The master is rendered once at 1024 px with supersampling; every container
    then receives dedicated high-quality renders (not upscaled masters).
    """

    base = Path(root) if root else project_root()
    folder = assets_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    png_path = folder / f"{ICON_BASENAME}.png"
    ico_path = folder / f"{ICON_BASENAME}.ico"
    icns_path = folder / f"{ICON_BASENAME}.icns"

    if (
        not force
        and png_path.exists()
        and ico_path.exists()
        and icns_path.exists()
    ):
        return BrandAssets(
            png=png_path,
            ico=ico_path,
            icns=icns_path,
            created=False,
            sizes=ICON_SIZES,
        )

    app, created_app = _ensure_qt_application()
    try:
        master = _render_master(MASTER_SIZE, SUPERSAMPLE)
        master.save(str(png_path), "PNG")

        ico_images: list[tuple[int, object]] = []
        for size in ICON_SIZES:
            ico_images.append((size, _render_master(size, 4)))
        _write_ico(ico_path, ico_images)

        icns_images: dict[int, object] = {}
        for size in ICNS_SIZES:
            icns_images[size] = _render_master(size, 4)

        icns_written = False
        if platform_utils.is_macos():
            # Let Apple's own tool build the container when available; it is
            # the most Gatekeeper-friendly option on macOS.
            icns_written = _write_icns_with_iconutil(icns_path, icns_images)
        if not icns_written:
            try:
                _write_icns(
                    icns_path,
                    [(size, icns_images[size]) for size in ICNS_SIZES],
                )
                icns_written = True
            except Exception as exc:
                # A missing .icns must never prevent the app from starting:
                # Linux and Windows only need PNG/ICO, macOS falls back to PNG.
                LOGGER.warning("ICNS generation failed, using PNG fallback: %s", exc)
    finally:
        if created_app and app is not None:
            app.quit()
            app = None

    LOGGER.info(
        "Brand icon created: png=%s ico=%s icns=%s",
        png_path,
        ico_path,
        icns_path if icns_path.exists() else "fallback to PNG",
    )
    return BrandAssets(
        png=png_path,
        ico=ico_path,
        icns=icns_path,
        created=True,
        sizes=ICON_SIZES,
    )


def _ensure_qt_application():
    """Return an existing QGuiApplication or create a throwaway one."""

    from PySide6.QtGui import QGuiApplication

    instance = QGuiApplication.instance()
    if instance is not None:
        return instance, False
    app = QGuiApplication(sys.argv[:1])
    return app, True


def qicon(root: str | Path | None = None, refresh: bool = False):
    """Return a multi-resolution :class:`QIcon` for the application."""

    from PySide6.QtGui import QIcon

    base = str(Path(root) if root else project_root())
    if not refresh:
        cached = _QICON_CACHE.get(base)
        if cached is not None:
            return cached

    icon = QIcon()
    for candidate in (icon_ico_path(base), icon_png_path(base), icon_icns_path(base)):
        if candidate.exists():
            icon.addFile(str(candidate))
    if icon.isNull():
        for size in (16, 24, 32, 48, 64, 128, 256):
            from PySide6.QtGui import QPixmap

            icon.addPixmap(QPixmap.fromImage(_render_master(size, 4)))
    _QICON_CACHE[base] = icon
    return icon


def describe() -> dict[str, str]:
    """Brand metadata used by the UI (About box, shortcut description)."""

    return {
        "name": APP_NAME,
        "short_name": APP_SHORT_NAME,
        "version": APP_VERSION,
        "description": APP_DESCRIPTION,
        "app_id": APP_ID,
        "website": APP_WEBSITE,
    }


# ----------------------------------------------------------------------
# CLI: py -m core.branding
# ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    force = "--force" in args or "-f" in args
    assets = ensure_icon_assets(force=force)
    action = "created" if assets.created else "already present"
    print(f"{APP_NAME}: brand icon {action}")
    print(f"  PNG:  {assets.png}")
    print(f"  ICO:  {assets.ico} ({', '.join(f'{size}x{size}' for size in assets.sizes)})")
    icns_state = "" if assets.icns.exists() else " (PNG fallback)"
    print(f"  ICNS: {assets.icns}{icns_state}")
    print(f"  Platform: {platform_utils.platform_label()} · {platform_utils.architecture()}")
    return 0


if __name__ == "__main__":  # pragma: no cover - script entry point
    raise SystemExit(main())
