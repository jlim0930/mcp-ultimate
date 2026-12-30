import re
from urllib.parse import parse_qs, urlparse

from youtube_transcript_api import YouTubeTranscriptApi


def _extract_youtube_id(video: str) -> str:
    video = video.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return video

    parsed = urlparse(video)
    if parsed.hostname == "youtu.be":
        return parsed.path.lstrip("/")
    if parsed.hostname and "youtube.com" in parsed.hostname:
        if parsed.path == "/watch":
            qs = parse_qs(parsed.query)
            if "v" in qs:
                return qs["v"][0]
        for prefix in ("/embed/", "/shorts/", "/live/"):
            if parsed.path.startswith(prefix):
                return parsed.path[len(prefix) :].split("/")[0]

    raise ValueError(f"could not extract a YouTube video ID from: {video}")


async def get_youtube_transcript(video: str, max_chars: int = 8000) -> str:
    """Get the transcript of a YouTube video. Accepts a full URL or a bare video ID."""
    try:
        video_id = _extract_youtube_id(video)
    except ValueError as e:
        return f"error: {e}"

    try:
        transcript = YouTubeTranscriptApi().fetch(video_id)
    except Exception as e:
        return f"error: could not fetch transcript for {video_id} ({e})"

    text = " ".join(snippet.text for snippet in transcript.snippets)
    text = " ".join(text.split())
    if len(text) > max_chars:
        text = text[:max_chars] + f"... [truncated, {len(text)} chars total]"
    return text or "(empty transcript)"


def register(mcp):
    mcp.tool()(get_youtube_transcript)
