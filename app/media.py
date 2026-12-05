"""ffmpeg / Pillow helpers: placeholder images, Ken-Burns animatics, clip normalisation,
subtitle overlays, audio mixing, concatenation. Uses the ffmpeg binary bundled with
imageio-ffmpeg so nothing has to be installed system-wide (works on Windows)."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FPS = 25

_FFMPEG = None


def ffmpeg() -> str:
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    try:
        import imageio_ffmpeg
        _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        _FFMPEG = "ffmpeg"
    return _FFMPEG


def run(args: list[str], cwd: str | Path | None = None) -> str:
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args]
    flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, creationflags=flags)
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "ignore")[-1500:]
        raise RuntimeError(f"ffmpeg 失败: {err}")
    return p.stderr.decode("utf-8", "ignore")


def probe(path: str | Path) -> dict:
    """Duration / has_audio / size using `ffmpeg -i` (imageio-ffmpeg ships no ffprobe)."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, creationflags=flags)
    txt = p.stderr.decode("utf-8", "ignore")
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    size = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", txt)
    return {"duration": dur, "has_audio": "Audio:" in txt,
            "width": int(size.group(1)) if size else 0, "height": int(size.group(2)) if size else 0}


def sec_to_frames(sec: float) -> int:
    return max(1, int(round(sec * FPS)))


def frames_to_sec(n: int) -> float:
    return n / FPS


