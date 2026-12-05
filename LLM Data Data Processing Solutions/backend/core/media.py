"""ffmpeg helpers (imageio-ffmpeg bundles the binary, so nothing extra to install on Windows)."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

_FF = None
NOWIN = 0x08000000 if sys.platform == "win32" else 0


def ffmpeg() -> str:
    global _FF
    if _FF is None:
        try:
            import imageio_ffmpeg
            _FF = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            _FF = "ffmpeg"
    return _FF


def run(args: list) -> None:
    p = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *map(str, args)],
                       capture_output=True, creationflags=NOWIN)
    if p.returncode:
        raise RuntimeError("ffmpeg: " + p.stderr.decode("utf-8", "ignore")[-600:])


def probe(path: str | Path) -> dict:
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, creationflags=NOWIN)
    txt = p.stderr.decode("utf-8", "ignore")
    dur = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    v = re.search(r"Stream #\S+.*Video: (\w+).*?, (\d{2,5})x(\d{2,5})", txt)
    return {"duration_s": dur, "codec": v.group(1) if v else None,
            "width": int(v.group(2)) if v else None, "height": int(v.group(3)) if v else None,
            "has_audio": bool(re.search(r"Stream #\S+.*Audio:", txt)),
            "has_subtitle_stream": bool(re.search(r"Stream #\S+.*Subtitle:", txt))}


def decodable(path: str | Path) -> tuple[bool, str]:
    """True if the first video frame decodes and the file is not truncated."""
    if not Path(path).exists() or Path(path).stat().st_size < 64:
        return False, "file missing or empty"
    p = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"],
                       capture_output=True, creationflags=NOWIN)
    err = p.stderr.decode("utf-8", "ignore").strip()
    if p.returncode or err:
        return False, (err or f"ffmpeg exit {p.returncode}")[:300]
    return True, "first frame decoded"


def frames(path: str | Path, fractions=(0.1, 0.5, 0.9), width: int = 640) -> list[bytes]:
    info = probe(path)
    d = info["duration_s"] or 1.0
    out = []
    for f in fractions:
        p = subprocess.run([ffmpeg(), "-v", "error", "-ss", f"{max(0, d * f):.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", f"scale={width}:-2", "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True, creationflags=NOWIN)
        if p.stdout:
            out.append(p.stdout)
    return out


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


FONTS = [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\arialbd.ttf",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/System/Library/Fonts/PingFang.ttc"]


def font(size: int):
    from PIL import ImageFont
    for f in FONTS:
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                pass
    return ImageFont.load_default()
