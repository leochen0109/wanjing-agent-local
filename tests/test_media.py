from app import media


def test_frame_sizes():
    assert media.frame_size("16:9") == (1280, 720)
    assert media.frame_size("9:16") == (720, 1280)
    assert media.frame_size("1:1") == (720, 720)


def test_movement_keys():
    assert media.movement_key("缓慢推进") == "push"
    assert media.movement_key("拉远") == "pull"
    assert media.movement_key("左摇") == "left"
    assert media.movement_key("固定") == "static"


def test_clip_pipeline(tmp_path):
    size = media.frame_size("16:9")
    img = media.placeholder_image(tmp_path / "a.jpg", "S01", "测试画面", size)
    vid = media.animatic(img, tmp_path / "a.mp4", 3, size, "推镜")
    voice = media.silent_wav(tmp_path / "v.wav", 1.5)
    sub = media.subtitle_png("你好，世界", size, tmp_path / "s.png")
    clip = media.build_clip(video=vid, out=tmp_path / "c.mp4", size=size, duration=4,
                            voices=[(voice, 0.2)], subtitles=[(sub, 0.2, 3.9)], fade_in=True)
    info = media.probe(clip)
    assert info["has_audio"] and abs(info["duration"] - 4) < 0.2
    final = media.concat([clip, clip], tmp_path / "final.mp4", bgm=voice)
    assert abs(media.probe(final)["duration"] - 8) < 0.3


def test_pad_audio(tmp_path):
    w = media.silent_wav(tmp_path / "s.wav", 1.0)
    out = media.pad_audio(w, tmp_path / "p.wav", 3.0)
    assert abs(media.wav_duration(out) - 3.0) < 0.05


def test_srt_time():
    assert media.srt_time(3723.456) == "01:02:03,456"


def test_xfade_chain_keeps_full_video_length(tmp_path):
    """Regression: a clip requested 0.04 s longer than its source used to end the xfade chain early,
    leaving a frozen picture under a full-length audio track."""
    size = media.frame_size("16:9", 360)
    img = media.placeholder_image(tmp_path / "r.jpg", "R", "x", size)
    src = media.animatic(img, tmp_path / "r.mp4", 4.0, size, "push")
    req = [5.0, 4.04, 4.0, 4.04, 5.0]
    clips = [media.build_clip(video=src, out=tmp_path / f"c{i}.mp4", size=size, duration=d) for i, d in enumerate(req)]
    out, starts = media.concat_xfade(clips, req, ["", "切", "叠化", "切", "淡出"], tmp_path / "final.mp4")
    v, a = media.stream_duration(out, "v"), media.stream_duration(out, "a")
    assert abs(v - a) < 0.2 and v > 19.5
    assert not (tmp_path / "final.xfade_error.txt").exists()
