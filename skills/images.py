"""Images: metadata, OCR text extraction, and format conversion.

Three tools, all scoped to the sandbox workspace like the office tools:
- image_info(path)   -- format, dimensions, mode, frames, alpha, file size
- image_read(path)   -- OCR text via tesseract
- image_convert(...) -- Pillow format conversion with optional resize

Pillow is the only hard dependency (explicit in requirements.txt). OCR needs
the `tesseract` binary (apt-installed in the Dockerfile) plus pytesseract;
both are checked lazily inside image_read so a missing OCR stack disables
only that tool, matching the office.py pattern.
"""

import pathlib
import shutil

from skills.sandbox import _safe_path, _truncate

# Accepted `format` values (lowercased, jpg/tif aliases included) mapped to
# the Pillow format name used when saving.
_FORMATS = {
    "png": "PNG",
    "jpeg": "JPEG",
    "jpg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "gif": "GIF",
    "tiff": "TIFF",
    "tif": "TIFF",
}
_LOSSY = {"JPEG", "WEBP"}


def image_info(path: str) -> str:
    """Describe an image file in the sandbox workspace: format, pixel
    dimensions, color mode, frame count (animated images), alpha channel, and
    file size. Pass a path relative to /workspace or absolute inside it.
    """
    from PIL import Image

    p = _safe_path(path)
    if not p.exists():
        return f"error: no such file: {path}"
    try:
        with Image.open(p) as im:
            parts = [
                f"{path}",
                f"format: {im.format or 'unknown'}",
                f"size: {im.width}x{im.height} px",
                f"mode: {im.mode}",
                f"file: {p.stat().st_size} bytes",
            ]
            if getattr(im, "n_frames", 1) > 1:
                parts.append(f"frames: {im.n_frames} (animated)")
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                parts.append("alpha: yes")
            return "\n".join(parts)
    except Exception as e:
        return f"error: image_info failed: {e}"


def image_read(path: str, lang: str = "eng") -> str:
    """Extract text from an image via OCR (tesseract). Returns the recognized
    text, or "(no text detected)" for images without legible text. `lang` is
    a tesseract language code (default "eng"); unknown codes return an error
    string listing available languages.
    """
    from PIL import Image

    p = _safe_path(path)
    if not p.exists():
        return f"error: no such file: {path}"
    try:
        import pytesseract
    except ImportError:
        return "error: OCR unavailable -- pytesseract is not installed"
    if not shutil.which("tesseract"):
        return "error: OCR unavailable -- tesseract binary not installed in this container"
    try:
        with Image.open(p) as im:
            txt = pytesseract.image_to_string(im, lang=lang)
    except pytesseract.TesseractError as e:
        return f"error: tesseract failed (unknown lang '{lang}'?): {e}"
    except Exception as e:
        return f"error: OCR failed: {e}"
    txt = txt.strip()
    if not txt:
        return "(no text detected in image)"
    return _truncate(txt)


def image_convert(
    path: str,
    output_path: str,
    format: str = "",
    quality: int = 90,
    max_width: int = 0,
) -> str:
    """Convert an image to another format: png, jpeg, webp, bmp, gif, tiff
    (jpg/tif aliases accepted). `format` defaults to the output file's
    extension when omitted. `quality` (1-100) applies to lossy formats
    (jpeg/webp). `max_width` optionally downscales proportionally (0 = keep
    original size). Transparent images flattened onto white are saved as
    jpeg; animated sources save their current frame only.
    """
    from PIL import Image

    src = _safe_path(path)
    if not src.exists():
        return f"error: no such file: {path}"
    out = _safe_path(output_path)

    fmt_key = (format or out.suffix.lstrip(".")).lower()
    if fmt_key not in _FORMATS:
        supported = ", ".join(sorted(set(_FORMATS)))
        return f"error: unsupported format '{fmt_key}' -- supported: {supported}"
    fmt = _FORMATS[fmt_key]

    try:
        with Image.open(src) as im:
            im.load()
            if max_width and 0 < max_width < im.width:
                ratio = max_width / im.width
                im = im.resize((max_width, max(1, round(im.height * ratio))), Image.LANCZOS)
            if fmt in _LOSSY:
                if fmt == "JPEG" and im.mode in ("RGBA", "LA", "P"):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[-1])
                    im = bg
                elif fmt == "JPEG" and im.mode != "RGB":
                    im = im.convert("RGB")
            kwargs = {"quality": max(1, min(100, quality))} if fmt in _LOSSY else {}
            im.save(out, format=fmt, **kwargs)
    except Exception as e:
        return f"error: convert failed: {e}"

    note = " (overwrote source)" if out == src else ""
    return _truncate(f"converted {src.name} -> {out.name} as {fmt}{note}, {out.stat().st_size} bytes")


def register(mcp):
    mcp.tool()(image_info)
    mcp.tool()(image_read)
    mcp.tool()(image_convert)