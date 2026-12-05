"""Module 1-3: parsing, classification, decomposition, rubric (spec §8 expected results)."""
from backend.core.db import session
from backend.services import requirement as req, rubric as rub, taxonomy

BEACH = "Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio."


def test_beach_demo_parse_matches_spec():
    p = req.rule_parse(BEACH)
    assert p["subject"] == "person" and p["setting"] == "beach" and p["time_of_day"] == "sunset"
    assert p["action"] == "running" and p["style"] == "cinematic"
    assert p["duration_s"] == 10 and p["aspect_ratio"] == "16:9"
    assert p["_missing"] == [] and p["_ambiguities"] == []


def test_beach_demo_classification_and_rubric():
    with session() as s:
        r = req.create_requirement(s, BEACH, source="expert", use_llm=False)
        t = req.make_task(s, r, BEACH, r.parsed, "expert", "manual", "g-beach")
        assert (t.parent_category, t.subcategory, t.difficulty) == ("Video Generation", "Text-to-Video", "medium")
        crit = rub.criteria(s, rub.latest(s, t.id).id)
        assert len(crit) == 7
        assert sorted(c.dimension for c in crit if c.type == "hard") == ["Aspect ratio", "Duration", "Playable file"]
        assert sorted(c.dimension for c in crit if c.type == "soft") == ["Action", "Setting", "Style", "Subject"]
        assert abs(sum(c.weight for c in crit) - 100) < 0.05


def test_chinese_vertical_with_subtitles():
    p = req.rule_parse("生成一段 8 秒的竖屏 9:16 短视频：一只小狗在公园草地上奔跑，写实风格，配上字幕。")
    assert p["duration_s"] == 8 and p["aspect_ratio"] == "9:16" and p["subject"] == "dog"
    assert p["setting"] == "park" and p["action"] == "running" and p["subtitles"] is True


def test_whole_word_matching():
    p = req.rule_parse("Make a 4-second vertical 9:16 vintage film grain clip of a cat jumping onto a sofa.")
    assert "time_of_day" not in p          # "grain" must not match "rain"
    assert p["style"] == "vintage" and p["subject"] == "cat"


def test_operations_and_targets():
    assert req.rule_parse("Add English subtitles to this 30-second interview video and export as mp4.")["operation"] == "add_subtitles"
    trim = req.rule_parse("把这段视频剪掉前 3 秒，只保留 20 秒中间部分，导出 mp4。")
    assert trim["operation"] == "trim" and trim["duration_s"] == 20
    exp = req.rule_parse("Export this 4K clip as a 720p webm for the web.")
    assert exp["operation"] == "export" and exp["resolution"] == 720 and exp["format"] == "webm"


def test_approximate_duration_and_missing_info():
    p = req.rule_parse("生成一段约 20 秒的水墨国风视频：一只老鹰在山顶飞翔，16:9，配旁白。")
    assert p["duration_s"] == 20 and p.get("duration_approx") is True and p["narration"] is True
    q = req.rule_parse("Make a video of a dog swimming.")
    assert set(q["_missing"]) == {"duration", "aspect_ratio"}


def test_ambiguity_detection():
    p = req.rule_parse("Generate a 10-second video of a person running, vertical 9:16 for TikTok but also 16:9 widescreen.")
    assert any("画幅" in a for a in p["_ambiguities"])


def test_variants_and_edge_cases_are_labelled():
    with session() as s:
        r = req.create_requirement(s, "Make a 6-second 1:1 video of a robot dancing in a studio, anime style.", source="real", use_llm=False)
        ts = req.generate_tasks(s, r, variants=True, edge_cases=True)
        origins = {t.origin for t in ts}
        assert {"real", "synthetic", "edge_case"} <= origins
        assert len({t.fingerprint for t in ts}) == len(ts)
        assert len({t.group_key for t in ts}) == 1                     # one leakage group per requirement
        again = req.generate_tasks(s, r, variants=True, edge_cases=True)
        assert again == []                                              # dedup by fingerprint


def test_classifier_routes_other_categories():
    with session() as s:
        for text, leaf in [("Trim the clip to keep only the last 8 seconds.", "Video Trimming"),
                           ("Export this 4K clip as a 720p webm.", "Export & Format"),
                           ("Image-to-video: animate this photo so the steam rises, 5 seconds.", "Image-to-Video")]:
            node, _ = taxonomy.classify(s, text, req.rule_parse(text))
            assert node.name == leaf, text
