"""Skills ("/" commands on the home page) and visual style presets."""
from __future__ import annotations

import json
from pathlib import Path

SKILLS: list[dict] = [
    {
        "id": "short_drama", "name": "短剧创作", "tagline": "2分钟1集，5秒抓住观众", "category": "影视创作",
        "defaults": {"aspect": "9:16", "target_duration": 60, "narrative_mode": "dialogue", "style_id": "cinematic_realism"},
        "guide": "竖屏短剧/漫剧。开场3-5秒必须有强钩子（冲突、反转、悬念或高能画面）；节奏快，每个镜头2-5秒；"
                 "人物关系清晰，台词口语化、有情绪张力；结尾留一个反转或悬念引导下一集。对白为主。",
        "example": "霸总误把女主当成小偷，结果发现她是失散多年的妹妹",
    },
    {
        "id": "movie", "name": "电影创作", "tagline": "让灵感开启，想象力登上银幕", "category": "影视创作",
        "defaults": {"aspect": "16:9", "target_duration": 60, "narrative_mode": "dialogue", "style_id": "cinematic_realism"},
        "guide": "横屏电影感短片。讲究镜头语言：建立镜头→推进→情绪特写→收尾空镜；景别有变化，运镜有动机；"
                 "光影与色调服务情绪；台词克制，多用画面讲故事。",
        "example": "雨夜狐仙借伞",
    },
    {
        "id": "news", "name": "资讯播报", "tagline": "热点资讯，一键成片", "category": "营销",
        "defaults": {"aspect": "9:16", "target_duration": 45, "narrative_mode": "narration", "style_id": "cinematic_realism"},
        "guide": "资讯/知识播报。设置一位主播角色（新闻演播室或街头出镜），以旁白为主线：标题钩子→3个关键信息点→总结。"
                 "画面交替使用主播镜头与信息画面（相关场景、数据可视化、示意图）。语言简洁准确，不编造未提供的数据。",
        "example": "用45秒讲清楚什么是大模型Agent",
    },
    {
        "id": "product", "name": "商品种草", "tagline": "一眼心动，让好物自带说服力", "category": "营销",
        "defaults": {"aspect": "9:16", "target_duration": 30, "narrative_mode": "narration", "style_id": "cinematic_realism"},
        "guide": "电商种草短视频。商品是核心主体（若用户上传了商品图，必须把它作为道具主体并锁定外观）。结构：痛点/场景钩子→"
                 "产品亮相（特写、质感）→2-3个卖点演示→使用场景/效果→行动号召。旁白口语化、有感染力；"
                 "画面中不要生成大段文字，品牌名/卖点留给字幕。",
        "example": "一款便携咖啡杯，主打保温12小时、单手开盖",
    },
    {
        "id": "app_promo", "name": "APP推广", "tagline": "亮点一镜呈现，下载快人一步", "category": "营销",
        "defaults": {"aspect": "9:16", "target_duration": 25, "narrative_mode": "narration", "style_id": "stylized_3d_animation"},
        "guide": "APP推广视频：用户痛点场景→APP解决问题的爽点时刻→核心功能2个→下载引导。节奏明快，画面干净现代。",
        "example": "一款帮你记账的AI助手APP",
    },
    {
        "id": "warm_story", "name": "暖心故事", "tagline": "把平凡日常，拍成温柔微光", "category": "创意",
        "defaults": {"aspect": "16:9", "target_duration": 60, "narrative_mode": "first_person", "style_id": "japanese_film_look"},
        "guide": "温暖治愈的生活故事，第一人称旁白（'我'）娓娓道来；画面细腻，注重光线与小细节；情绪由淡到浓，结尾温暖。",
        "example": "外婆的旧收音机",
    },
    {
        "id": "creative", "name": "创意美学", "tagline": "打破视觉边界，创造独特风格", "category": "创意",
        "defaults": {"aspect": "16:9", "target_duration": 30, "narrative_mode": "narration", "style_id": "chinese_ink_fantasy"},
        "guide": "视觉实验短片：以画面美感与意象为主，叙事可以诗意、抽象；每个镜头都应该是一张可以当壁纸的画面。",
        "example": "一滴墨在水中化作山河",
    },
    {
        "id": "showcase", "name": "商品展示", "tagline": "质感特写，高级广告大片", "category": "商品展示",
        "defaults": {"aspect": "16:9", "target_duration": 20, "narrative_mode": "narration", "style_id": "cinematic_realism"},
        "guide": "高端产品广告片（TVC）：无人或少人，聚焦产品造型、材质、光影；微距特写、环绕运镜、光线扫过；"
                 "旁白极简，像奢侈品广告。若用户上传了产品图，把它作为锁定的道具主体。",
        "example": "一支口红的高级感广告",
    },
    {
        "id": "mv", "name": "音乐MV", "tagline": "画面随旋律起舞", "category": "创意",
        "defaults": {"aspect": "16:9", "target_duration": 45, "narrative_mode": "narration", "style_id": "warm_hand_drawn_anime"},
        "guide": "音乐MV：以情绪和氛围镜头为主，很少台词；旁白可以是歌词般的短句；鼓励用户上传BGM作为配乐。",
        "example": "夏日海边的青春回忆",
    },
]

