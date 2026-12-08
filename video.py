"""Bounded public Douyin retrieval and local audiovisual preparation."""

from __future__ import annotations

import base64
import ipaddress
import json
import re
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

UA = (
    "Mozilla/5.0 (Linux; Android 8.0.0; SM-G955U Build/R16NW) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.0.0 Mobile Safari/537.36"
)
LINK = re.compile(
    r"https?://(?:v\.douyin\.com|(?:www\.)?douyin\.com|(?:www\.)?iesdouyin\.com)/[A-Za-z0-9/_?=&%#.+~:-]+",
    re.IGNORECASE,
)
PAGE_HOSTS = {
    "douyin.com",
    "www.douyin.com",
    "v.douyin.com",
    "iesdouyin.com",
    "www.iesdouyin.com",
}
MEDIA_SUFFIXES = (
    ".douyinvod.com",
    ".amemv.com",
    ".snssdk.com",
    ".bytecdn.cn",
    ".byteicdn.com",
    ".douyin.com",
    ".douyinpic.com",
    ".byteimg.com",
    ".pstatp.com",
)
MAX_BYTES = 60 * 1024 * 1024
MAX_SECONDS = 180
MAX_IMAGES = 9
MAX_IMAGE_BYTES = 8 * 1024 * 1024


class VideoError(Exception):
    """Stable reason only; never expose URLs, cookies or upstream bodies."""


def extract_link(text: str) -> str | None:
    """Extract the first supported public share URL.

    Args:
        text: Plain share text or a serialized QQ card.

    Returns:
        The first supported URL, or None.
    """
    m = LINK.search(text[:32000])
    if not m:
        return None
    return m.group().rstrip(".,，。！!？?；;：:、）)]}》'\"")


