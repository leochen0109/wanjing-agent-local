"""Prompts for the nine homepage covers (spec §3).

Written to keep text out of the picture: a probe on this key showed wan2.7-image-pro draws garbled
signage even when told "no text", so none of these scenes contain signs, screens with UI, books,
packaging labels or newspapers. One shared style line keeps the nine images a set."""

STYLE = ("电影级摄影，16:9 横构图，主体清晰，浅景深，柔和而有层次的光线，色彩克制统一，深色调基底，"
         "画面干净，高细节，真实质感")
NEGATIVE = ("文字，汉字，英文字母，数字，招牌，标牌，广告牌，霓虹字，屏幕上的界面或文字，书本文字，包装标签，"
            "Logo，商标，水印，字幕，二维码，畸形手指，多余肢体，低清晰度，过曝")

PROMPTS = {
    "short_drama": "雨夜小巷屋檐下，一位年轻女子回头望向身后撑伞的男子，两人之间保持一步距离，情绪张力，"
                   "湿润的石板路反射暖色路灯光，背景虚化，没有任何招牌",
    "movie": "黄昏时分辽阔荒原上，一名披斗篷的旅人背对镜头站在高处，远方是巨大的雪山与翻涌的云海，"
             "史诗感大场景，体积光穿过云层",
    "news": "现代新闻演播室的空镜，弧形主播台与冷蓝色环境光，背后巨大的弧形屏幕只显示抽象的地球与光线，"
            "无任何文字或数字，专业广播质感",
    "product": "清晨窗边的木质桌面，一杯拿铁、一台无标识的复古相机和一束干花，柔和自然光，生活方式摄影，"
               "温暖奶油色调，所有物品都没有标签和文字",
    "app_promo": "一只手握着一部无边框手机，屏幕只显示柔和流动的彩色渐变光，没有界面元素，"
                 "手机周围环绕发光的抽象粒子与光带，深色背景，科技感产品广告",
    "warm_story": "夏日傍晚的老街窗边，祖母与小孙女一起剥豆子，夕阳暖光从木窗照进来，胶片颗粒感，怀旧温暖色调",
    "creative": "东方水墨意境的超现实画面，一叶小舟漂浮在云海之上，远山如墨染，一只白鹤掠过，"
                "留白构图，淡雅青灰与一点朱红",
    "showcase": "高端静物棚拍，一瓶无标签的琥珀色香水立在黑色石材台面上，侧逆光勾勒玻璃轮廓，"
                "水珠细节，微距质感，奢华广告摄影",
    "mv": "夜晚海边，一位歌手的剪影站在礁石上，身后是满天星河与发光的海浪，蓝紫色调，强烈氛围感，音乐电影质感",
}


def prompt_for(skill_id: str) -> str:
    base = PROMPTS.get(skill_id)
    if not base:
        raise KeyError(f"没有为技能 {skill_id} 准备封面提示词")
    return f"{base}。{STYLE}"
