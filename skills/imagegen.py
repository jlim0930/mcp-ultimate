"""Text-to-image generation via the Google Gemini API.

One tool:
- image_generate  prompt -> PNG in <workspace>/image-gen/, returns the path.

Requires GEMINI_API_KEY (docker-compose .env). Default model is
gemini-2.5-flash-image (nano-banana); if that model id is unavailable on the key,
falls back to imagen-4.0-generate-001. Override with IMAGE_GEN_MODEL or the
model parameter. Without a key the tool returns a clear configuration error.
"""

import base64
import datetime as _dt
import os

import httpx

from skills.sandbox import WORKSPACE

GEN_DIR = WORKSPACE / "image-gen"
DEFAULT_MODEL = "gemini-2.5-flash-image"
FALLBACK_MODEL = "imagen-4.0-generate-001"


async def image_generate(prompt: str, output_path: str = "", model: str = "") -> str:
    """Generate an image from a text prompt and save it to the sandbox workspace.

    Requires GEMINI_API_KEY. Default model gemini-2.5-flash-image, falling back to
    imagen-4.0-generate-001 when the primary model id is unavailable. Output defaults
    to <workspace>/image-gen/image-<timestamp>.png; output_path overrides the filename
    (workspace-relative). Returns the path, size, and model used.
    """
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return "error: GEMINI_API_KEY not set -- add it to docker-compose .env and rebuild (see README)"
    if not prompt or not prompt.strip():
        return "error: empty prompt"

    model = model or os.environ.get("IMAGE_GEN_MODEL", DEFAULT_MODEL)
    models_to_try = [model] if model == FALLBACK_MODEL else [model, FALLBACK_MODEL]

    GEN_DIR.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=180) as client:
        for m in models_to_try:
            if m == FALLBACK_MODEL:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:predict"
                payload = {"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1}}
            else:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
                }
            try:
                resp = await client.post(url, params={"key": key}, json=payload)
            except Exception as e:
                return f"error: request to {m} failed: {e}"

            if resp.status_code == 404 and m != models_to_try[-1]:
                continue  # model id unavailable on this key -- try the fallback

            if resp.status_code != 200:
                return f"error: {m} -> HTTP {resp.status_code}: {resp.text[:300]}"

            data = resp.json()
            b64 = mime = None
            if m == FALLBACK_MODEL:
                preds = data.get("predictions", [])
                if preds:
                    b64 = preds[0].get("bytesBase64Encoded")
                    mime = "image/png"
            else:
                for cand in data.get("candidates", []):
                    for part in cand.get("content", {}).get("parts", []):
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            b64 = inline["data"]
                            mime = inline.get("mimeType", "image/png")
                            break
                    if b64:
                        break

            if not b64:
                text = "".join(
                    p.get("text", "") for c in data.get("candidates", []) for p in c.get("content", {}).get("parts", [])
                )
                suffix = f" -- model said: {text[:200]}" if text.strip() else ""
                return f"error: {m} returned no image{suffix}"

            img = base64.b64decode(b64)
            ext = "jpg" if "jpeg" in mime else "png"
            out = GEN_DIR / (output_path or f"image-{_dt.datetime.now():%Y%m%d-%H%M%S}.{ext}")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(img)
            return f"generated -> {out.relative_to(WORKSPACE)} ({len(img)} bytes, {mime}, model {m})"

    return "error: no models tried"


def register(mcp):
    mcp.tool()(image_generate)