def stream_duration(path: str | Path, kind: str = "v") -> float:
    """Decode one stream and return its real duration (container metadata can lie)."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    extra = ["-vf", "scale=32:-2"] if kind == "v" else []
    p = subprocess.run([ffmpeg(), "-hide_banner", "-threads", "0", "-i", str(path), "-map", f"0:{kind}:0", *extra, "-f", "null", "-"],
                       capture_output=True, creationflags=flags)
    times = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr.decode("utf-8", "ignore"))
    if not times:
        return 0.0
    h, m, s_ = times[-1]
    return int(h) * 3600 + int(m) * 60 + float(s_)


def wav_duration(path: str | Path) -> float:
    """Duration of a PCM wav. Streaming TTS writes a placeholder length in the header
    (0x7FFFFFFF frames), so the data size is derived from the file size instead."""
    try:
        with wave.open(str(path), "rb") as w:
            rate, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            header_frames = w.getnframes()
        size = Path(path).stat().st_size
        by_size = max(0, size - 44) / float(rate * ch * sw)
        by_header = header_frames / float(rate)
        return by_header if abs(by_header - by_size) < 0.5 else by_size
    except Exception:
        return probe(path)["duration"]


# ------------------------------------------------------------------ fonts
_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf", r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for f in _FONT_CANDIDATES:
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=fnt) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


# ------------------------------------------------------------------ sizes
def frame_size(aspect: str, base: int = 720) -> tuple[int, int]:
    if aspect == "9:16":
        return base, int(base * 16 / 9) // 2 * 2
    if aspect == "1:1":
        return base, base
    if aspect == "4:3":
        return int(base * 4 / 3) // 2 * 2, base
    if aspect == "3:4":
        return base, int(base * 4 / 3) // 2 * 2
    return int(base * 16 / 9) // 2 * 2, base


def image_size_param(aspect: str, kind: str = "frame") -> str:
    """Size strings accepted by wan2.7-image (see LumenX model catalog)."""
    if kind == "character":
        return "1280*720"
    if kind == "prop":
        return "1024*1024"
    return {"16:9": "1280*720", "9:16": "720*1280", "1:1": "1024*1024"}.get(aspect, "1280*720")


# ------------------------------------------------------------------ mock image
def placeholder_image(out: str | Path, title: str, body: str, size: tuple[int, int], tag: str = "",
                      refs: list | None = None) -> Path:
    w, h = size
    seed = int(hashlib.md5((title + body).encode()).hexdigest()[:6], 16)
    c1 = ((seed >> 16) % 120 + 40, (seed >> 8) % 120 + 30, seed % 120 + 60)
    c2 = (c1[2] // 3, c1[0] // 3, c1[1] // 2 + 20)
    im = Image.new("RGB", (w, h), c1)
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3)))
    # a few soft shapes so the Ken-Burns motion is visible
    for i in range(6):
        r = (seed * (i + 3)) % (min(w, h) // 3) + 30
        x = (seed * (i + 7)) % w
        y = (seed * (i + 11)) % h
        d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255, 60), width=2)
    pad = int(w * 0.06)
    f1, f2, f3 = font(max(22, w // 26)), font(max(16, w // 46)), font(max(14, w // 60))
    d.text((pad, pad), title, font=f1, fill=(255, 255, 255))
    y = pad + int(f1.size * 1.6)
    for line in _wrap(d, body, f2, w - 2 * pad)[:9]:
        d.text((pad, y), line, font=f2, fill=(235, 235, 245))
        y += int(f2.size * 1.45)
    # paste reference (anchor) thumbnails to show which anchors the frame is conditioned on
    tx = w - pad
    th = int(min(w, h) * 0.2)
    for r in (refs or [])[:4][::-1]:
        try:
            ref = Image.open(r).convert("RGB")
            ref.thumbnail((int(th * 1.6), th))
            tx -= ref.width
            im.paste(ref, (tx, h - pad - th - f3.size - 10))
            d.rectangle([tx, h - pad - th - f3.size - 10, tx + ref.width, h - pad - th - f3.size - 10 + ref.height], outline=(255, 255, 255), width=2)
            tx -= 10
        except Exception:
            pass
    d.text((pad, h - pad - f3.size), (tag or "模拟模式 · 配置 DashScope Key 后生成真实画面"), font=f3, fill=(255, 255, 255))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, quality=92)
    return out


def silent_wav(out: str | Path, seconds: float, rate: int = 24000) -> Path:
    n = int(seconds * rate)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        # very soft tone bursts so the mock voice track is audible as a placeholder
        frames = bytearray()
        for i in range(n):
            t = i / rate
            env = 0.5 * (1 + math.sin(2 * math.pi * 3 * t)) if (t % 0.4) < 0.25 else 0
            frames += struct.pack("<h", int(600 * env * math.sin(2 * math.pi * 220 * t)))
        w.writeframes(bytes(frames))
    return Path(out)


# ------------------------------------------------------------------ animatic
_MOVES = {
    "push": ("min(zoom+0.0011,1.25)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
    "pull": ("if(eq(on,0),1.25,max(zoom-0.0011,1.0))", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
    "left": ("1.18", "(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"),
    "right": ("1.18", "(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"),
    "up": ("1.18", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*(1-on/{n})"),
    "down": ("1.18", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*on/{n}"),
    "static": ("min(zoom+0.0003,1.06)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
}


def movement_key(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in ("推", "push", "dolly in", "zoom in", "拉近")):
        return "push"
    if any(k in t for k in ("拉", "pull", "zoom out", "后退")):
        return "pull"
    if any(k in t for k in ("左", "left")):
        return "left"
    if any(k in t for k in ("右", "right", "跟", "移", "pan", "track")):
        return "right"
    if any(k in t for k in ("升", "上摇", "tilt up", "crane up")):
        return "up"
    if any(k in t for k in ("降", "下摇", "tilt down")):
        return "down"
    return "static"


def animatic(image: str | Path, out: str | Path, duration: float, size: tuple[int, int], movement: str = "") -> Path:
    w, h = size
    n = max(1, int(duration * FPS))
    z, x, y = _MOVES[movement_key(movement)]
    vf = (f"scale={w*2}:{h*2}:force_original_aspect_ratio=increase,crop={w*2}:{h*2},"
          f"zoompan=z='{z}':x='{x.format(n=n)}':y='{y.format(n=n)}':d=1:s={w}x{h}:fps={FPS},format=yuv420p")
    run(["-loop", "1", "-framerate", FPS, "-i", image, "-vf", vf, "-frames:v", n, "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", out])
    return Path(out)


# ------------------------------------------------------------------ subtitles
def subtitle_png(text: str, size: tuple[int, int], out: str | Path) -> Path:
    w, h = size
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fs = max(20, int(min(w, h) * 0.045))
    fnt = font(fs)
    lines = _wrap(d, text, fnt, int(w * 0.86))[:3]
    lh = int(fs * 1.35)
    y = h - int(h * 0.07) - lh * len(lines)
    for line in lines:
        tw = d.textlength(line, font=fnt)
        x = (w - tw) / 2
        d.text((x, y), line, font=fnt, fill=(255, 255, 255, 255), stroke_width=max(2, fs // 12), stroke_fill=(0, 0, 0, 230))
        y += lh
    im.save(out)
    return Path(out)


# ------------------------------------------------------------------ normalise one shot
def build_clip(*, video: str | Path, out: str | Path, size: tuple[int, int], duration: float,
               voices: list | None = None, native_volume: float = 1.0,
               subtitles: list | None = None, fade_in: bool = False, fade_out: bool = False,
               crf: int = 16) -> Path:
    """Scale/crop to size, fixed fps, exact duration (freeze last frame if needed),
    mix native audio + voice tracks [(path, delay_s)], timed subtitle overlays [(png, start, end)] -> uniform mp4."""
    w, h = size
    info = probe(video)
    vdur = info["duration"] or duration
    args: list = ["-i", video]
    idx = 1
    sub_inputs = []
    voice_inputs = []
    for png, st, en in (subtitles or []):
        args += ["-i", png]
        sub_inputs.append((idx, st, en))
        idx += 1
    for vp, delay in (voices or []):
        args += ["-i", vp]
        voice_inputs.append((idx, delay))
        idx += 1
    duration = frames_to_sec(sec_to_frames(duration))     # snap to whole frames
    pad = max(0.0, duration - vdur) + 1.0                  # always pad, then trim exactly
    v = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={FPS},setsar=1"
    v += f",tpad=stop_mode=clone:stop_duration={pad:.2f}"
    v += f",trim=end_frame={sec_to_frames(duration)},setpts=PTS-STARTPTS"
    if fade_in:
        v += ",fade=t=in:st=0:d=0.4"
    if fade_out:
        v += f",fade=t=out:st={max(0, duration-0.5):.2f}:d=0.5"
    v += "[v0]"
    fc = [v]
    vlabel = "[v0]"
    for k, (si, st, en) in enumerate(sub_inputs):
        fc.append(f"{vlabel}[{si}:v]overlay=0:0:format=auto:enable='between(t,{st:.2f},{en:.2f})'[vs{k}]")
        vlabel = f"[vs{k}]"
    alabels = []
    if info["has_audio"] and native_volume > 0:
        fc.append(f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={native_volume:.2f},apad,atrim=0:{duration:.2f}[an]")
        alabels.append("[an]")
    for k, (vi, delay) in enumerate(voice_inputs):
        ms = int(delay * 1000)
        fc.append(f"[{vi}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={ms}|{ms},apad,atrim=0:{duration:.2f}[av{k}]")
        alabels.append(f"[av{k}]")
    if not alabels:
        fc.append(f"anullsrc=r=44100:cl=stereo,atrim=0:{duration:.2f}[asil]")
        alabels.append("[asil]")
    if len(alabels) > 1:
        fc.append(f"{''.join(alabels)}amix=inputs={len(alabels)}:duration=longest:normalize=0[aout]")
        alabel = "[aout]"
    else:
        alabel = alabels[0]
    args += ["-filter_complex", ";".join(fc), "-map", vlabel, "-map", alabel,
             "-t", f"{duration:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
             "-r", FPS, "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", out]
    run(args)
    return Path(out)


def concat(clips: list[str | Path], out: str | Path, bgm: str | Path | None = None, bgm_volume: float = 0.22) -> Path:
    out = Path(out)
    work = out.parent
    lst = work / "_concat.txt"
    lst.write_text("".join(f"file '{Path(c).resolve().as_posix()}'\n" for c in clips), encoding="utf-8")
    joined = work / "_joined.mp4" if bgm else out
    run(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", joined])
    if bgm:
        total = probe(joined)["duration"]
        fo = max(0.0, total - 2.0)
        run(["-i", joined, "-stream_loop", "-1", "-i", bgm, "-filter_complex",
             f"[1:a]volume={bgm_volume},afade=t=out:st={fo:.2f}:d=2,atrim=0:{total:.2f}[b];[0:a][b]amix=inputs=2:duration=first:normalize=0[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
        try:
            joined.unlink()
        except Exception:
            pass
    try:
        lst.unlink()
    except Exception:
        pass
    return out


def pad_audio(src: str | Path, out: str | Path, min_sec: float = 3.0, lead: float = 0.2) -> Path:
    """Mono 24k wav with a short lead-in, padded with silence to at least min_sec
    (Wan driving audio rejects very short clips)."""
    ms = int(lead * 1000)
    run(["-i", src, "-af", f"adelay={ms}|{ms},apad=whole_dur={min_sec:.2f}", "-ac", "1", "-ar", "24000", out])
    return Path(out)


def restore_length(synced: str | Path, source: str | Path, out: str | Path, tolerance: float = 0.15) -> Path:
    """videoretalk trims silence off the driving audio and cuts the picture to match. Keep its
    lip-synced head, append the rest of the source picture and pad the audio with silence.
    `out` may be the same file as `synced`."""
    synced, source, out = Path(synced), Path(source), Path(out)
    have, want = stream_duration(synced, "v"), stream_duration(source, "v")
    if have <= 0 or want - have <= tolerance:
        if synced != out:
            out.write_bytes(synced.read_bytes())
        return out
    info = probe(source)
    w, h = info["width"], info["height"]
    norm = f"scale={w}:{h},setsar=1,fps={FPS},format=yuv420p"
    graph = (f"[0:v]{norm},setpts=PTS-STARTPTS[head];"
             f"[1:v]{norm},trim=start={have:.3f},setpts=PTS-STARTPTS[tail];"
             "[head][tail]concat=n=2:v=1:a=0[v]")
    maps = ["-map", "[v]"]
    if probe(synced)["has_audio"]:
        graph += f";[0:a]apad=whole_dur={want:.3f}[a]"
        maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    tmp = out.with_name(f"_full_{out.name}")
    run(["-i", synced, "-i", source, "-filter_complex", graph, *maps,
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-t", f"{want:.3f}", tmp])
    os.replace(tmp, out)
    return out


def mux_audio(video: str | Path, audio: str | Path, out: str | Path) -> Path:
    """Replace a clip's audio with `audio`, padded with silence to the picture length."""
    dur = stream_duration(video, "v")
    run(["-i", video, "-i", audio, "-filter_complex", f"[1:a]apad=whole_dur={dur:.3f}[a]",
         "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", out])
    return Path(out)


