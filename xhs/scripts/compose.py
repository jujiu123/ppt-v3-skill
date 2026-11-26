#!/usr/bin/env python3
"""排版引擎：把 PPT 页面图排成小红书 3:4 笔记图（1242×1660）。通常由 build_batch.py 调用。

单独用法:
  python3 compose.py spec.json                       # 按 spec 出若干张图
  python3 compose.py --check-scene 场景图 "x1,y1,…,x4,y4" 校对.png   # 场景屏幕四角校对
  python3 compose.py --compare 参考版式图 我们的图 对照.jpg           # 版式复刻并排对照

spec.json:
{
  "slides_dir": "/abs/slides",      # 幻灯片 PNG（按文件名自然排序，页码从 1 开始）
  "out_dir": "/abs/out",            # 生成 01.png 02.png …
  "style": {"palette": "奶油杏", "font": "round"},   # 见 DEFAULT_STYLE / PALETTES
  "images": [
    {"layout": "sandwich", "pages": [1, 10], "title": "心理健康主题班会\n《你好，我的情绪小怪兽》", "sub": "23页可编辑 · 附逐字稿"},
    {"layout": "pair", "pages": [2, 3]},
    {"layout": "strip", "pages": [4, 5, 6]},
    {"layout": "scene", "pages": [1], "scene": "教室一体机_挂钟"}
  ]
}
各版式字段见 references/配置格式.md。
"""
import glob
import json
import os
import re
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

W, H = 1242, 1660
HERE = os.path.dirname(os.path.abspath(__file__))
SCENE_DIR = os.path.join(HERE, "..", "assets", "scenes")
LAYOUT_DIR = os.path.join(HERE, "..", "assets", "layouts")

FONT_CANDIDATES = [
    (r"C:\Windows\Fonts\msyhbd.ttc", 0),
    (r"C:\Windows\Fonts\msyh.ttc", 0),
    (r"C:\Windows\Fonts\simhei.ttf", 0),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),  # W6
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 1),
]
# 字体风格 → fontconfig 匹配串；按 PPT 气质选（童趣用 round/wawa/hand，国风用 song/kai/xingkai，学术商务用 hei）
FONT_FAMILIES = {
    "hei": None,
    "song": "Songti SC:style=Black",
    "kai": "Kaiti SC:style=Black",
    "round": "Yuanti SC:style=Bold",
    "hand": "HanziPen SC:style=Bold",
    "wawa": "Wawati SC",
    "xingkai": "Xingkai SC:style=Bold",
    "weibei": "Weibei SC:style=Bold",
}
_font_files = {}

# 当前这张图的风格；main() 按 spec["style"] + 单张图 "style" 覆盖
# 浅色渐变色卡：bg=左上浅色，bg2=右下深一档，text=标题色，accent=点缀色。按 PPT 主色挑同色系。
PALETTES = {
    "雾霾蓝": {"bg": "#f3f6fb", "bg2": "#dde6f2", "text": "#1d3557", "accent": "#3d6fb6"},
    "浅灰白": {"bg": "#f7f7f8", "bg2": "#e4e6ea", "text": "#23262d", "accent": "#5b6270"},
    "奶油杏": {"bg": "#fdf9f2", "bg2": "#f1e5d3", "text": "#4a3426", "accent": "#d9893d"},
    "薄荷绿": {"bg": "#f3f9f5", "bg2": "#dcece2", "text": "#22503a", "accent": "#3f9b6c"},
    "藕荷粉": {"bg": "#fcf5f6", "bg2": "#f1dfe3", "text": "#5e2a37", "accent": "#d0687f"},
    "浅丁香": {"bg": "#f7f5fc", "bg2": "#e5e0f2", "text": "#352d5c", "accent": "#7a68c4"},
    "米白青": {"bg": "#f6f8f5", "bg2": "#e1e8e2", "text": "#2b3a35", "accent": "#5c8a7d"},
    "暖沙金": {"bg": "#fbf8f3", "bg2": "#ece3d4", "text": "#3d3226", "accent": "#b08a4a"},
}

DEFAULT_STYLE = {
    "palette": "雾霾蓝",       # 色卡名；下面单项会覆盖色卡
    "font": "hei",
    "texture": "gradient",    # gradient（默认，浅色渐变）| plain | grid | dots
    "panel": "none",          # 圆角卡片底色（默认不画）
    "border": 0,              # PPT 白边框粗细（0=不加）
    "border_color": "#ffffff",
    "radius": 10,             # PPT 圆角（0=直角）
    "shadow": True,           # PPT 投影
    "pill": "",               # 竖条底色，默认取 bg2
    "glow": "none",           # 字的荧光描边色（默认不描边）
    "line": "",               # 分隔线/点缀线，默认取 accent
}
ST = dict(DEFAULT_STYLE)


def _resolve_font(family):
    if family not in _font_files:
        path, idx = None, 0
        pattern = FONT_FAMILIES.get(family)
        if pattern:
            import subprocess
            try:
                r = subprocess.run(["fc-match", "-f", "%{file}|%{index}", pattern], capture_output=True, text=True)
            except FileNotFoundError:
                r = None
            if r and r.returncode == 0 and "|" in r.stdout:
                p, i = r.stdout.split("|")
                if os.path.exists(p):
                    path, idx = p, int(i or 0)
        _font_files[family] = (path, idx)
    return _font_files[family]


def font(size, family=None):
    path, idx = _resolve_font(family or ST.get("font", "hei"))
    if path:
        return ImageFont.truetype(path, size, index=idx)
    for path, idx in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size, index=idx)
    return ImageFont.load_default()


