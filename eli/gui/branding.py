"""Shared ELI branding assets (window icon, Freedesktop theme, Windows .ico)."""
from __future__ import annotations

import io
import os
import shutil
from pathlib import Path
from typing import Optional

ICON_NAME = "eli-v2"  # named for v2: other ELI versions install their own icons
_ICON_REL_CANDIDATES = (
    "packaging/desktop/eli-512.png",  # square and sharp; Eli_Icon.png is 175x157
    "packaging/desktop/Eli_Icon.png",
    "blueprints/Eli_Icon.png",
)


def _project_root(root: Optional[Path] = None) -> Optional[Path]:
    if root is not None:
        return Path(root).expanduser().resolve()
    try:
        from eli.core.paths import project_root
        return Path(project_root())
    except Exception:
        return None


def source_icon_path(root: Optional[Path] = None) -> Optional[Path]:
    base = _project_root(root)
    if base is None:
        return None
    for rel in _ICON_REL_CANDIDATES:
        p = base / rel
        if p.is_file():
            return p
    return None


def sync_runtime_icon_copy(root: Optional[Path] = None) -> Optional[Path]:
    """Ensure blueprints/Eli_Icon.png exists for legacy path lookups."""
    base = _project_root(root)
    src = base / "packaging" / "desktop" / "Eli_Icon.png" if base else None
    if src is None or not src.is_file():
        return None
    dst = base / "blueprints" / "Eli_Icon.png"
    if src.resolve() != dst.resolve():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return dst


def square_png_bytes(src: Path, size: int, *, maskable: bool = False) -> bytes:
    """The picture as a square PNG: a square one fills it, any other is centred with room around it."""
    from PIL import Image

    im = Image.open(src).convert("RGBA")
    if im.width == im.height:
        buf = io.BytesIO()
        im.resize((size, size), Image.LANCZOS).save(buf, format="PNG")
        return buf.getvalue()
    bg = (6, 20, 31, 255) if maskable else (0, 0, 0, 0)
    pad = 0.72 if maskable else 0.88
    canvas = Image.new("RGBA", (size, size), bg)
    box = int(size * pad)
    sw, sh = im.size
    scale = min(box / max(1, sw), box / max(1, sh))
    nw, nh = max(1, int(sw * scale)), max(1, int(sh * scale))
    im = im.resize((nw, nh), Image.LANCZOS)
    canvas.alpha_composite(im, ((size - nw) // 2, (size - nh) // 2))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def write_packaged_icons(root: Optional[Path] = None) -> Path:
    """Build square PNG sizes + Eli_Icon.ico under packaging/desktop/ (release step)."""
    base = _project_root(root)
    src = source_icon_path(base)
    if base is None or src is None:
        raise FileNotFoundError("Eli_Icon.png not found under packaging/desktop or blueprints/")
    out_dir = base / "packaging" / "desktop"
    out_dir.mkdir(parents=True, exist_ok=True)
    for size in (48, 128, 256):
        (out_dir / f"eli-{size}.png").write_bytes(square_png_bytes(src, size))
    ico_path = out_dir / "Eli_Icon.ico"
    from PIL import Image

    # Save from the LARGEST frame, and let Pillow derive the rest via `sizes`.
    # Saving from imgs[0] — the 16x16 — silently produced a single 16x16 frame no
    # matter what `sizes` asked for, because Pillow's ICO writer clamps every
    # requested size to the base image. That is a 668-byte one-frame icon instead
    # of the 95KB seven-frame one, i.e. a fuzzy shortcut at every size above 16px.
    # It also meant running the release builder silently reverted the committed
    # icon in the working tree, so the regression could be re-committed by anyone
    # who staged broadly after a build.
    _ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master = Image.open(io.BytesIO(square_png_bytes(src, 256))).convert("RGBA")
    master.save(ico_path, format="ICO", sizes=_ICO_SIZES)
    sync_runtime_icon_copy(base)
    return ico_path


def install_linux_theme_icon(root: Optional[Path] = None) -> str:
    """Install ~/.local/share/icons/hicolor/*/apps/eli-v2.png — returns Freedesktop icon name."""
    src = source_icon_path(root)
    if src is None:
        return ICON_NAME
    from eli.core.paths import platform_data_home
    theme_base = platform_data_home("linux") / "icons" / "hicolor"
    for size in (48, 128, 256):
        dest_dir = theme_base / f"{size}x{size}" / "apps"
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / f"{ICON_NAME}.png").write_bytes(square_png_bytes(src, size))
    # Scalable alias for DEs that prefer it. This used to copy the source art
    # straight in, which is 175x157 — not square, and smaller than the 256 slot
    # right beside it. A desktop that prefers "scalable" therefore got the WORST
    # icon of the set, letterboxed into a square frame by the shell. Render it
    # like every other size instead: same padding, same centring, square.
    scalable = theme_base / "scalable" / "apps"
    scalable.mkdir(parents=True, exist_ok=True)
    (scalable / f"{ICON_NAME}.png").write_bytes(square_png_bytes(src, 512))
    return ICON_NAME


def prepare_launcher_icons(root: Optional[Path] = None) -> str:
    """Sync blueprints copy + install Freedesktop theme icon; return .desktop Icon= value."""
    sync_runtime_icon_copy(root)
    if os.name == "nt":
        base = _project_root(root)
        if base is None:
            return ICON_NAME
        ico = base / "packaging" / "desktop" / "Eli_Icon.ico"
        png = base / "packaging" / "desktop" / "Eli_Icon.png"
        if ico.is_file():
            return str(ico)
        if png.is_file():
            return str(png)
        return ICON_NAME
    return install_linux_theme_icon(root)


def resolve_app_icon_path() -> Optional[Path]:
    return source_icon_path()


def load_app_icon():
    from eli.gui.panels._qt import QIcon

    p = resolve_app_icon_path()
    return QIcon(str(p)) if p else None
