"""Media metadata: read + write EXIF/IPTC/XMP/container tags for photos,
videos, and audio across a wide range of formats.

Engine: exiftool (libimage-exiftool-perl, apt-installed) -- the de-facto
standard for reading AND writing metadata across formats:
  * photos: EXIF, IPTC, XMP, GPS for JPEG, TIFF, PNG (eXIf chunk), WEBP,
    HEIC/HEIF, BMP, and RAW families (DNG, CR2, NEF, ARW, ORF, ...).
  * videos: QuickTime/MP4/MOV atoms, Matroska (MKV/WebM) tags, ASF/WMV,
    FLV, MPEG-TS, ...
  * audio (bonus): ID3 (MP3), Vorbis comments (FLAC/OGG/Opus), iTunes atoms.
Technical detail for video/audio (codecs, bitrate, duration, resolution, fps)
comes from the `mediainfo` CLI in JSON mode.

Both binaries are checked lazily via shutil.which, so a missing binary
disables only these two tools (the images.py OCR pattern). Reads accept a
workspace path or an http(s) URL (downloaded to workspace/media-in/, 512 MB
cap); writes require a workspace path. exiftool tag names are used verbatim
("Artist", "Description", "DateTimeOriginal", "GPSLatitude", "Title", ...).
"""

import asyncio
import json
import re
import shutil

from skills.sandbox import WORKSPACE, _safe_path

_SUBPROC_TIMEOUT = 60
_URL_TIMEOUT = 30
_MAX_DOWNLOAD = 512 * 1024 * 1024  # 512 MB cap for URL reads

# exiftool READS Matroska tags but cannot WRITE them ("Writing of MKV files
# is not yet supported", 13.x); mkvpropedit (apt mkvtoolnix) sets the
# info-element tags it knows. Fallback map: exiftool tag -> mkvpropedit attr.
_MKV_TAG_MAP = {"Title": "title", "Date": "date_utc"}