def validate_url(url: str, media: bool = False, resolve: bool = True) -> str:
    """Constrain requests and every redirect to public platform hosts.

    Args:
        url: Candidate URL.
        media: Whether official media CDN hosts are allowed.
        resolve: Whether to reject nonpublic DNS addresses.

    Returns:
        The validated URL.

    Raises:
        VideoError: The URL or its resolved address is unsafe.
    """
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        valid_host = host in PAGE_HOSTS or (
            media and any(host.endswith(s) for s in MEDIA_SUFFIXES)
        )
        if (
            p.scheme not in ("http", "https")
            or p.username
            or p.password
            or p.port not in (None, 80, 443)
            or not valid_host
        ):
            raise ValueError()
        if "\\" in url or any(ord(c) < 33 for c in url) or len(url) > 8192:
            raise ValueError()
        if resolve:
            addresses = socket.getaddrinfo(
                host,
                p.port or (443 if p.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
            if not addresses or any(
                not ipaddress.ip_address(a[4][0]).is_global for a in addresses
            ):
                raise ValueError()
    except (ValueError, OSError):
        raise VideoError("unsafe_url") from None
    return url


def read_url(session, url: str, *, media=False, limit=2 * 1024 * 1024):
    """Read a size-bounded response with validated redirect hops.

    Args:
        session: The anonymous HTTP session.
        url: Initial platform URL.
        media: Whether to allow platform media hosts.
        limit: Maximum response size in bytes.

    Returns:
        Response bytes and final URL.

    Raises:
        VideoError: Download constraints or platform access failed.
    """
    start = time.monotonic()
    for _ in range(8):
        validate_url(url, media=media)
        with session.get(
            url, allow_redirects=False, stream=True, timeout=(8, 12)
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("Location", ""))
                continue
            if response.status_code != 200:
                raise VideoError("download_blocked" if media else "link_blocked")
            size = int(response.headers.get("Content-Length", 0))
            if size > limit:
                raise VideoError("too_large")
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > limit:
                    raise VideoError("too_large")
                if time.monotonic() - start > 45:
                    raise VideoError("download_timeout")
            return bytes(content), url
    raise VideoError("redirect_limit")


def parse_item(page: str, video_id: str) -> dict:
    """Decode nested SSR JSON without executing page scripts.

    Args:
        page: Public sharing page HTML.
        video_id: Expected content identity.

    Returns:
        The matching video item.

    Raises:
        VideoError: No matching playable item exists.
    """
    marker = re.search(r"window\._ROUTER_DATA\s*=\s*", page)
    if not marker:
        raise VideoError("link_blocked")
    try:
        data = json.JSONDecoder().raw_decode(page[marker.end() :].lstrip())[0]
        for value in data.get("loaderData", {}).values():
            if not isinstance(value, dict):
                continue
            for item in value.get("videoInfoRes", {}).get("item_list", []):
                if str(item.get("aweme_id", "")) == video_id and (
                    item.get("video") or item.get("images")
                ):
                    return item
    except (ValueError, TypeError, AttributeError):
        pass
    raise VideoError("video_unavailable")


def resolve_video(link: str):
    """Retrieve a shared video using site-issued anonymous cookies.

    Args:
        link: Supported public share URL.

    Returns:
        Video identity, title and original media bytes.

    Raises:
        VideoError: The link cannot be safely retrieved within bounds.
    """
    with requests.Session() as session:
        session.trust_env = False
        session.headers.update(
            {
                "User-Agent": UA,
                "Referer": "https://www.douyin.com/?is_from_mobile_home=1&recommend=1",
            }
        )
        _, final = read_url(session, link)
        match = re.search(r"/(?:video|note|slides)/(\d{10,22})", final)
        if not match:
            match = re.search(r"[?&](?:modal_id|aweme_id)=(\d{10,22})", final)
        if not match:
            raise VideoError("unsupported_link")
        video_id = match[1]
        # Anonymous site-issued cookie, scoped to the two official page domains.
        try:
            response = session.post(
                "https://ttwid.bytedance.com/ttwid/union/register/",
                json={
                    "region": "cn",
                    "aid": 6383,
                    "need_t": 1,
                    "service": "www.douyin.com",
                    "migrate_priority": 0,
                    "cb_url_protocol": "https",
                    "domain": ".douyin.com",
                },
                timeout=(8, 10),
                allow_redirects=False,
            )
            token = response.cookies.get("ttwid")
            if token:
                for domain in (".douyin.com", ".iesdouyin.com"):
                    session.cookies.set("ttwid", token, domain=domain, secure=True)
        except requests.RequestException:
            pass
        is_note = bool(re.search(r"/(?:note|slides)/", final))
        kinds = ("note", "video") if is_note else ("video", "note")
        item = None
        for kind in kinds:
            try:
                page, _ = read_url(session, f"https://www.iesdouyin.com/share/{kind}/{video_id}")
                item = parse_item(page.decode("utf-8", "replace"), video_id)
                break
            except VideoError:
                continue
        if item is None:
            raise VideoError("video_unavailable")
        title = str(item.get("desc", ""))[:1000]
        images = image_urls(item)
        if images:
            # 图文/幻灯片作品: read the pictures (up to MAX_IMAGES), no soundtrack
            blobs = []
            for url in images[:MAX_IMAGES]:
                try:
                    blob, _ = read_url(session, url, media=True, limit=MAX_IMAGE_BYTES)
                    if len(blob) > 64:
                        blobs.append(blob)
                except VideoError:
                    continue
            if not blobs:
                raise VideoError("video_unavailable")
            return video_id, title, None, blobs
        video = item.get("video") or {}
        if float(video.get("duration", 0)) > MAX_SECONDS * 1000:
            raise VideoError("too_long")
        urls = video.get("play_addr", {}).get("url_list", [])
        if not urls:
            raise VideoError("video_unavailable")
        # The original public playback is sufficient; do not strip watermarks.
        blob, _ = read_url(session, urls[0], media=True, limit=MAX_BYTES)
        if len(blob) < 16 or blob[4:8] != b"ftyp":
            raise VideoError("invalid_video")
        return video_id, title, blob, []


def image_urls(item: dict) -> list[str]:
    """Picture URLs of an image post (图文/幻灯片), preferring jpeg/png renditions.

    Args:
        item: Parsed Douyin item.

    Returns:
        One URL per picture, in order; empty for ordinary videos.
    """
    out = []
    for image in item.get("images") or []:
        if not isinstance(image, dict):
            continue
        urls = [u for u in (image.get("url_list") or []) if isinstance(u, str)]
        if not urls:
            continue
        best = next((u for u in urls if re.search(r"\.(?:jpe?g|png)(?:[?~]|$)", u)), urls[0])
        out.append(best)
    return out


def run(command: list[str], timeout: int) -> subprocess.CompletedProcess:
    """Run a bounded media command without a shell or interactive window.

    Args:
        command: Executable and arguments.
        timeout: Runtime limit in seconds.

    Returns:
        Captured process result.

    Raises:
        VideoError: Launch or runtime limit failed.
    """
    try:
        return subprocess.run(
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        raise VideoError("media_processing_failed") from None


@dataclass
class PreparedVideo:
    video_id: str
    title: str
    frames: list[str]
    transcript: str
    audio_status: str
    duration: float
    sheet: str = ""  # all frames tiled into one JPEG (raw base64), for single-image models


def contact_sheet(ffmpeg: str, paths: list, root: Path) -> str:
    """Tile up to 9 pictures into one 3x3 JPEG (raw base64), in order; "" on failure."""
    paths = [p for p in paths if Path(p).exists()][:9]
    if not paths:
        return ""
    for i, p in enumerate(paths):
        (root / f"sheet-{i:02d}.jpg").write_bytes(Path(p).read_bytes())
    cols = 3 if len(paths) > 4 else 2 if len(paths) > 1 else 1
    rows = (len(paths) + cols - 1) // cols
    out = root / "sheet.jpg"
    run(
        [ffmpeg, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
         "-framerate", "1", "-i", str(root / "sheet-%02d.jpg"),
         "-vf", f"scale=512:512:force_original_aspect_ratio=decrease,pad=512:512:(ow-iw)/2:(oh-ih)/2,tile={cols}x{rows}",
         "-frames:v", "1", "-q:v", "4", "-y", str(out)],
        20,
    )
    return base64.b64encode(out.read_bytes()).decode() if out.exists() else ""


def prepare(link: str, whisper_exe: str, whisper_model: str) -> PreparedVideo:
    """Prepare sampled visual evidence and local speech recognition.

    Args:
        link: Public Douyin share URL.
        whisper_exe: Verified local whisper.cpp executable.
        whisper_model: Verified local multilingual model file.

    Returns:
        In-memory ordered frames and speech evidence.

    Raises:
        VideoError: Retrieval or decoding failed within configured limits.
    """
    import imageio_ffmpeg
    from astrbot.core.utils.astrbot_path import get_astrbot_temp_path

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    video_id, title, blob, pictures = resolve_video(link)
    with tempfile.TemporaryDirectory(
        prefix="dafeiyu-video-", dir=get_astrbot_temp_path()
    ) as directory:
        root = Path(directory)
        if pictures:
            frame_data, shot = [], []
            for i, data in enumerate(pictures):
                src = root / f"pic-{i:02d}"
                dst = root / f"pic-{i:02d}.jpg"
                src.write_bytes(data)
                run(
                    [ffmpeg, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
                     "-i", str(src), "-vf", "scale=960:960:force_original_aspect_ratio=decrease",
                     "-frames:v", "1", "-y", str(dst)],
                    15,
                )
                if dst.exists():
                    shot.append(dst)
                    frame_data.append("data:image/jpeg;base64," + base64.b64encode(dst.read_bytes()).decode())
            if not frame_data:
                raise VideoError("frame_failed")
            return PreparedVideo(video_id, title, frame_data, "", "image_post", 0, contact_sheet(ffmpeg, shot, root))
        mp4 = root / "clip.mp4"
        mp4.write_bytes(blob)
        base = [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-threads",
            "2",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mp4",
        ]
        probe = run(base + ["-i", str(mp4)], 12).stderr.decode("utf-8", "replace")
        m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", probe)
        if not m:
            raise VideoError("invalid_video")
        duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        if duration <= 0 or duration > MAX_SECONDS:
            raise VideoError("too_long")
        count = 8
        out = run(
            base
            + [
                "-i",
                str(mp4),
                "-an",
                "-vf",
                f"fps={count / duration},scale=960:960:force_original_aspect_ratio=decrease",
                "-frames:v",
                str(count),
                "-y",
                str(root / "frame-%02d.jpg"),
            ],
            35,
        )
        frames = sorted(root.glob("frame-*.jpg"))
        if out.returncode or not frames:
            raise VideoError("frame_failed")
        # Include the ending explicitly so an end-of-video punchline is sampled.
        end = root / "ending.jpg"
        run(
            base
            + [
                "-ss",
                str(max(0, duration - 0.15)),
                "-i",
                str(mp4),
                "-an",
                "-vf",
                "scale=960:960:force_original_aspect_ratio=decrease",
                "-frames:v",
                "1",
                "-y",
                str(end),
            ],
            12,
        )
        if end.exists():
            frames.append(end)
        frame_data = [
            "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()
            for path in frames[:9]
        ]
        transcript, status = "", "unavailable"
        if "Audio:" not in probe:
            status = "silent"
        elif Path(whisper_exe).is_file() and Path(whisper_model).is_file():
            wav = root / "audio.wav"
            audio = run(
                base
                + ["-i", str(mp4), "-vn", "-ac", "1", "-ar", "16000", "-y", str(wav)],
                25,
            )
            if not audio.returncode:
                result = run(
                    [
                        whisper_exe,
                        "-m",
                        whisper_model,
                        "-f",
                        str(wav),
                        "-l",
                        "zh",
                        "-otxt",
                        "-of",
                        str(root / "speech"),
                        "-nt",
                        "-np",
                        "-ng",
                        "-t",
                        "4",
                    ],
                    80,
                )
                txt = root / "speech.txt"
                if not result.returncode and txt.exists():
                    transcript = txt.read_text(encoding="utf-8-sig").strip()[:5000]
                    status = "transcribed" if transcript else "no_speech_detected"
        return PreparedVideo(
            video_id,
            title,
            frame_data,
            transcript,
            status,
            duration,
            contact_sheet(ffmpeg, frames[:9], root),
        )
