#!/usr/bin/env python3
"""第一步「笔记制作」的出图入口：按 batch.json 一次生成一份 PPT 的全部笔记（套图 + 标题/正文/标签），并校验。

用法:
  python3 build_batch.py <输出/PPT名>/batch.json        # 出图 + 写文案 + 校验
  python3 build_batch.py --sheet <slides目录> <总览.jpg>  # 整套页面拼一张总览图，方便读内容

batch.json 放在 输出/<PPT名>/ 下，里面的路径都相对 batch.json 所在目录（也可写绝对路径）。
完整字段见 references/配置格式.md，示例见 references/batch-example.json。

输出: 输出/<PPT名>/笔记XX/ 下 01.png… + note.json（{"标题","正文","标签"}，第二步上传用）+ 文案.md + 预览.jpg
"""
import colorsys
import importlib.util
import json
from difflib import SequenceMatcher
import os
import re
import subprocess
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
COPY_GUARD = os.path.join(HERE, "xhs_copy_guard.py")
_spec = importlib.util.spec_from_file_location("compose", os.path.join(HERE, "compose.py"))
compose = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(compose)


def title_len(s):
    return len(s)


def unique_card_background(note_index, image_index):
    """Deterministic soft gradient colors; gives every non-scene card its own hue."""
    hue = (0.047 + image_index * 0.618033988749895 + note_index * 0.137) % 1.0

    def hls_hex(lightness, saturation):
        rgb = colorsys.hls_to_rgb(hue, lightness, saturation)
        return "#" + "".join(f"{round(v * 255):02x}" for v in rgb)

    return {
        "bg": hls_hex(0.972, 0.34),
        "bg2": hls_hex(0.914, 0.38),
        "text": "#302d32",
        "accent": hls_hex(0.48, 0.48),
    }


