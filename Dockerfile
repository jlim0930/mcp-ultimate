FROM python:3.12-slim

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

COPY requirements.txt .
# libatomic1 + git are apt-installed BEFORE the playwright CLI runs: the node
# driver bundled with recent playwright releases needs libatomic.so.1, which
# python:3.12-slim doesn't ship -- and `playwright install --with-deps` can't
# bootstrap it because the CLI (driver/node) won't even start without it.
# git is needed by the git skill at runtime; tesseract-ocr powers the OCR in
# the images skill (image_read); exiftool + mediainfo power the media skill
# (media_metadata_read/write) -- exiftool reads/writes EXIF/IPTC/XMP and
# container tags across photo/video/audio formats, mediainfo adds technical
# detail (codecs, bitrate, duration) via its JSON output, and mkvtoolnix
# (mkvpropedit) covers Matroska tag WRITES exiftool cannot do (13.x).
# Mirror note: deb.debian.org's anycast node throttled to ~35KB/s during the
# 2026-12-30 build (apt took 8+ min for 73 packages); ftp.debian.org pulled
# at 33MB/s. Re-test before reverting:
#   curl -o /dev/null -w '%{speed_download}\n' --max-time 10 \
#     http://deb.debian.org/debian/dists/trixie/main/binary-amd64/Packages.gz
RUN sed -i '/debian-security/!s|deb.debian.org|ftp.debian.org|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null \
      || sed -i '/debian-security/!s|deb.debian.org|ftp.debian.org|g' /etc/apt/sources.list 2>/dev/null \
      || true \
    && apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 git tesseract-ocr libimage-exiftool-perl mediainfo mkvtoolnix \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

COPY server.py .
COPY skills/ ./skills/

RUN useradd -m -u 1000 mcp && mkdir -p /workspace && chown -R mcp:mcp /app /workspace
USER mcp

ENV PYTHONUNBUFFERED=1 \
    MCP_PORT=8088 \
    SEARXNG_URL=http://searxng.local:8080 \
    SANDBOX_WORKSPACE=/workspace \
    SANDBOX_CMD_TIMEOUT=60 \
    GIT_AUTHOR_NAME=mcp-ultimate \
    GIT_AUTHOR_EMAIL=mcp-ultimate@localhost \
    GIT_COMMITTER_NAME=mcp-ultimate \
    GIT_COMMITTER_EMAIL=mcp-ultimate@localhost

EXPOSE 8088

CMD ["python", "server.py"]
