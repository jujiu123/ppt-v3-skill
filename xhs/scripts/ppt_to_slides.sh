#!/usr/bin/env bash
# 把 PPT / PDF / Word / 图片文件夹统一转成按页编号的 PNG（宽 1920）。
# 用法: ppt_to_slides.sh <输入: .pptx|.ppt|.key|.pdf|.docx|.doc|图片文件夹> <输出目录> [最多页数]
#   教案、逐字稿等资料也用它转，第三个参数只转前几页（如 3）。
set -euo pipefail
IN="$1"; OUT="$2"; MAXP="${3:-}"
mkdir -p "$OUT"
render_pdf() { pdftoppm -png -scale-to-x 1920 -scale-to-y -1 ${MAXP:+-f 1 -l "$MAXP"} "$1" "$OUT/p"; }
if [ -d "$IN" ]; then
  i=0
  find "$IN" -maxdepth 1 -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.webp' \) -print0 \
    | xargs -0 -n1 basename | sort -V | while read -r f; do
      i=$((i+1)); sips -s format png "$IN/$f" --out "$OUT/p-$(printf %02d $i).png" >/dev/null
    done
else
  case "${IN##*.}" in
    pdf|PDF) render_pdf "$IN" ;;
    *) # LibreOffice 在当前环境读不到系统中文字体，会把中文渲染成空白/方块。
       # 用专用配置目录，并把系统中文字体复制进它的 user/fonts（只在第一次复制）。
       PROFILE="${TMPDIR:-/tmp}/笔记制作_lo_profile"
       mkdir -p "$PROFILE/user/fonts"
       if [ -z "$(ls -A "$PROFILE/user/fonts" 2>/dev/null)" ]; then
         for fam in "PingFang SC" "Hiragino Sans GB" "STHeiti" "Songti SC" "Kaiti SC" "Yuanti SC"; do
           fc-list -f '%{file}\n' ":family=$fam" 2>/dev/null | sort -u | while read -r f; do
             [ -f "$f" ] && cp -n "$f" "$PROFILE/user/fonts/" 2>/dev/null || true
           done || true
         done
       fi
       TMP="$(mktemp -d)"
       if ! soffice -env:UserInstallation="file://$PROFILE" --headless --convert-to pdf --outdir "$TMP" "$IN" >/dev/null 2>&1; then
         soffice --headless --convert-to pdf --outdir "$TMP" "$IN" >/dev/null 2>&1
       fi
       PDF=$(ls "$TMP"/*.pdf 2>/dev/null | head -1)
       [ -n "$PDF" ] || { echo "转换失败: $IN" >&2; exit 1; }
       # 检查是否嵌入了中文字体，没嵌入多半是中文丢了，提示人工核对
       pdffonts "$PDF" 2>/dev/null | grep -qiE "Hei|Song|Kai|PingFang|Hiragino|Yuan|CJK|SC" || echo "警告: 转换结果没有中文字体，请看一眼页面图是否丢字；有 PDF 版优先用 PDF" >&2
       render_pdf "$PDF" ;;
  esac
fi
ls "$OUT" | wc -l | xargs echo "页数:"