def lipsync_failure_marker(video: str | Path) -> Path:
    return Path(f"{video}.lipsync_failed")


TRANSITIONS = {"叠化": ("fade", 0.6), "淡入": ("fadeblack", 0.6), "淡出": ("fadeblack", 0.6),
               "黑场": ("fadeblack", 0.6), "闪白": ("fadewhite", 0.4), "划像": ("wipeleft", 0.5)}


def transition_spec(name: str) -> tuple[str, float]:
    for k, v in TRANSITIONS.items():
        if k in (name or ""):
            return v
    return ("fade", 0.04)     # hard cut (one frame)


def duck_expr(windows: list[tuple[float, float]], duck_db: float = 10.0, ramp: float = 0.3) -> str:
    """ffmpeg volume expression: 1.0 outside voice windows, -duck_db inside, with linear ramps.
    Overlapping windows are merged first so the expression stays short."""
    merged: list[list[float]] = []
    for a, b in sorted((max(0.0, a), b) for a, b in windows if b > a):
        if merged and a <= merged[-1][1] + 2 * ramp:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    if not merged:
        return "1"
    g = 10 ** (-duck_db / 20)
    parts = [f"clip((t-{a - ramp:.2f})/{ramp},0,1)*clip(({b + ramp:.2f}-t)/{ramp},0,1)" for a, b in merged]
    inside = parts[0]
    for p_ in parts[1:]:
        inside = f"max({inside},{p_})"
    return f"1-{1 - g:.4f}*{inside}"


