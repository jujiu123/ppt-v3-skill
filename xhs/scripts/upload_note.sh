#!/usr/bin/env bash
# 上传一篇笔记到飞书多维表格（目标见 ../config.json），只写 标题 / 正文 / 标签 / 图片 四个字段。
# 用法: upload_note.sh <note.json> <图片1> [图片2 ...]
#   note.json: {"标题": "...", "正文": "...", "标签": "#a#b"}
#   环境变量 RECORD_ID 有值时：不建记录，只把图片补传到这条记录（续传用）
set -euo pipefail
unset HERMES_HOME OPENCLAW_HOME LARK_CHANNEL
export PYTHONIOENCODING=utf-8
if python3 -c 'import sys' >/dev/null 2>&1; then PYTHON_BIN=python3; else PYTHON_BIN=python; fi

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$SKILL_DIR/config.json"
# cfg a.b → 读 config.json 里 feishu.a.b
cfg() { "$PYTHON_BIN" -c 'import json,sys; v=json.load(open(sys.argv[1], encoding="utf-8"))["feishu"]
for k in sys.argv[2].split("."): v=v[k]
print(v)' "$CONFIG" "$1"; }
BASE_TOKEN="$(cfg base_token)"
TABLE_ID="$(cfg table_id)"
IMAGE_FIELD="$(cfg fields.图片)"
DOMAIN="$(cfg domain)"

if [ $# -lt 2 ]; then
  echo "用法: $0 <note.json> <图片1> [图片2 ...]" >&2
  exit 1
fi
NOTE_JSON="$1"; shift
"$PYTHON_BIN" "$SKILL_DIR/scripts/xhs_copy_guard.py" "$NOTE_JSON"
for f in "$@"; do
  [ -f "$f" ] || { echo "图片不存在: $f" >&2; exit 1; }
done

# 1. 新建记录（标题 / 正文 / 标签）
if [ -n "${RECORD_ID:-}" ]; then
  echo "补传图片到已有记录: ${RECORD_ID}"
else
  PAYLOAD=$("$PYTHON_BIN" -c '
import json, sys
note = json.load(open(sys.argv[1], encoding="utf-8"))
rec = {k: note[k] for k in ("标题", "正文", "标签") if note.get(k)}
print(json.dumps({"create_records": [rec]}, ensure_ascii=False))
' "$NOTE_JSON")
  CREATE_OUT=$(lark-cli base +record-batch-create --base-token "$BASE_TOKEN" --table-id "$TABLE_ID" \
    --json "$PAYLOAD" --as user)
  RECORD_ID=$(printf '%s' "$CREATE_OUT" | "$PYTHON_BIN" -c '
import json, sys
d = json.load(sys.stdin)
if not d.get("ok"):
    sys.exit("创建记录失败: " + json.dumps(d, ensure_ascii=False))
data = d["data"]
ids = data.get("record_id_list") or [r.get("record_id") for r in data.get("records", [])]
print(ids[0])
')
  echo "已创建记录: ${RECORD_ID}"
fi

# 2. 按传入顺序上传图片。lark-cli 只读当前目录下的文件：切到图片所在目录，用相对路径传
BASE_DIR="$("$PYTHON_BIN" -c 'import os,sys; print(os.path.commonpath([os.path.dirname(os.path.abspath(f)) for f in sys.argv[1:]]))' "$@")"
FILE_ARGS=()
for f in "$@"; do
  FILE_ARGS+=(--file "$("$PYTHON_BIN" -c 'import os,sys; print(os.path.relpath(os.path.abspath(sys.argv[1]), sys.argv[2]))' "$f" "$BASE_DIR")")
done
(cd "$BASE_DIR" && lark-cli base +record-upload-attachment --base-token "$BASE_TOKEN" --table-id "$TABLE_ID" \
  --record-id "$RECORD_ID" --field-id "$IMAGE_FIELD" "${FILE_ARGS[@]}" --as user >/dev/null)
echo "已上传 $# 张图片"
echo "完成: ${DOMAIN}/base/${BASE_TOKEN}?table=${TABLE_ID}"