def color(key):
    v = ST.get(key)
    if v in (None, ""):
        pal = PALETTES.get(ST.get("palette"), PALETTES["雾霾蓝"])
        v = pal.get({"pill": "bg2", "line": "accent"}.get(key, key))
    return None if v in (None, "none", "") else hex2rgb(v)


def natural_key(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def load_slides(d):
    files = [f for f in glob.glob(os.path.join(d, "*")) if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
    files.sort(key=lambda f: natural_key(os.path.basename(f)))
    if not files:
        sys.exit(f"没有找到幻灯片图片: {d}")
    return files


# ---------- 颜色 ----------

def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))



def mix(c, other, t):
    return tuple(int(c[i] * (1 - t) + other[i] * t) for i in range(3))



# ---------- 基础绘制 ----------


def rounded(img, r):
    if not r:
        return None
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), r, fill=255)
    return m


def paste_card(canvas, path, box, radius=16, border=None, shadow=True):
    """把一页幻灯片按 cover 方式填进 box=(x, y, w, h)，带白边框、圆角和投影。"""
    x, y, w, h = [int(round(v)) for v in box]
    if border is None:
        border = int(ST.get("border", 0))
    if ST.get("radius") is not None:
        radius = int(ST["radius"]) if w >= 420 else min(int(ST["radius"]), 6)
    shadow = shadow and ST.get("shadow", True)
    if w < 420:
        border = min(border, 3)
    src = Image.open(path).convert("RGB")
    iw, ih = w - 2 * border, h - 2 * border
    s = max(iw / src.width, ih / src.height)
    src = src.resize((max(iw, round(src.width * s)), max(ih, round(src.height * s))), Image.LANCZOS)
    ox, oy = (src.width - iw) // 2, (src.height - ih) // 2
    src = src.crop((ox, oy, ox + iw, oy + ih))
    if shadow:
        blur = max(5, min(14, w // 60))
        pad = blur * 3
        sh = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
        ImageDraw.Draw(sh).rounded_rectangle((pad, pad + blur // 2, w + pad, h + pad + blur // 2), radius, fill=42)
        canvas.paste((0, 0, 0), (x - pad, y - pad), sh.filter(ImageFilter.GaussianBlur(blur)))
    bc = hex2rgb(ST.get("border_color", "#ffffff")) if border else (255, 255, 255)
    card = Image.new("RGB", (w, h), bc)
    card.paste(src, (border, border), rounded(src, max(radius - border, 0)) if radius else None)
    canvas.paste(card, (x, y), rounded(card, radius) if radius else None)


def fit_text(draw, text, max_w, max_size, min_size=28):
    size = max_size
    while size > min_size and draw.textlength(text, font=font(size)) > max_w:
        size -= 2
    return font(size)






# ---------- 竖排标题版式（用户指定的两种主力版式） ----------

def gradient_canvas():
    """浅色渐变底：左上 bg → 右下 bg2 的同色系过渡 + 左上一团很淡的柔光。"""
    c1, c2 = color("bg"), color("bg2")
    g = Image.linear_gradient("L").resize((W, H))
    diag = ImageChops.add(g, Image.linear_gradient("L").rotate(90).resize((W, H)), scale=2)
    c = Image.composite(Image.new("RGB", (W, H), c2), Image.new("RGB", (W, H), c1), diag)
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((-W * 0.3, -H * 0.25, W * 0.7, H * 0.45), fill=70)
    c.paste((255, 255, 255), (0, 0), glow.filter(ImageFilter.GaussianBlur(180)))
    return c


def soft_canvas():
    tex = ST.get("texture", "gradient")
    if tex == "gradient":
        return gradient_canvas()
    c = Image.new("RGB", (W, H), color("bg"))
    d = ImageDraw.Draw(c)
    line = mix(color("bg"), (0, 0, 0), 0.04)
    if tex == "grid":
        for v in range(0, W, 62):
            d.line((v, 0, v, H), fill=line, width=1)
        for v in range(0, H, 62):
            d.line((0, v, W, v), fill=line, width=1)
    elif tex == "dots":
        for y in range(0, H, 28):
            for x in range((y // 28) % 2 * 14, W, 28):
                d.ellipse((x, y, x + 3, y + 3), fill=mix(color("bg"), (0, 0, 0), 0.07))
    return c


def frame_card(c, box, r=28):
    fill = color("panel")
    if not fill:
        return
    x0, y0, x1, y1 = box
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((x0, y0 + 10, x1, y1 + 10), r, fill=60)
    c.paste(mix(color("bg"), (0, 0, 0), 0.45), (0, 0), sh.filter(ImageFilter.GaussianBlur(14)))
    ImageDraw.Draw(c).rounded_rectangle(box, r, fill=fill, outline=mix(fill, (0, 0, 0), 0.06), width=2)


def glow_text(c, xy, text, f, anchor="mm", fill=None):
    fill = fill or color("text")
    glow = color("glow")
    if glow:
        layer = Image.new("L", (W, H), 0)
        ImageDraw.Draw(layer).text(xy, text, font=f, fill=255, anchor=anchor, stroke_width=max(4, f.size // 9))
        c.paste(glow, (0, 0), layer.filter(ImageFilter.GaussianBlur(max(3, f.size // 14))))
        c.paste(glow, (0, 0), layer.point(lambda v: min(255, v * 2)).filter(ImageFilter.GaussianBlur(1)))
    ImageDraw.Draw(c).text(xy, text, font=f, fill=fill, anchor=anchor)


def vertical_column(c, text, cx, y0, y1, max_size, min_size=26, align="top"):
    """竖排：一字一行，自动缩放到 y0–y1 内。返回实际占用到的 y。"""
    chars = re.findall(r"[A-Za-z0-9.+%]+|\S", text)  # 数字、英文整体不拆
    if not chars:
        return y0
    size = int(min(max_size, (y1 - y0) / len(chars) / 1.12))
    size = max(size, min_size)
    f = font(size)
    step = size * 1.12
    total = step * len(chars)
    y = y0 if align == "top" else y0 + (y1 - y0 - total) / 2
    for ch in chars:
        glow_text(c, (cx, y + step / 2), ch, f)
        y += step
    return y


def lay_vgrid(spec, slides, ratio, brand):
    """V1：左上大图 + 右侧两列竖排字（主题 / 卖点）+ 下方 2×3 六宫格。"""
    c = soft_canvas()
    m = 0
    pages = spec["pages"]
    ix0, ix1 = M_OUT, W - M_OUT
    iy0, iy1 = M_OUT, H - M_OUT
    col_w = 220 if spec.get("info") else 130
    g = 20
    big_w = ix1 - ix0 - col_w - g
    big_h = big_w / ratio
    paste_card(c, slides[pages[0] - 1], (ix0, iy0, big_w, big_h), radius=18)
    # 右侧竖排：主题列在左，卖点列在右
    cx_title = ix0 + big_w + g + (col_w / 2 - 40 if spec.get("info") else col_w / 2)
    vertical_column(c, spec.get("title", ""), cx_title, iy0 + 8, iy0 + big_h, 72)
    if spec.get("info"):
        vertical_column(c, spec["info"], ix1 - 44, iy0 + 8, iy0 + big_h * 0.75, 52)
    # 下方宫格
    small = pages[1:7]
    rows = (len(small) + 1) // 2
    gy0 = iy0 + big_h + g
    sw = (ix1 - ix0 - g) / 2
    sh = min(sw / ratio, (iy1 - gy0 - g * (rows - 1)) / max(rows, 1))
    sw = sh * ratio
    gx0 = ix0 + (ix1 - ix0 - (2 * sw + g)) / 2
    total = rows * sh + (rows - 1) * g
    gy = gy0 + (iy1 - gy0 - total) / 2
    for i, p in enumerate(small):
        paste_card(c, slides[p - 1], (gx0 + (i % 2) * (sw + g), gy + (i // 2) * (sh + g), sw, sh),
                   radius=14, shadow=False)
    if brand:
        ImageDraw.Draw(c).text((W - m - 20, H - 14), brand, font=font(24), fill=(140, 130, 170), anchor="rb")
    return c


def lay_vside(spec, slides, ratio, brand):
    """V2：左侧奶油色竖条（竖排大标题 + 底部卖点短行）+ 分隔线 + 右侧 3 页竖排。"""
    c = soft_canvas()
    m = 0
    d = ImageDraw.Draw(c)
    py0, py1 = M_OUT, H - M_OUT
    px0, pw = M_OUT, 170
    d.rounded_rectangle((px0, py0, px0 + pw, py1), 26, fill=color("pill") or color("panel") or color("bg"))
    cx = px0 + pw / 2
    info = [s for s in spec.get("info", "").split("|") if s]
    info_size = 44
    info_h = len(info) * info_size * 1.25 + (40 if info else 0)
    vertical_column(c, spec.get("title", ""), cx, py0 + 40, py1 - info_h - 30, 92, align="center")
    y = py1 - info_h + 20
    for line in info:
        f = fit_text(d, line, pw - 30, info_size, 24)
        glow_text(c, (cx, y + info_size * 0.62), line, f)
        y += info_size * 1.25
    lx = px0 + pw + 16
    if color("line"):
        d.line((lx, py0, lx, py1), fill=color("line"), width=3)
    rx0, rx1 = lx + 18, W - M_OUT
    pages = spec["pages"]
    g = 22
    h = min((rx1 - rx0) / ratio, (py1 - py0 - g * (len(pages) - 1)) / len(pages))
    w = h * ratio
    total = h * len(pages) + g * (len(pages) - 1)
    y = py0 + (py1 - py0 - total) / 2
    for p in pages:
        paste_card(c, slides[p - 1], (rx0 + (rx1 - rx0 - w) / 2, y, w, h), radius=18)
        y += h + g
    if brand:
        d.text((W - m - 20, H - 14), brand, font=font(24), fill=(140, 130, 170), anchor="rb")
    return c


def lay_free(spec, slides, ratio, brand):
    """自由版式：按坐标摆放元素（画布 1242×1660），用来做任何参考版式之外的定制排版。
    elements:
      {"type": "slide", "page": 3, "box": [x, y, w], "radius": 18, "border": 0, "shadow": true}   # 高按幻灯片比例算；也可给 [x, y, w, h]
      {"type": "rect",  "box": [x, y, w, h], "fill": "#hex", "radius": 24}
      {"type": "text",  "text": "主题", "xy": [x, y], "size": 80, "anchor": "mm", "color": "#hex", "font": "round"}
      {"type": "vtext", "text": "竖排主题", "x": 1100, "y0": 60, "y1": 600, "size": 80}
      {"type": "line",  "xy": [x0, y0, x1, y1], "fill": "#hex", "width": 4}
    颜色可写 "@text" / "@bg" / "@accent" 等，取当前 style 的颜色，模板就能跟着每份 PPT 的配色走。
    模板化（照用户给的版式图做好后存成 assets/layouts/<名字>.json 复用）：
      slide 元素写 "slot": 1 代替 "page"，页码取 spec["pages"][slot-1]；
      文字写 "$title" / "$sub"，取 spec 里的 title / sub，为空就不画。
      调用：{"layout": "free", "template": "名字", "pages": [...], "title": "...", "sub": "..."}
    """
    c = soft_canvas()
    elements = spec.get("elements")
    if spec.get("template"):
        tpl = json.load(open(os.path.join(LAYOUT_DIR, spec["template"] + ".json"), encoding="utf-8"))
        elements = tpl["elements"]
    if spec.get("card", False):
        frame_card(c, (34, 34, W - 34, H - 34))
    d = ImageDraw.Draw(c)
    col = lambda v: color(v[1:]) if v.startswith("@") else hex2rgb(v)
    for el in elements:
        el = dict(el)
        t = el["type"]
        if "slot" in el:
            if el["slot"] > len(spec.get("pages", [])):
                continue
            el["page"] = spec["pages"][el["slot"] - 1]
        if t in ("text", "vtext") and str(el.get("text", "")).startswith("$"):
            el["text"] = spec.get(el["text"][1:], "")
            if not el["text"]:
                continue
        if t == "slide":
            b = list(el["box"])
            if len(b) == 3:
                b.append(b[2] / ratio)
            paste_card(c, slides[el["page"] - 1], b, radius=el.get("radius", 18),
                       border=el.get("border"), shadow=el.get("shadow", True))
        elif t == "rect":
            x, y, w, h = el["box"]
            d.rounded_rectangle((x, y, x + w, y + h), el.get("radius", 0), fill=col(el["fill"]))
        elif t == "line":
            d.line(el["xy"], fill=col(el.get("fill", "#cccccc")), width=el.get("width", 3))
        elif t == "text":
            f = font(el.get("size", 64), el.get("font"))
            if el.get("max_w"):
                f = fit_text(d, el["text"], el["max_w"], el.get("size", 64))
            glow_text(c, tuple(el["xy"]), el["text"], f, anchor=el.get("anchor", "mm"),
                      fill=col(el["color"]) if el.get("color") else None)
        elif t == "vtext":
            vertical_column(c, el["text"], el["x"], el["y0"], el["y1"], el.get("size", 80),
                            align=el.get("align", "top"))
    return c


def lay_hero(spec, slides, ratio, brand):
    """首图·横排大标题：顶部主题大字（写全，可用 \\n 分两行）+ 可选辅助小字 + 封面大图 + 下方 0–6 张小图（2 列）。"""
    c = soft_canvas()
    m = 34
    y = cover_title(c, spec, M_OUT + 20) - TITLE_GAP + 8
    pages = spec["pages"]
    x0, x1 = M_OUT, W - M_OUT
    small = pages[1:7]
    g = 22
    rows = (len(small) + 1) // 2
    bottom = H - M_OUT
    sw = (x1 - x0 - g) / 2
    sh = sw / ratio
    big_w = min(x1 - x0, (bottom - y - rows * (sh + g)) * ratio)
    big_h = big_w / ratio
    y += (bottom - y - big_h - rows * (sh + g)) / 2   # 整块垂直居中
    paste_card(c, slides[pages[0] - 1], ((W - big_w) / 2, y, big_w, big_h), radius=16)
    yy = y + big_h + g
    for i, p in enumerate(small):
        paste_card(c, slides[p - 1], (x0 + (i % 2) * (sw + g), yy + (i // 2) * (sh + g), sw, sh), radius=12)
    return c


def lay_sandwich(spec, slides, ratio, brand):
    """首图·标题居中：上大图 + 中间主题字 + 下大图。"""
    c = soft_canvas()
    pages = spec["pages"][:2]
    d = ImageDraw.Draw(c)
    # 先量标题区高度
    lines = spec["title"].split("\n")
    fs = [fit_text(d, l, W - 2 * M_OUT - 40, spec.get("size", 88), 40) for l in lines]
    sub_f = fit_text(d, spec["sub"], W - 2 * M_OUT - 120, 40, 24) if spec.get("sub") else None
    th = sum(f.size * 1.22 for f in fs) + 22 + (sub_f.size + 22 if sub_f else 0) + 2 * 26
    w = min(W - 2 * M_OUT, (H - 2 * M_OUT - th) / 2 * ratio)
    h = w / ratio
    y = (H - (2 * h + th)) / 2
    paste_card(c, slides[pages[0] - 1], ((W - w) / 2, y, w, h), radius=16)
    cover_title(c, spec, y + h + 26)
    paste_card(c, slides[pages[1] - 1], ((W - w) / 2, y + h + th, w, h), radius=16)
    return c


def lay_grid8(spec, slides, ratio, brand):
    """首图·八宫格：顶部主题字 + 2 列 × 4 行等大页面。"""
    c = soft_canvas()
    top = cover_title(c, spec, M_OUT + 14)
    pages = spec["pages"][:8]
    g = 18
    rows = (len(pages) + 1) // 2
    sw = (W - 2 * M_OUT - g) / 2
    sh = min(sw / ratio, (H - M_OUT - top - g * (rows - 1)) / rows)
    sw = sh * ratio
    x0 = (W - 2 * sw - g) / 2
    y0 = top + (H - M_OUT - top - rows * sh - (rows - 1) * g) / 2
    for i, p in enumerate(pages):
        paste_card(c, slides[p - 1], (x0 + (i % 2) * (sw + g), y0 + (i // 2) * (sh + g), sw, sh), radius=12)
    return c


# ---------- 展示页（不带任何文字，只展示 PPT） ----------

M_OUT = 32   # 画布外边距（尽量小，让 PPT 占满）
TITLE_GAP = 22


def cover_title(c, spec, y0):
    """首图标题：主题大字写全（可用 \\n 分两行）+ 点缀短线 + 可选辅助小字，返回标题区底部 y。"""
    if not spec.get("title"):
        return y0
    d = ImageDraw.Draw(c)
    y = y0
    for line in spec["title"].split("\n"):
        f = fit_text(d, line, W - 2 * M_OUT - 40, spec.get("size", 92), 40)
        glow_text(c, (W / 2, y + f.size * 0.55), line, f)
        y += f.size * 1.22
    acc = color("line") or color("accent")
    d.rounded_rectangle((W / 2 - 36, y + 4, W / 2 + 36, y + 10), 3, fill=acc)
    y += 22
    if spec.get("sub"):
        f = fit_text(d, spec["sub"], W - 2 * M_OUT - 120, 40, 24)
        d.text((W / 2, y + 8 + f.size / 2), spec["sub"], font=f, fill=mix(color("text"), (255, 255, 255), 0.35), anchor="mm")
        y += f.size + 22
    return y + TITLE_GAP


def lay_pair(spec, slides, ratio, brand):
    """竖排 2 或 3 张大图，等宽、居中、间距一致；给 title 时就是首图（顶部主题字）。"""
    c = soft_canvas()
    top = cover_title(c, spec, M_OUT + 20) if spec.get("title") else M_OUT
    bottom = H - M_OUT
    pages = spec["pages"]
    g = 34
    w = min(W - 2 * M_OUT, (bottom - top - g * (len(pages) - 1)) / len(pages) * ratio)
    h = w / ratio
    total = h * len(pages) + g * (len(pages) - 1)
    y = top + (bottom - top - total) / 2
    for p in pages:
        paste_card(c, slides[p - 1], ((W - w) / 2, y, w, h), radius=18)
        y += h + g
    return c


def lay_strip(spec, slides, ratio, brand):
    """多图模板：一列 N 张缩略图（默认 9），另一列 3 张大图 = 缩略图列前 3 张；
    默认缩略图在左，大图在右；reverse=true 时左右互换。两栏上下边严格对齐。"""
    c = soft_canvas()
    top = cover_title(c, spec, M_OUT + 20) if spec.get("title") else M_OUT
    bottom = H - M_OUT
    n_th = spec.get("n_thumbs", 9)
    G, g, gt = 26, 28, 12          # 两栏间距、大图间距、缩略图间距
    avail = W - 2 * M_OUT
    # 大图栏总高 T = 3h + 2g；缩略图栏 n 张同高 T → th = (T - (n-1)gt)/n；两栏宽度之和为 avail
    k = ratio * (1 + 3 / n_th)
    h = (avail - G - ratio * (2 * g - (n_th - 1) * gt) / n_th) / k
    h = min(h, (bottom - top - 2 * g) / 3)
    w = h * ratio
    T = 3 * h + 2 * g
    th = (T - (n_th - 1) * gt) / n_th
    lw = th * ratio
    x0 = (W - (lw + G + w)) / 2
    y0 = top + (bottom - top - T) / 2
    pages = spec["pages"]
    n = len(slides)
    thumbs = spec.get("thumbs") or [((pages[0] - 1 + i) % n) + 1 for i in range(n_th)]
    reverse = spec.get("reverse", False)
    thumb_x = x0 + w + G if reverse else x0
    large_x = x0 if reverse else x0 + lw + G
    for i, p in enumerate(thumbs[:n_th]):
        paste_card(c, slides[p - 1], (thumb_x, y0 + i * (th + gt), lw, th), radius=6)
    for i, p in enumerate(pages[:3]):
        paste_card(c, slides[p - 1], (large_x, y0 + i * (h + g), w, h), radius=12)
    return c


def lay_doc(spec, slides, ratio, brand):
    """资料页（教案/逐字稿等）：一页文档大图居中，带阴影，不加字。spec["file"] 为该页 PNG。"""
    c = soft_canvas()
    src = Image.open(spec["file"])
    r = src.width / src.height
    m = 48
    h = H - 2 * m
    w = h * r
    if w > W - 2 * m:
        w = W - 2 * m
        h = w / r
    paste_card(c, spec["file"], ((W - w) / 2, (H - h) / 2, w, h), radius=8)
    return c


def material_images(materials, max_images):
    """资料页规则：一种资料取前3页；两种资料优先逐字稿2页、教案1页。
    materials: {"教案": "/abs/materials/教案", "逐字稿": "..."}（每个目录是按页 PNG）"""
    if not materials or max_images <= 0:
        return []
    items = list(materials.items())
    if len(items) == 1:
        name, directory = items[0]
        return [{"layout": "doc", "file": f, "material": name}
                for f in load_slides(directory)[:min(max_images, 3)]]
    # 两类资料固定优先逐字稿2页、教案1页，不受 batch.json 键顺序影响。
    items.sort(key=lambda item: (0 if "逐字稿" in item[0] else
                                 1 if "教案" in item[0] else 2))
    out = []
    for (name, directory), quota in zip(items[:2], (2, 1)):
        for f in load_slides(directory)[:quota]:
            out.append({"layout": "doc", "file": f, "material": name})
    return out[:max_images]


def scenes_for(category):
    """按品类从场景库挑场景（scenes.json 的 categories 字段）。"""
    reg_path = os.path.join(SCENE_DIR, "scenes.json")
    reg = json.load(open(reg_path, encoding="utf-8")) if os.path.exists(reg_path) else {}
    return [k for k, v in reg.items() if category in v.get("categories", [])]


def display_images(n_slides, mode, pages=None, max_images=17, scene=None):
    """把要展示的页按顺序切图；单场景便捷模式保留兼容，批量场景逐图分配由 build_batch.py 负责。"""
    pages = pages or list(range(1, n_slides + 1))
    if mode == "scene":
        if not scene:
            raise ValueError("场景透视必须为整篇笔记指定一个固定场景")
        if len(pages) > max_images:
            step = (len(pages) - 1) / (max_images - 1) if max_images > 1 else 0
            pages = [pages[round(i * step)] for i in range(max_images)]
        return [{"layout": "scene", "pages": [p], "scene": scene} for p in pages]
    per = 2 if mode == "pair" else 3
    groups = [pages[i:i + per] for i in range(0, len(pages), per)]
    if len(groups[-1]) < per and len(groups) > 1:   # 最后一组凑满，版式整齐
        groups[-1] = pages[-per:]
    if len(groups) > max_images:
        step = len(groups) / max_images
        groups = [groups[int(i * step)] for i in range(max_images)]
    layout = "strip" if mode == "strip" else "pair"
    return [{"layout": layout, "pages": g} for g in groups]


# ---------- 场景透视 ----------

def solve(a, b):
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [m[r][k] - f * m[col][k] for k in range(n + 1)]
    return [m[i][n] / m[i][i] for i in range(n)]


def perspective_coeffs(dst, src):
    """PIL PERSPECTIVE 系数：输出坐标 dst 四点 → 输入坐标 src 四点。"""
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.append(u)
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y]); b.append(v)
    return solve(a, b)


def green_mask(img):
    r, g, b = img.convert("RGB").split()
    diff = ImageChops.subtract(g, ImageChops.lighter(r, b))
    return diff.point(lambda v: 255 if v > 60 else 0)


def white_mask(img):
    """纯白屏：R/G/B 都 ≥ 244。"""
    return img.convert("L").point(lambda v: 255 if v >= 244 else 0)


def largest_blob_size(mask, step=4):
    x0, y0, x1, y1 = largest_blob(mask, step)
    return (x1 - x0) * (y1 - y0) / (step * step)


def expand_quad(q, d):
    """四角各自向外推 d 像素，盖住屏幕边缘的抗锯齿白边。"""
    cx = sum(p[0] for p in q) / 4
    cy = sum(p[1] for p in q) / 4
    return [[p[0] + (d if p[0] > cx else -d), p[1] + (d if p[1] > cy else -d)] for p in q]


def largest_blob(mask, step=4):
    """在降采样网格上找最大连通绿色区域，排除地面反光等杂散绿块。"""
    w, h = mask.size
    px = mask.load()
    gw, gh = w // step, h // step
    on = [[px[x * step, y * step] > 0 for x in range(gw)] for y in range(gh)]
    seen = [[False] * gw for _ in range(gh)]
    best = []
    for sy in range(gh):
        for sx in range(gw):
            if on[sy][sx] and not seen[sy][sx]:
                stack, blob = [(sx, sy)], []
                seen[sy][sx] = True
                while stack:
                    x, y = stack.pop()
                    blob.append((x, y))
                    for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                        if 0 <= nx < gw and 0 <= ny < gh and on[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            stack.append((nx, ny))
                if len(blob) > len(best):
                    best = blob
    xs, ys = [p[0] for p in best], [p[1] for p in best]
    return (min(xs) * step - step, min(ys) * step - step, max(xs) * step + 2 * step, max(ys) * step + 2 * step)


def quad_from_mask(mask):
    w, h = mask.size
    px = mask.load()
    x0, y0, x1, y1 = largest_blob(mask)
    best = {"tl": (None, 1e18), "tr": (None, -1e18), "br": (None, -1e18), "bl": (None, 1e18)}
    for y in range(max(0, y0), min(h, y1), 2):
        for x in range(max(0, x0), min(w, x1), 2):
            if px[x, y]:
                s, t = x + y, x - y
                if s < best["tl"][1]: best["tl"] = ((x, y), s)
                if s > best["br"][1]: best["br"] = ((x, y), s)
                if t > best["tr"][1]: best["tr"] = ((x, y), t)
                if t < best["bl"][1]: best["bl"] = ((x, y), t)
    return [list(best[k][0]) for k in ("tl", "tr", "br", "bl")]


def load_scene(scene, quad_src=None, zoom=1.0, front=None):
    """读用户提供的场景图，裁成 3:4，返回 (底图, 屏幕四角, 贴图蒙版)。
    scene: 场景图路径，或 assets/scenes/scenes.json 里登记的名字。
    quad_src: 屏幕四角 [[左上],[右上],[右下],[左下]]，用【原图像素坐标】；不给就按绿幕自动识别。
    front: 挡在屏幕前要保留的物体（挂钟、人头），原图像素坐标的多边形列表。
    zoom>1 时以屏幕为中心裁近，让 PPT 在画面里更大（建议 1.0–1.3）。"""
    reg_path = os.path.join(SCENE_DIR, "scenes.json")
    reg = json.load(open(reg_path, encoding="utf-8")) if os.path.exists(reg_path) else {}
    if scene in reg:
        info = reg[scene]
        path = os.path.join(SCENE_DIR, info["file"])
        quad_src = quad_src or info.get("quad")
        front = front or info.get("front")
    else:
        path = scene
    if not os.path.exists(path):
        sys.exit(f"场景图不存在: {scene}")
    img = Image.open(path).convert("RGB")
    chroma = False
    if quad_src is None:
        # 自动识别屏幕：先找绿幕，再找纯白屏（用户给的模板屏幕多为留白）
        gm = green_mask(img)
        if gm.getbbox() and largest_blob_size(gm) > 0.04 * img.width * img.height / 16:
            chroma = True
            quad_src = quad_from_mask(gm)
        else:
            wm = white_mask(img)
            if not wm.getbbox():
                sys.exit(f"场景图里没找到绿幕或白屏，请给出屏幕四角 quad（原图像素坐标）: {path}")
            quad_src = expand_quad(quad_from_mask(wm), 2)
    xs, ys = [p[0] for p in quad_src], [p[1] for p in quad_src]
    wide = img.width / img.height > W / H
    if wide and zoom <= 1:
        # 场景比 3:4 宽：按宽度完整放入，不裁左右；上下不足的高度用原图边缘镜像顺延补齐
        s = W / img.width
        img = img.resize((W, round(img.height * s)), Image.LANCZOS)
        if s > 1:
            img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
        # 补高度：哪条边越平整（纯墙面/纯色）就往哪边补，用边缘一行像素顺延，不镜像、不改原图内容
        pad = H - img.height
        st = lambda y: ImageStat.Stat(img.crop((0, y, W, y + 1)).convert("L")).stddev[0]
        sd_top, sd_bot = st(0), st(img.height - 1)
        if sd_top < 20 and sd_bot < 20:
            top = pad // 2
        else:
            top = pad if sd_top < sd_bot else 0
        bot = pad - top
        canvas = Image.new("RGB", (W, H))
        canvas.paste(img, (0, top))
        if top:
            canvas.paste(img.crop((0, 0, W, 1)).resize((W, top)).filter(ImageFilter.GaussianBlur(2)), (0, 0))
        if bot:
            canvas.paste(img.crop((0, img.height - 1, W, img.height)).resize((W, bot)).filter(ImageFilter.GaussianBlur(2)), (0, top + img.height))
        img, ox, oy = canvas, 0, -top
    elif not wide and zoom <= 1 and img.width / img.height < W / H - 0.002:
        # 场景比 3:4 高：按高度完整放入，不裁上下；左右从更平整的一侧用边缘像素顺延补齐
        s = H / img.height
        img = img.resize((round(img.width * s), H), Image.LANCZOS)
        if s > 1:
            img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
        pad = W - img.width
        st = lambda x: ImageStat.Stat(img.crop((x, 0, x + 1, H)).convert("L")).stddev[0]
        sd_l, sd_r = st(0), st(img.width - 1)
        left = pad // 2 if (sd_l < 20 and sd_r < 20) else (pad if sd_l < sd_r else 0)
        right = pad - left
        canvas = Image.new("RGB", (W, H))
        canvas.paste(img, (left, 0))
        if left:
            canvas.paste(img.crop((0, 0, 1, H)).resize((left, H)).filter(ImageFilter.GaussianBlur(2)), (0, 0))
        if right:
            canvas.paste(img.crop((img.width - 1, 0, img.width, H)).resize((right, H)).filter(ImageFilter.GaussianBlur(2)), (left + img.width, 0))
        img, ox, oy = canvas, -left, 0
    else:
        s = max(W / img.width, H / img.height) * zoom
        img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
        if s > 1:  # 场景图分辨率不足，放大后补锐化
            img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
        cx, cy = (min(xs) + max(xs)) / 2 * s, (min(ys) + max(ys)) / 2 * s
        if zoom > 1 or not wide:
            # 裁近，或场景比 3:4 高：以屏幕为中心裁，保证屏幕完整
            ox = int(min(max(cx - W / 2, 0), img.width - W))
            oy = int(min(max(cy - H * 0.38, 0), img.height - H))
        else:
            ox, oy = (img.width - W) // 2, (img.height - H) // 2
        img = img.crop((ox, oy, ox + W, oy + H))
    quad = [[x * s - ox, y * s - oy] for x, y in quad_src]
    poly = Image.new("L", (W, H), 0)
    ImageDraw.Draw(poly).polygon([tuple(p) for p in quad], fill=255, outline=255, width=4 if chroma else 1)
    if chroma:
        mask = green_mask(img).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.2))
        mask = ImageChops.multiply(mask, poly)  # 屏幕前的人/物（非绿色）自然保留
        # 屏幕外的绿幕反光去溢色：G 压到 max(R, B)
        r, g, b = img.split()
        rb = ImageChops.lighter(r, b)
        spill = ImageChops.subtract(g, rb).point(lambda v: 255 if v > 35 else 0)
        spill = ImageChops.subtract(spill, poly).filter(ImageFilter.GaussianBlur(2))
        img.paste(Image.merge("RGB", (r, ImageChops.darker(g, ImageChops.add(rb, Image.new("L", img.size, 12))), b)), (0, 0), spill)
    else:
        mask = poly.filter(ImageFilter.GaussianBlur(0.8))
    if front:  # 挡在屏幕前的物体：从蒙版里扣掉，保留原图
        fm = Image.new("L", (W, H), 0)
        for pg in front:
            ImageDraw.Draw(fm).polygon([(x * s - ox, y * s - oy) for x, y in pg], fill=255)
        mask = ImageChops.subtract(mask, fm.filter(ImageFilter.GaussianBlur(1)))
    return img, quad, mask


def lay_scene(spec, slides, ratio, brand):
    """B：把一页 PPT 透视贴进场景照片的屏幕里（绿幕抠像，前景遮挡自然保留）。"""
    bg, quad, mask = load_scene(spec["scene"], spec.get("quad"), spec.get("zoom", 1.0), spec.get("front"))
    src = Image.open(slides[spec["pages"][0] - 1]).convert("RGB")
    qw = ((quad[1][0] - quad[0][0]) + (quad[2][0] - quad[3][0])) / 2
    qh = ((quad[3][1] - quad[0][1]) + (quad[2][1] - quad[1][1])) / 2
    screen_ratio = spec.get("screen_ratio") or (qw / qh if qh else ratio)
    sw = 2400
    shh = round(sw / screen_ratio)
    # 比例接近就铺满屏幕；差得多（如 4:3 屏放 16:9 页）就等比放入、补黑边，避免拉伸
    fit = spec.get("fit", "cover")
    if fit == "cover":
        screen = src.resize((sw, shh), Image.LANCZOS)
    else:
        screen = Image.new("RGB", (sw, shh), (12, 12, 14))
        k = min(sw / src.width, shh / src.height)
        fitted = src.resize((round(src.width * k), round(src.height * k)), Image.LANCZOS)
        screen.paste(fitted, ((sw - fitted.width) // 2, (shh - fitted.height) // 2))
    # 模拟实拍：略降对比、略提黑位
    screen = Image.blend(screen, Image.new("RGB", screen.size, (235, 238, 240)), spec.get("haze", 0.05))
    coeffs = perspective_coeffs([tuple(p) for p in quad], [(0, 0), (sw, 0), (sw, shh), (0, shh)])
    warped = screen.transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    out = bg.copy()
    out.paste(warped, (0, 0), mask)
    return out


LAYOUTS = {
    # 首图
    "sandwich": lay_sandwich, "pair": lay_pair, "vside": lay_vside, "hero": lay_hero,
    "vgrid": lay_vgrid, "grid8": lay_grid8, "free": lay_free,
    # 展示图 / 多图 / 场景 / 资料页
    "strip": lay_strip, "scene": lay_scene, "doc": lay_doc,
}


def page_list(im):
    return im.get("pages") or [e["page"] for e in im.get("elements", []) if e.get("type") == "slide"]


def render(im, spec, slides, ratio):
    """按 全局 style → 单张图 style 合并后出一张图。"""
    ST.clear()
    ST.update(DEFAULT_STYLE)
    ST.update(spec.get("style", {}))
    ST.update(im.get("style", {}))
    return LAYOUTS[im["layout"]](im, slides, ratio, spec.get("brand"))


def check_scene(path, quad, out):
    """校对图：在原场景图上画出 quad，确认四个角对准屏幕。"""
    img = Image.open(path).convert("RGB")
    d = ImageDraw.Draw(img)
    pts = [tuple(p) for p in quad]
    d.line(pts + [pts[0]], fill=(255, 0, 80), width=max(3, img.width // 300))
    for i, p in enumerate(pts):
        d.ellipse((p[0] - 8, p[1] - 8, p[0] + 8, p[1] + 8), fill=(255, 0, 80))
        d.text((p[0] + 12, p[1] + 6), "1234"[i], fill=(255, 0, 80), font=font(max(24, img.width // 40)))
    img.save(out)
    print(out)


def compare(ref, out, dst):
    """对照图：左边用户给的版式参考，右边我们出的图，等高并排。"""
    a, b = Image.open(ref).convert("RGB"), Image.open(out).convert("RGB")
    h = 1000
    a = a.resize((round(a.width * h / a.height), h))
    b = b.resize((round(b.width * h / b.height), h))
    c = Image.new("RGB", (a.width + b.width + 30, h), "white")
    c.paste(a, (0, 0))
    c.paste(b, (a.width + 30, 0))
    c.save(dst, quality=90)
    print(dst)


def main():
    if sys.argv[1] == "--compare":
        # python3 compose.py --compare 参考版式.png 我们的图.png 对照.jpg
        compare(*sys.argv[2:5])
        return
    if sys.argv[1] == "--check-scene":
        # python3 compose.py --check-scene 场景.jpg "x1,y1,x2,y2,x3,y3,x4,y4" out.png
        v = [float(x) for x in sys.argv[3].split(",")]
        check_scene(sys.argv[2], [v[i:i + 2] for i in range(0, 8, 2)], sys.argv[4])
        return
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    slides = load_slides(spec["slides_dir"])
    first = Image.open(slides[0])
    ratio = first.width / first.height
    os.makedirs(spec["out_dir"], exist_ok=True)
    outs = []
    for i, im in enumerate(spec["images"], 1):
        bad = [p for p in page_list(im) if not 1 <= p <= len(slides)]
        if bad:
            sys.exit(f"第 {i} 张图页码越界 {bad}（共 {len(slides)} 页）")
        img = render(im, spec, slides, ratio)
        p = os.path.join(spec["out_dir"], f"{i:02d}.png")
        img.save(p, optimize=True)
        outs.append(p)
    print(json.dumps({"images": outs}, ensure_ascii=False))


if __name__ == "__main__":
    main()