def sheet(paths, out, cols=6, w=300):
    ims = [Image.open(p).convert("RGB") for p in paths]
    h = round(w * ims[0].height / ims[0].width)
    rows = (len(ims) + cols - 1) // cols
    c = Image.new("RGB", (cols * (w + 8) + 8, rows * (h + 30) + 8), "white")
    d = ImageDraw.Draw(c)
    for i, im in enumerate(ims):
        x, y = 8 + (i % cols) * (w + 8), 8 + (i // cols) * (h + 30)
        c.paste(im.resize((w, h)), (x, y + 22))
        d.text((x, y + 2), str(i + 1), font=compose.font(18), fill=(200, 30, 30))
    c.save(out, quality=85)


BATCH = {}
GENERIC_TAGS = {
    "班主任", "主题班会", "班会", "班会课", "班会PPT", "主题班会PPT",
    "班会课件", "心理健康教育", "德育教育", "教育", "教师逐字稿",
    "可编辑课件", "课件PPT", "PPT课件", "小学初中", "课堂沟通",
}


def expand(note, n_slides):
    """cover（首图）+ display + 资料页 → images。"""
    strip_reverse = note.get("strip_reverse", False)
    if note.get("images"):
        imgs = [dict(im) for im in note["images"]]
        for im in imgs:
            if im.get("layout") == "strip":
                im.setdefault("reverse", strip_reverse)
        return imgs
    cover = dict(note["cover"]) if note.get("cover") else None
    if cover and cover.get("layout") == "strip":
        cover.setdefault("reverse", strip_reverse)
    category_scenes = compose.scenes_for(note["category"]) if note.get("category") else []
    needs_scene = note.get("display") == "scene" or (cover or {}).get("layout") == "scene"
    configured_scenes = note.get("scenes")
    if isinstance(configured_scenes, list):
        configured_scene = configured_scenes[0] if configured_scenes else None
    else:
        configured_scene = configured_scenes
    scene = note.get("scene") or (cover or {}).get("scene") or configured_scene
    if not scene and category_scenes:
        scene = category_scenes[0]
    if needs_scene and not scene:
        sys.exit(f"「{note.get('title')}」使用场景透视，但没有指定 scene，品类「{note.get('category')}」也没有可用场景")
    if cover and cover.get("layout") == "scene":
        cover["scene"] = scene
    imgs = [cover] if cover else []
    materials = note.get("materials", BATCH.get("materials"))
    docs = compose.material_images(materials, 3) if materials else []
    display_pages = note.get("display_pages") or list(range(1, n_slides + 1))
    if cover:
        cover_pages = compose.page_list(cover)
        if cover_pages:
            display_pages = [p for p in display_pages if p not in cover_pages]
    n_display = 10 - len(imgs)
    if note.get("display"):
        if needs_scene:
            imgs += compose.display_images(n_slides, "scene", display_pages, n_display, scene)
        elif note["display"] == "strip":
            pages = display_pages
            if len(pages) < 3:
                sys.exit(f"「{note.get('title')}」PPT展示页不足，无法排满前10张")
            starts = [round(i * max(0, len(pages) - 3) / max(1, n_display - 1)) for i in range(n_display)]
            imgs += [{"layout": "strip", "pages": pages[s:s + 3], "reverse": strip_reverse} for s in starts]
        else:
            imgs += compose.display_images(n_slides, note["display"], display_pages, n_display)
    imgs += docs  # 资料页固定追加在第10张PPT展示图之后
    return imgs


def validate(note, n_slides):
    errs = []
    ppt_tag_policy = BATCH.get("tag_policy") == "ppt-skill-v3-xhs-biji"
    if not note.get("title"):
        errs.append("缺标题")
    elif ppt_tag_policy and title_len(note["title"]) > 20:
        errs.append(f"PPT Skill v3 标题不得超过20字(现在{title_len(note['title'])}字)")
    elif not ppt_tag_policy and not 18 <= title_len(note["title"]) <= 20:
        errs.append(f"标题要写满18–20字(现在{title_len(note['title'])}字)")
    if ppt_tag_policy:
        keyword = note.get("title_keyword")
        if not isinstance(keyword, str) or not keyword.strip():
            errs.append("PPT Skill v3 每篇须填写核心搜索词(title_keyword)")
        title_style = note.get("title_style")
        if title_style is not None and title_style not in ("search", "hook", "精准搜索型", "痛点/场景钩子型"):
            errs.append("title_style 须为 search（精准搜索型）或 hook（痛点/场景钩子型）")
        title_options = note.get("title_options")
        if isinstance(title_options, list):
            too_long = [t for t in title_options if isinstance(t, str) and title_len(t) > 20]
            if too_long:
                errs.append("标题备选不得超过20字: " + "；".join(f"{t}（{title_len(t)}字）" for t in too_long))
        library_use = note.get("library_use")
        required_library_fields = ("title_pattern", "hook_pattern", "structure_pattern", "adaptation")
        if not isinstance(library_use, dict):
            errs.append("PPT Skill v3 每篇须记录爆款库借鉴(library_use)")
        else:
            missing_library_fields = [k for k in required_library_fields
                                      if not isinstance(library_use.get(k), str) or not library_use[k].strip()]
            if missing_library_fields:
                errs.append("library_use 缺少非空记录: " + ", ".join(missing_library_fields))
    body = note.get("body", "")
    n_chars = len(body.replace("\n", ""))
    if ppt_tag_policy and not 60 <= n_chars <= 200:
        errs.append(f"PPT Skill v3 正文长度 {n_chars} 不在 60–200")
    elif not ppt_tag_policy and not 80 <= n_chars <= 220:
        errs.append(f"正文长度 {n_chars} 不在 80–220")
    paras = [p for p in body.split("\n\n") if p.strip()]
    if not ppt_tag_policy and not 3 <= len(paras) <= 5:
        errs.append(f"正文要分 3–5 段（段间空一行），现在 {len(paras)} 段")
    tags = note.get("tags", [])
    if not isinstance(tags, list):
        errs.append("tags 必须是标签数组")
        tags = []
    if ppt_tag_policy:
        if len(tags) != 10:
            errs.append(f"PPT Skill v3 标签应为10个（3品类+3主题/痛点+1视觉+3交付），现在{len(tags)}个")
    elif not 6 <= len(tags) <= 10:
        errs.append(f"标签 {len(tags)} 个，应为 6–10 个")
    valid_tags = [t for t in tags if isinstance(t, str) and t.strip()]
    if len(valid_tags) != len(tags):
        errs.append("标签必须是非空文本")
    if len(set(valid_tags)) != len(valid_tags):
        errs.append("标签不能重复")
    if any(t.startswith("#") for t in valid_tags):
        errs.append("标签不要带 #")
    if any(any(ch.isspace() for ch in t) for t in valid_tags):
        errs.append("单个标签内不要含空格或换行")
    if ppt_tag_policy:
        visual_tag = note.get("visual_tag")
        if not isinstance(visual_tag, str) or not visual_tag.strip():
            errs.append("PPT Skill v3 每篇须填写有课件画面依据的 visual_tag")
        elif len(valid_tags) == 10 and valid_tags[6] != visual_tag:
            errs.append("PPT Skill v3 第7个标签须与 visual_tag 一致")
        kw = re.sub(r"\s+", "", note.get("title_keyword") or "") if isinstance(note.get("title_keyword"), str) else ""
        if kw and valid_tags:
            covered = [False] * len(kw)
            if any(kw in t for t in valid_tags):
                covered = [True] * len(kw)
            elif len(kw) >= 4:
                for i in range(len(kw)):
                    for j in range(i + 2, len(kw) + 1):
                        sub = kw[i:j]
                        if any(sub in t for t in valid_tags):
                            for k in range(i, j):
                                covered[k] = True
            min_cov = len(kw) if len(kw) <= 3 else max(2, (len(kw) + 1) // 2)
            if sum(covered) < min_cov:
                errs.append(f"标签须包含核心搜索词「{kw}」或其拆分词")
    else:
        longtail_count = sum(len(t) >= 5 and t not in GENERIC_TAGS for t in valid_tags)
        if longtail_count < 6:
            errs.append(f"具体长尾标签只有 {longtail_count} 个，应至少 6 个")
        generic_count = sum(t in GENERIC_TAGS for t in valid_tags)
        if generic_count > 2:
            errs.append(f"纯泛标签有 {generic_count} 个，应最多 2 个")
    images = note.get("images", [])
    n_images = len(images)
    if n_images < 10:
        errs.append(f"至少需要10张PPT展示图，现在共{n_images}张")
    doc_positions = [i for i, im in enumerate(images) if im.get("layout") == "doc"]
    if any(i < 10 for i in doc_positions):
        errs.append("前10张必须全部是PPT页面展示，资料页只能放在第10张之后")
    if doc_positions:
        n_docs = len(doc_positions)
        if n_docs not in (2, 3):
            errs.append(f"末尾资料页应为2–3张，现在{n_docs}张")
        if doc_positions != list(range(10, n_images)):
            errs.append("2–3张资料页必须连续放在全部PPT展示图之后")
        if n_images not in (12, 13):
            errs.append(f"含资料页时总图数应为12–13张，现在{n_images}张")
    elif n_images != 10:
        errs.append(f"没有资料页时只保留前10张PPT展示图，现在{n_images}张")
    if note.get("images"):
        for i, im in enumerate(images[:10], 1):
            if im.get("layout") == "doc" or not compose.page_list(im):
                errs.append(f"第{i}张不是PPT页面展示图")
        first_pages = compose.page_list(note["images"][0])
        if not first_pages or first_pages[0] != 1:
            errs.append("笔记首页必须以PPT第1页封面开头")
    scene_images = [im for im in note.get("images", []) if im.get("layout") == "scene"]
    scene_names = [im.get("scene") for im in scene_images]
    if any(not scene for scene in scene_names):
        errs.append("场景透视图片缺少固定场景")
    if len(set(scene_names)) > 1:
        errs.append("同一篇笔记的场景透视图片必须固定使用同一个场景背景")
    for im in note.get("images", []):
        if any(not 1 <= p <= n_slides for p in compose.page_list(im)):
            errs.append(f"页码越界: {im.get('pages')}")
    return errs


def batch_review_warnings(notes):
    """Flag possible editorial duplication for human review; not a platform policy test."""
    warnings = []
    if len(notes) < 2:
        return warnings

    for i, note in enumerate(notes, 1):
        if not str(note.get("editorial_angle", "")).strip():
            warnings.append(f"笔记{i:02d}缺少 editorial_angle，请人工写明本篇要回答的问题")
        if not str(note.get("editorial_value", "")).strip():
            warnings.append(f"笔记{i:02d}缺少 editorial_value，请人工写明新增价值和依据来源")

    for i, left in enumerate(notes):
        left_pages = {
            page
            for image in left.get("images", [])
            if image.get("layout") != "doc"
            for page in compose.page_list(image)
        }
        left_body = "".join(ch.lower() for ch in left.get("body", "") if ch.isalnum())
        for j, right in enumerate(notes[i + 1:], i + 1):
            right_pages = {
                page
                for image in right.get("images", [])
                if image.get("layout") != "doc"
                for page in compose.page_list(image)
            }
            smaller = min(len(left_pages), len(right_pages))
            if smaller:
                overlap = len(left_pages & right_pages) / smaller
                if overlap >= 0.6:
                    warnings.append(
                        f"笔记{i + 1:02d}与笔记{j + 1:02d}重复展示较多相同PPT页；"
                        "换场景或版式不算内容差异，请核对各自新增价值"
                    )
            right_body = "".join(ch.lower() for ch in right.get("body", "") if ch.isalnum())
            if left_body and right_body and SequenceMatcher(None, left_body, right_body).ratio() >= 0.8:
                warnings.append(
                    f"笔记{i + 1:02d}与笔记{j + 1:02d}正文高度相似，请人工复核是否只是改写"
                )
    return warnings


def main():
    if sys.argv[1] == "--sheet":
        sheet(compose.load_slides(sys.argv[2]), sys.argv[3])
        print(sys.argv[3])
        return
    batch_path = os.path.abspath(sys.argv[1])
    batch = json.load(open(batch_path, encoding="utf-8"))
    here = os.path.dirname(batch_path)
    rel = lambda p: p if os.path.isabs(p) else os.path.normpath(os.path.join(here, p))
    batch["slides_dir"] = rel(batch.get("slides_dir", "slides"))
    batch["out_root"] = rel(batch.get("out_root", "."))
    if batch.get("materials"):
        batch["materials"] = {k: rel(v) for k, v in batch["materials"].items()}
    slides = compose.load_slides(batch["slides_dir"])
    all_errs = {}
    BATCH.update(batch)
    for note in batch["notes"]:
        note["images"] = expand(note, len(slides))
    for i, note in enumerate(batch["notes"], 1):
        e = validate(note, len(slides))
        if e:
            all_errs[f"笔记{i:02d}"] = e
    titles = [n["title"] for n in batch["notes"]]
    if len(set(titles)) != len(titles):
        all_errs["批次"] = ["标题有重复"]
    openings = [next((p.strip() for p in n.get("body", "").split("\n\n") if p.strip()), "")
                for n in batch["notes"]]
    if len(set(openings)) != len(openings):
        all_errs.setdefault("批次", []).append("正文首段有重复")
    for i, left in enumerate(batch["notes"]):
        left_tags = {t for t in left.get("tags", []) if isinstance(t, str)}
        for j, right in enumerate(batch["notes"][i + 1:], i + 1):
            right_tags = {t for t in right.get("tags", []) if isinstance(t, str)}
            common = len(left_tags & right_tags)
            if common >= 7 and batch.get("tag_policy") != "ppt-skill-v3-xhs-biji":
                all_errs.setdefault("批次", []).append(f"笔记{i + 1:02d}与笔记{j + 1:02d}共用{common}个标签，应最多共用6个")
    if all_errs:
        print(json.dumps({"ok": False, "errors": all_errs}, ensure_ascii=False, indent=1))
        sys.exit(1)
    review_warnings = batch_review_warnings(batch["notes"])
    if not os.path.isfile(COPY_GUARD):
        sys.exit(f"缺少发布前文案排查脚本: {COPY_GUARD}")
    guard = subprocess.run([sys.executable, COPY_GUARD, batch_path],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    if guard.returncode != 0:
        sys.exit("文案风险词排查未通过，停止出图和成品写入:\n" + (guard.stdout or guard.stderr))
    guard_data = json.loads(guard.stdout)
    for hit in guard_data.get("review", []):
        review_warnings.append(f"文案语境复核: {hit['field']} 命中「{hit['term']}」；{hit['suggestion']}")

    first = Image.open(slides[0])
    ratio = first.width / first.height
    report = []
    for i, note in enumerate(batch["notes"], 1):
        out = os.path.join(batch["out_root"], f"笔记{i:02d}")
        os.makedirs(out, exist_ok=True)
        paths = []
        for j, im in enumerate(note["images"], 1):
            card_style = {**note.get("style", {}), **im.get("style", {})}  # 篇级 style 覆盖全局
            if im.get("layout") != "scene":
                card_style.update(unique_card_background(i, j))
            im = dict(im, style=card_style)
            img = compose.render(im, batch, slides, ratio)
            p = os.path.join(out, f"{j:02d}.png")
            img.save(p, optimize=True)
            paths.append(p)
        tags = "".join("#" + t for t in note["tags"])
        json.dump({"标题": note["title"], "正文": note["body"], "标签": tags},
                  open(os.path.join(out, "note.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        with open(os.path.join(out, "文案.md"), "w", encoding="utf-8") as f:
            if note.get("title_options"):
                f.write("## 标题备选\n\n")
                for j, title in enumerate(note["title_options"], 1):
                    marker = "（当前选用）" if title == note["title"] else ""
                    f.write(f"{j}. {title}{marker}\n")
                f.write("\n")
            f.write(f"# {note['title']}\n\n{note['body']}\n\n{tags}\n")
            library_use = note.get("library_use")
            if isinstance(library_use, dict):
                f.write("\n---\n\n## 爆款库借鉴记录（内部复核，不发布）\n\n")
                for key, label in (("title_pattern", "标题公式"), ("hook_pattern", "钩子公式"),
                                   ("structure_pattern", "结构公式"), ("adaptation", "本篇转化")):
                    value = library_use.get(key)
                    if value:
                        f.write(f"- **{label}**：{value}\n")
        sheet(paths, os.path.join(out, "预览.jpg"), cols=min(len(paths), 5), w=260)
        report.append({"dir": out, "images": len(paths), "title": note["title"]})
    print(json.dumps({"ok": True, "notes": report, "review_warnings": review_warnings}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
