#!/usr/bin/env python3
"""第二步「笔记上传」：把一份 PPT 的全部笔记逐篇上传到飞书多维表格（目标见 ../config.json）。

用法:
  python3 upload_batch.py <输出/PPT名>            # 上传该目录下所有 笔记XX/
  python3 upload_batch.py <输出/PPT名> --dry-run  # 只预检 + 列出计划，不上传

流程（任何一步失败都立即停下）:
  1. 预检：表里 标题/正文/标签（文本）、图片（附件）四个字段存在且类型正确。
  2. 按 笔记01 → 笔记N 顺序逐篇调用 upload_note.sh：建记录 → 按顺序传图。
  3. 每篇传完用 +record-get 回读，核对标题、标签、图片张数。
  4. 结果写进 <输出/PPT名>/上传记录.json：
     - 已成功（uploaded）的篇重跑时跳过；
     - 记录已建但图片没传完（partial）的篇，重跑时只补传图片，绝不重建记录。
"""
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "..", "config.json"), encoding="utf-8"))["feishu"]
EXPECTED = {"标题": "text", "正文": "text", "标签": "text", "图片/视频": "attachment"}
UPLOAD_NOTE = os.path.join(HERE, "upload_note.sh")
COPY_GUARD = os.path.join(HERE, "xhs_copy_guard.py")


def cli_env():
    env = dict(os.environ)
    for key in ("HERMES_HOME", "OPENCLAW_HOME", "LARK_CHANNEL"):
        env.pop(key, None)
    return env


def lark(*args):
    r = subprocess.run(["lark-cli", "base", *args, "--base-token", CFG["base_token"],
                        "--table-id", CFG["table_id"], "--as", "user"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=cli_env())
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        sys.exit(f"lark-cli 输出无法解析:\n{r.stdout}\n{r.stderr}")


def preflight():
    d = lark("+field-list")
    if not d.get("ok"):
        sys.exit("预检失败（可能需要重新授权，见 references/飞书上传.md）: " + json.dumps(d, ensure_ascii=False))
    fields = {f.get("field_name") or f.get("name"): f.get("type") for f in d["data"]["fields"]}
    bad = {k: fields.get(k) for k, t in EXPECTED.items() if fields.get(k) != t}
    if bad:
        sys.exit(f"表结构和预期不一致，停止上传: {bad}")


def readback(record_id, note, n_images):
    text = json.dumps(lark("+record-get", "--record-id", record_id, "--format", "json"), ensure_ascii=False)
    problems = []
    if note["标题"] not in text:
        problems.append("标题不一致")
    if note["标签"][:20] not in text:
        problems.append("标签不一致")
    got = text.count('"file_token"')
    if got != n_images:
        problems.append(f"图片 {got}/{n_images}")
    return problems


def main():
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    link = f"{CFG['domain']}/base/{CFG['base_token']}?table={CFG['table_id']}&view={CFG.get('view_id', '')}"
    log_path = os.path.join(root, "上传记录.json")
    log = json.load(open(log_path, encoding="utf-8")) if os.path.exists(log_path) else {}
    notes = sorted(glob.glob(os.path.join(root, "笔记[0-9][0-9]")))
    if not notes:
        sys.exit(f"{root} 下没有 笔记XX/ 目录，先完成第一步「笔记制作」")
    if not os.path.isfile(COPY_GUARD):
        sys.exit(f"缺少发布前文案排查脚本: {COPY_GUARD}")
    for nd in notes:
        name = os.path.basename(nd)
        if log.get(name, {}).get("status") == "uploaded":
            continue
        note_path = os.path.join(nd, "note.json")
        guard = subprocess.run([sys.executable, COPY_GUARD, note_path],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
        if guard.returncode != 0:
            sys.exit(f"{name} 文案风险词排查未通过，停止上传:\n" + (guard.stdout or guard.stderr))
        for hit in json.loads(guard.stdout).get("review", []):
            print(f"{name} 文案语境复核: {hit['field']} 命中「{hit['term']}」；{hit['suggestion']}")
    preflight()
    print(f"预检通过，待上传 {len(notes)} 篇，顺序: {' → '.join(os.path.basename(n) for n in notes)}")
    for nd in notes:
        name = os.path.basename(nd)
        prev = log.get(name, {})
        if prev.get("status") == "uploaded":
            print(f"{name}: 已上传过（{prev['record_id']}），跳过")
            continue
        note = json.load(open(os.path.join(nd, "note.json"), encoding="utf-8"))
        imgs = sorted(glob.glob(os.path.join(nd, "[0-9][0-9].png")))
        if dry:
            print(f"{name}: {len(imgs)} 张图 · {note['标题']}")
            continue
        env = cli_env()
        if prev.get("status") == "partial" and prev.get("record_id"):
            env["RECORD_ID"] = prev["record_id"]   # 记录已建：只补传图片
            print(f"{name}: 记录 {prev['record_id']} 已存在，只补传图片")
        r = subprocess.run(["bash", UPLOAD_NOTE, os.path.join(nd, "note.json"), *imgs],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        m = re.search(r"已创建记录: (\S+)", r.stdout)
        rid = m.group(1) if m else env.get("RECORD_ID")
        if r.returncode != 0 or not rid:
            log[name] = {"status": "partial" if rid else "failed", "record_id": rid, "error": (r.stderr or r.stdout)[-500:]}
            json.dump(log, open(log_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            sys.exit(f"{name} 上传失败，已停止。记录: {rid or '未建'}（重跑本脚本会自动续传，不会重复建记录）\n{r.stderr[-500:]}")
        problems = readback(rid, note, len(imgs))
        log[name] = {"status": "uploaded" if not problems else "partial", "record_id": rid,
                     "title": note["标题"], "images": len(imgs), "check": problems or "ok"}
        json.dump(log, open(log_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"{name}: {rid} · {len(imgs)} 张 · 回读{'通过' if not problems else '异常 ' + str(problems)}")
        if problems:
            sys.exit("回读核对不通过，已停止，请检查该记录")
    print(f"演练结束，未上传任何内容。目标表: {link}" if dry else f"完成: {link}")


if __name__ == "__main__":
    main()