SKILL_MAP = {s["id"]: s for s in SKILLS}
SKILL_BY_NAME = {s["name"]: s for s in SKILLS}

_EXTRA_STYLES = [
    {"id": "guofeng_anime", "name_zh": "国风动漫", "subtitle_zh": "古风 · 唯美 · 2D 动画", "category": "chinese",
     "positive_prompt": "Chinese guofeng anime style, elegant 2D animation, delicate line art, soft cel shading, ancient Chinese aesthetics, flowing silk, misty mountains, warm lantern light, cinematic composition",
     "negative_prompt": "photorealistic, 3d render, western cartoon, low quality, blurry, watermark, text, deformed hands"},
    {"id": "guoman_3d", "name_zh": "3D国漫", "subtitle_zh": "仙侠 · 高精度 3D", "category": "chinese",
     "positive_prompt": "high-end Chinese 3D donghua style, xianxia fantasy, detailed 3D character rendering, flowing hanfu, glowing magical particles, epic lighting, cinematic depth of field, unreal engine quality",
     "negative_prompt": "2d flat, photorealistic live action, low poly, blurry, watermark, text, deformed"},
    {"id": "q_cartoon", "name_zh": "Q版卡通", "subtitle_zh": "可爱 · 圆润 · 明快", "category": "chinese",
     "positive_prompt": "cute chibi cartoon style, rounded shapes, big expressive eyes, bright cheerful colors, soft lighting, clean background, playful 3D-like shading",
     "negative_prompt": "realistic, dark, horror, gritty, watermark, text, deformed"},
    {"id": "commercial_ad", "name_zh": "商业广告", "subtitle_zh": "高级质感 · 棚拍光", "category": "chinese",
     "positive_prompt": "premium commercial advertising photography, studio lighting, glossy reflections, macro product detail, clean minimal background, high-end color grading, sharp focus",
     "negative_prompt": "cluttered, low quality, amateur, blurry, watermark, messy text, distorted product"},
]


def styles() -> list[dict]:
    data = json.loads((Path(__file__).resolve().parent.parent / "data" / "style_presets.json").read_text(encoding="utf-8"))
    out = []
    for p in data.get("presets", []):
        out.append({k: p.get(k, "") for k in ("id", "name_zh", "subtitle_zh", "category", "positive_prompt", "negative_prompt", "thumbnail")})
    return _EXTRA_STYLES + out


def style(style_id: str) -> dict | None:
    for s in styles():
        if s["id"] == style_id or s["name_zh"] == style_id:
            return s
    return None