def concat_xfade(clips: list, durations: list[float], transitions: list[str], out: str | Path,
                 bgm: str | Path | None = None, bgm_volume: float = 0.22, crf: int = 18,
                 voice_windows: list[list[tuple[float, float]]] | None = None,
                 duck_db: float = 10.0) -> tuple[Path, list[float]]:
    """Join uniform clips with real xfade/acrossfade transitions (transitions[i] = into clip i).
    Returns (path, start time of every clip in the final timeline)."""
    n = len(clips)
    if n == 1:
        p = concat(clips, out, bgm=bgm, bgm_volume=bgm_volume)
        return p, [0.0]
    measured = [min(stream_duration(c, "v"), stream_duration(c, "a")) or durations[i] for i, c in enumerate(clips)]
    durations = [round(min(a, b), 3) for a, b in zip(durations, measured)]
    args: list = []
    for c in clips:
        args += ["-i", c]
    fc, starts = [], [0.0]
    vprev, aprev = "[0:v]", "[0:a]"
    length = durations[0]
    for i in range(1, n):
        kind, d = transition_spec(transitions[i])
        d = max(0.08, min(d, durations[i - 1] / 3, durations[i] / 3))   # >= 2 frames
        off = max(0.0, length - d)
        vo, ao = f"[v{i}]", f"[a{i}]"
        fc.append(f"{vprev}[{i}:v]xfade=transition={kind}:duration={d:.2f}:offset={off:.2f}{vo}")
        fc.append(f"{aprev}[{i}:a]acrossfade=d={d:.2f}:c1=tri:c2=tri{ao}")
        starts.append(off)
        length = off + durations[i]
        vprev, aprev = vo, ao
    alabel = aprev
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]
        fo = max(0.0, length - 2.5)
        duck = ""
        if voice_windows:      # spec §7.2: music drops while someone speaks
            wins = [(starts[i] + a, starts[i] + b) for i, ws in enumerate(voice_windows[:n]) for a, b in ws]
            duck = f",volume='{duck_expr(wins, duck_db)}':eval=frame"
        fc.append(f"[{n}:a]volume={bgm_volume}{duck},afade=t=in:d=1.5,afade=t=out:st={fo:.2f}:d=2.5,atrim=0:{length:.2f}[bg]")
        fc.append(f"{aprev}[bg]amix=inputs=2:duration=first:normalize=0[amix]")
        alabel = "[amix]"
    args += ["-filter_complex", ";".join(fc), "-map", vprev, "-map", alabel, "-t", f"{length:.2f}",
             "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", FPS,
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    run(args)
    vd, ad = stream_duration(out, "v"), stream_duration(out, "a")
    if abs(vd - length) > 0.3 or abs(ad - length) > 0.3:
        # never ship a frozen/truncated picture: fall back to a plain join and report it
        log = Path(out).with_suffix(".xfade_error.txt")
        log.write_text(f"xfade output video={vd:.2f}s audio={ad:.2f}s expected={length:.2f}s; fell back to plain concat\n",
                       encoding="utf-8")
        p = concat(clips, out, bgm=bgm, bgm_volume=bgm_volume)
        starts, acc = [], 0.0
        for dd in durations:
            starts.append(acc)
            acc += dd
        return p, starts
    return Path(out), starts


def loudness(path: str | Path) -> dict:
    """Integrated loudness (LUFS), true peak (dBTP) and loudness range via ebur128."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    p = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                        "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, creationflags=flags)
    txt = p.stderr.decode("utf-8", "ignore")
    summ = txt[txt.rfind("Summary:"):] if "Summary:" in txt else txt
    i = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", summ)
    tp = re.search(r"Peak:\s*(-?[\d.]+)\s*dBFS", summ)
    lra = re.search(r"LRA:\s*(-?[\d.]+)\s*LU", summ)
    return {"lufs": float(i.group(1)) if i else None, "true_peak_db": float(tp.group(1)) if tp else None,
            "lra": float(lra.group(1)) if lra else None}


def loudnorm(src: str | Path, out: str | Path, target_i: float = -16.0, target_tp: float = -1.0) -> Path:
    """Two-pass EBU R128 normalisation of the audio; video stream copied untouched."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    first = f"loudnorm=I={target_i}:TP={target_tp}:LRA=11:print_format=json"
    p = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-i", str(src), "-af", first, "-f", "null", "-"],
                       capture_output=True, creationflags=flags)
    txt = p.stderr.decode("utf-8", "ignore")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", txt, re.S)
    af = first.replace(":print_format=json", "")
    if m:
        j = json.loads(m.group(0))
        af += (f":measured_I={j['input_i']}:measured_TP={j['input_tp']}:measured_LRA={j['input_lra']}"
               f":measured_thresh={j['input_thresh']}:offset={j['target_offset']}:linear=true")
    run(["-i", src, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", af + ",aresample=44100",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
    return Path(out)


def join_music(parts: list[str | Path], out: str | Path, xfade: float = 2.0) -> Path:
    """Join generated music segments with crossfades."""
    if len(parts) == 1:
        run(["-i", parts[0], "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", out])
        return Path(out)
    args: list = []
    for p_ in parts:
        args += ["-i", p_]
    fc, prev = [], "[0:a]"
    for i in range(1, len(parts)):
        lab = f"[m{i}]"
        fc.append(f"{prev}[{i}:a]acrossfade=d={xfade}:c1=tri:c2=tri{lab}")
        prev = lab
    run(args + ["-filter_complex", ";".join(fc), "-map", prev, "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", out])
    return Path(out)


def ambient_score(out: str | Path, seconds: float, mood: str = "calm") -> Path:
    """Procedural ambient pad (no copyrighted material): slow evolving chords + soft noise bed."""
    chords = {"calm": [(220.0, 277.18, 329.63), (196.0, 246.94, 293.66), (174.61, 220.0, 261.63), (196.0, 246.94, 329.63)],
              "tense": [(110.0, 130.81, 164.81), (103.83, 123.47, 155.56), (98.0, 116.54, 146.83), (110.0, 130.81, 155.56)]}
    seq = chords.get(mood, chords["calm"])
    seg = 6.0
    parts = []
    for i, ch in enumerate(seq):
        tone = "+".join(f"0.06*sin(2*PI*{f}*t)*(0.6+0.4*sin(2*PI*0.11*t+{j}))" for j, f in enumerate(ch))
        parts.append(f"if(between(mod(t,{seg*len(seq)}),{i*seg},{(i+1)*seg}),{tone},0)")
    expr = "+".join(parts)
    run(["-f", "lavfi", "-i", f"aevalsrc='{expr}':s=44100:d={seconds:.2f}",
         "-f", "lavfi", "-i", f"anoisesrc=c=brown:a=0.015:d={seconds:.2f}:r=44100",
         "-filter_complex", "[0:a]lowpass=f=1800,aecho=0.8:0.85:600|1100:0.35|0.25[p];[1:a]lowpass=f=500[n];"
         "[p][n]amix=inputs=2:normalize=0,afade=t=in:d=2,aformat=channel_layouts=stereo[a]",
         "-map", "[a]", "-ac", "2", "-c:a", "pcm_s16le", out])
    return Path(out)


def extract_frame(video: str | Path, out: str | Path, at: float = 0.5, last: bool = False) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if last:
        d = probe(video)["duration"]
        at = max(0.0, d - 0.15)
    run(["-ss", f"{at:.2f}", "-i", video, "-frames:v", "1", "-q:v", "2", out])
    return out


def sample_frames(video: str | Path, out_dir: str | Path, prefix: str = "frame", count: int = 4) -> list[Path]:
    """Extract `count` ordered frames spanning start -> middle -> true end of a video."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = probe(video)["duration"] or 4.0
    count = max(2, count)
    t_start = min(0.15, dur * 0.05)
    t_end = max(t_start, dur - 0.15)
    if count == 2:
        positions = [t_start, t_end]
    else:
        step = (t_end - t_start) / (count - 1)
        positions = [t_start + i * step for i in range(count)]
    paths: list[Path] = []
    for idx, ts in enumerate(positions):
        fp = out_dir / f"{prefix}_{idx:02d}_{int(ts*100):04d}.jpg"
        try:
            extract_frame(video, fp, at=ts, last=False)
            if fp.exists() and fp.stat().st_size > 0:
                paths.append(fp)
        except Exception:
            continue
    return paths


def detect_glitches(video: str | Path) -> dict:
    """Scan a video with ffmpeg blackdetect + freezedetect + volumedetect."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    info = probe(video)
    vf = "blackdetect=d=0.30:pix_th=0.10,freezedetect=n=-50dB:d=1.20"
    cmd = [ffmpeg(), "-hide_banner", "-i", str(video), "-vf", vf]
    if info["has_audio"]:
        cmd += ["-af", "volumedetect"]
    cmd += ["-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=flags)
    txt = p.stderr.decode("utf-8", "ignore")

    blacks = []
    for m in re.finditer(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", txt):
        blacks.append({"start": float(m.group(1)), "end": float(m.group(2)), "duration": float(m.group(3))})

    freezes = []
    starts = [float(x) for x in re.findall(r"lavfi\.freezedetect\.freeze_start:\s*([\d.]+)", txt)]
    ends = [float(x) for x in re.findall(r"lavfi\.freezedetect\.freeze_end:\s*([\d.]+)", txt)]
    durs = [float(x) for x in re.findall(r"lavfi\.freezedetect\.freeze_duration:\s*([\d.]+)", txt)]
    for i, st in enumerate(starts):
        en = ends[i] if i < len(ends) else info["duration"]
        du = durs[i] if i < len(durs) else max(0.0, en - st)
        freezes.append({"start": round(st, 2), "end": round(en, 2), "duration": round(du, 2)})

    mean_vol = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", txt)
    max_vol = re.search(r"max_volume:\s*([-\d.]+)\s*dB", txt)
    return {
        "duration": info["duration"],
        "has_audio": info["has_audio"],
        "black_intervals": blacks,
        "freeze_intervals": freezes,
        "mean_volume_db": float(mean_vol.group(1)) if mean_vol else None,
        "max_volume_db": float(max_vol.group(1)) if max_vol else None,
    }


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