async def _run(cmd: list[str]) -> tuple[int, str, str]:
    """Run a command, returning (returncode, stdout, stderr); never raises
    on timeout (returns 124 + a message), matching sandbox.run_command's
    error-envelope style."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=_SUBPROC_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        out, err = await proc.communicate()
        return 124, out.decode(errors="replace"), f"timed out after {_SUBPROC_TIMEOUT}s"
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def _rel(p) -> str:
    return str(p.relative_to(WORKSPACE)) if p.is_relative_to(WORKSPACE) else str(p)


async def _fetch_url(url: str):
    """Stream an http(s) URL into WORKSPACE/media-in/<sanitized basename>.
    Returns the pathlib.Path, or an error dict on HTTP failure / cap exceeded."""
    import httpx

    name = re.sub(r"[^A-Za-z0-9._-]", "_", url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1])
    if not name or name.strip("._") == "":
        name = "media"
    dest_dir = WORKSPACE / "media-in"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    try:
        async with httpx.AsyncClient(timeout=_URL_TIMEOUT, follow_redirects=True) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                n = 0
                with open(dest, "wb") as fh:
                    async for chunk in resp.aiter_bytes(1 << 16):
                        n += len(chunk)
                        if n > _MAX_DOWNLOAD:
                            return {"error": f"download exceeds {_MAX_DOWNLOAD // (1 << 20)} MB cap: {url}"}
                        fh.write(chunk)
    except httpx.HTTPError as e:
        return {"error": f"download failed: {e}"}
    return dest


def _exif_json(out: str):
    """Parse exiftool -json output into the first record (SourceFile dropped).
    Returns (rec, error_str)."""
    try:
        recs = json.loads(out)
    except json.JSONDecodeError:
        return None, "unexpected exiftool output"
    if not recs:
        return None, "no metadata found"
    rec = dict(recs[0])
    rec.pop("SourceFile", None)
    return rec, None


async def media_metadata_read(path: str) -> dict:
    """Read metadata from a photo, video, or audio file.

    `path` is relative to /workspace (or absolute inside it), or an http(s)
    URL (downloaded to workspace/media-in/, 512 MB cap). Returns a dict:
      file, size_bytes, kind (image/video/audio/...),
      exif      -- full exiftool record: EXIF/IPTC/XMP/GPS for photos;
                   QuickTime/MP4, Matroska, ASF, ID3, ... tags for video/audio,
      technical -- mediainfo track list (codecs, bitrate, duration, resolution,
                   fps); included for video/audio files only.
    Formats: JPEG, TIFF, PNG, WEBP, HEIC/HEIF, RAW families (DNG/CR2/NEF/ARW/
    ORF/...), MP4, MOV, MKV, WebM, AVI, WMV, FLV, MP3, FLAC, OGG, ...
    """
    if not shutil.which("exiftool"):
        return {"error": "metadata unavailable -- exiftool binary not installed in this container"}
    if path.startswith(("http://", "https://")):
        fetched = await _fetch_url(path)
        if isinstance(fetched, dict):  # error envelope
            return fetched
        p = fetched
    else:
        try:
            p = _safe_path(path)
        except ValueError as e:
            return {"error": str(e)}
        if not p.exists():
            return {"error": f"no such file: {path}"}

    rc, out, err = await _run(["exiftool", "-json", str(p)])
    if rc != 0:
        return {"error": f"exiftool failed: {(err or out).strip()[:300]}"}
    rec, err2 = _exif_json(out)
    if rec is None:
        return {"error": err2}

    # exiftool -json drops the "File:" group prefix on these keys.
    mime = str(rec.get("MIMEType", rec.get("File:MIMEType", "")))
    kind = mime.split("/")[0] if "/" in mime else "unknown"
    result = {
        "file": _rel(p),
        "size_bytes": p.stat().st_size,
        "kind": kind,
        "exif": rec,
    }
    if kind in ("video", "audio") and shutil.which("mediainfo"):
        rc2, out2, _ = await _run(["mediainfo", "--Output=JSON", str(p)])
        if rc2 == 0:
            try:
                tracks = json.loads(out2).get("media", {}).get("track", [])
                if tracks:
                    result["technical"] = tracks
            except json.JSONDecodeError:
                pass
    return result


async def media_metadata_write(
    path: str,
    tags: dict,
    remove: list[str] | None = None,
    keep_backup: bool = False,
) -> dict:
    """Write metadata tags to a photo, video, or audio file in the workspace.

    `tags` maps exiftool tag names to values -- e.g. {"Artist": "Ana",
    "Description": "sunset", "DateTimeOriginal": "2027:01:02 04:00:00",
    "GPSLatitude": "45.5", "GPSLongitude": "-73.6", "Title": "clip"}. Names
    are exiftool's group-less tag names, applied verbatim; a tag the format
    cannot store is reported under `not_applied` rather than failing the whole
    write. `remove` lists tag names to delete (exiftool `-Tag=` semantics;
    confirmed-absent tags are reported under `removed`). `keep_backup=True`
    keeps exiftool's `<file>_original` copy instead of overwriting in place.
    After writing, the requested tags are read back and reported under
    `applied`. Works on photos (EXIF/IPTC/XMP/GPS) and video/audio containers
    (QuickTime/MP4, Matroska, ASF, ID3, Vorbis comments, ...).
    """
    if not shutil.which("exiftool"):
        return {"error": "metadata unavailable -- exiftool binary not installed in this container"}
    try:
        p = _safe_path(path)
    except ValueError as e:
        return {"error": str(e)}
    if not p.exists():
        return {"error": f"no such file: {path}"}

    tags = {str(k): str(v) for k, v in (tags or {}).items()}
    remove = [str(k) for k in (remove or [])]
    if not tags and not remove:
        return {"error": "nothing to do: provide tags and/or remove"}

    args = [f"-{k}={v}" for k, v in tags.items()] + [f"-{k}=" for k in remove]
    if not keep_backup:
        args.append("-overwrite_original")
    rc, out, err = await _run(["exiftool", *args, str(p)])
    if rc != 0 and "Writing of MKV files is not yet supported" in (err + out) and shutil.which("mkvpropedit"):
        # Matroska fallback: mkvpropedit --edit info --set/--delete.
        # mkvpropedit takes --set/--delete with the value as a SEPARATE arg.
        sets: list[str] = []
        for k, v in tags.items():
            if k in _MKV_TAG_MAP:
                sets += ["--set", f"{_MKV_TAG_MAP[k]}={v}"]
        for k in remove:
            if k in _MKV_TAG_MAP:
                sets += ["--delete", _MKV_TAG_MAP[k]]
        rc2, out2, err2 = await _run(["mkvpropedit", str(p), "--edit", "info", *sets])
        if rc2 == 0:
            rc, err = 0, ""
        else:
            rc, out, err = rc2, out2, err2
    if rc != 0:
        return {"error": f"metadata write failed: {(err or out).strip()[:300]}"}

    # Read the requested tags back so callers see what actually landed.
    names = list(tags) + list(remove)
    sel = [f"-{n}" for n in names]
    rec = {}
    rc2, out2, _ = await _run(["exiftool", "-json", *sel, str(p)])
    if rc2 == 0:
        rec, _ = _exif_json(out2) or ({}, None)

    result = {
        "file": _rel(p),
        "written": tags,
        "applied": {k: rec[k] for k in tags if k in rec},
        "not_applied": [k for k in tags if k not in rec],
        "removed": [k for k in remove if k not in rec],
        "backup_kept": keep_backup,
    }
    if err.strip():
        result["warnings"] = err.strip()[:500]
    return result


def register(mcp):
    mcp.tool()(media_metadata_read)
    mcp.tool()(media_metadata_write)
