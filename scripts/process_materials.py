#!/usr/bin/env python3
"""
process_materials.py — 提取课件内容为 Markdown

Usage:
    python process_materials.py <input_path> <output_dir>

    input_path: 单个文件或包含多个文件的目录
    output_dir: 输出目录（提取的文本保存为 .md 文件）

Supports: .pptx, .pdf, .docx, .xlsx, .csv, .tsv, .html, .htm,
          .ipynb, .txt, .md, .jpg, .jpeg, .png, .bmp (OCR if tesseract available)
"""

import sys
import os
import io
import json
import re
from pathlib import Path

# Force UTF-8 stdout/stderr so emoji-free prints don't trip on Windows cp936
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass


def extract_pptx(filepath):
    """提取PPT中每张幻灯片的文本和备注"""
    from pptx import Presentation
    
    prs = Presentation(filepath)
    slides_content = []
    
    for i, slide in enumerate(prs.slides, 1):
        slide_data = {
            "slide_number": i,
            "title": "",
            "content": [],
            "notes": ""
        }
        
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    # First text frame with content is usually the title
                    if not slide_data["title"] and shape.shape_type is not None:
                        slide_data["title"] = text
                    else:
                        slide_data["content"].append(text)
            
            # Handle tables
            if shape.has_table:
                table = shape.table
                table_text = []
                for row in table.rows:
                    row_text = [cell.text.strip() for cell in row.cells]
                    table_text.append(" | ".join(row_text))
                if table_text:
                    slide_data["content"].append("\n".join(table_text))
        
        # Extract slide notes
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                slide_data["notes"] = notes
        
        slides_content.append(slide_data)
    
    return slides_content


def extract_pdf(filepath):
    """提取PDF中的文本内容，按页组织"""
    import fitz  # pymupdf
    
    doc = fitz.open(filepath)
    pages_content = []
    
    for i, page in enumerate(doc, 1):
        text = page.get_text().strip()
        if text:
            pages_content.append({
                "page_number": i,
                "content": text
            })
    
    doc.close()
    return pages_content


def extract_docx(filepath):
    """提取 Word 文档的段落和表格文本。"""
    from docx import Document
    doc = Document(filepath)
    parts = []
    for para in doc.paragraphs:
        t = para.text.strip()
        if t:
            parts.append(t)
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            rows.append(" | ".join(cells))
        if rows:
            parts.append("\n".join(rows))
    return "\n\n".join(parts)


def extract_xlsx(filepath):
    """提取 xlsx 所有 sheet 为 [{name, rows}]。用 read_only 降内存。"""
    import openpyxl
    wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
    sheets = []
    try:
        for sheet in wb.worksheets:
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            # 去掉纯空尾行
            while rows and all(c is None or (isinstance(c, str) and not c.strip()) for c in rows[-1]):
                rows.pop()
            if not rows:
                continue
            sheets.append({"name": sheet.title, "rows": rows})
    finally:
        wb.close()
    return sheets


def _md_table(rows):
    if not rows:
        return "(空)"
    col_count = max(len(r) for r in rows) or 1
    def cell(x):
        if x is None:
            return ""
        return str(x).replace("|", "\\|").replace("\n", " ").replace("\r", " ").strip()
    def mk(r):
        padded = list(r) + [None] * (col_count - len(r))
        return "| " + " | ".join(cell(x) for x in padded) + " |"
    out = [mk(rows[0]), "| " + " | ".join(["---"] * col_count) + " |"]
    for r in rows[1:]:
        out.append(mk(r))
    return "\n".join(out)


def extract_csv(filepath, delimiter=None):
    """读取 CSV/TSV 为 rows。自动嗅探分隔符或由调用方指定。"""
    import csv
    # Try utf-8-sig first to strip BOM; fall back to utf-8 with replace.
    try:
        f = open(filepath, "r", encoding="utf-8-sig", newline="")
        sample = f.read(8192)
        f.seek(0)
    except UnicodeDecodeError:
        f = open(filepath, "r", encoding="utf-8", errors="replace", newline="")
        sample = f.read(8192)
        f.seek(0)
    try:
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
        reader = csv.reader(f, delimiter=delimiter)
        rows = [r for r in reader if r]
    finally:
        f.close()
    return rows


def extract_html(filepath):
    """粗略的 HTML 纯文本提取：丢掉 script/style，保留段落分隔。"""
    from html.parser import HTMLParser
    from html import unescape

    BLOCK = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    class _Extract(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
            self._skip_depth = 0
        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "noscript"):
                self._skip_depth += 1
            elif tag in BLOCK:
                self.parts.append("\n")
        def handle_endtag(self, tag):
            if tag in ("script", "style", "noscript") and self._skip_depth > 0:
                self._skip_depth -= 1
            elif tag in BLOCK:
                self.parts.append("\n")
        def handle_data(self, data):
            if self._skip_depth == 0 and data.strip():
                self.parts.append(data.strip() + " ")

    p = _Extract()
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        p.feed(f.read())
    text = unescape("".join(p.parts))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_ipynb(filepath):
    """把 Jupyter Notebook 的 markdown + code 单元拼成 markdown。"""
    with open(filepath, "r", encoding="utf-8") as f:
        nb = json.load(f)
    lang = (nb.get("metadata", {}).get("kernelspec", {}) or {}).get("language", "python")
    chunks = []
    for cell in nb.get("cells", []):
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(src)
        src = src.rstrip()
        if not src.strip():
            continue
        ctype = cell.get("cell_type", "")
        if ctype == "markdown":
            chunks.append(src)
        elif ctype == "code":
            chunks.append(f"```{lang}\n{src}\n```")
        else:
            chunks.append(src)
    return "\n\n".join(chunks)


def extract_image_ocr(filepath):
    """对图片做 OCR。返回 (text_or_none, note)。text_or_none=None 表示依赖缺失。"""
    import shutil as _sh
    # 先查二进制，避免没装 tesseract 时 import pytesseract 顺带拖入 pandas 等大家伙
    if not _sh.which("tesseract"):
        return None, "系统未安装 Tesseract 可执行文件"
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return None, "未安装 pytesseract 或 Pillow"
    try:
        with Image.open(filepath) as img:
            # 优先尝试中英混合；若 chi_sim 语言包缺失则退回默认
            try:
                text = pytesseract.image_to_string(img, lang="chi_sim+eng")
            except pytesseract.TesseractError:
                text = pytesseract.image_to_string(img)
    except pytesseract.TesseractNotFoundError:
        return None, "系统未安装 Tesseract 可执行文件"
    except Exception as e:
        return "", f"OCR 失败: {e}"
    return text.strip(), None


def format_pptx_as_markdown(slides_content, filename):
    """将PPT提取内容格式化为Markdown"""
    lines = [f"# {filename}\n"]

    for slide in slides_content:
        has_text = bool(slide["title"] or slide["content"] or slide["notes"])
        title = slide["title"] or ("(图片slide)" if not has_text else "(无标题)")
        lines.append(f"## Slide {slide['slide_number']}: {title}\n")

        if not has_text:
            lines.append("[图片slide，无文字内容]\n")
        else:
            for content in slide["content"]:
                lines.append(f"{content}\n")
            if slide["notes"]:
                lines.append(f"**老师备注:** {slide['notes']}\n")

        lines.append("---\n")

    return "\n".join(lines)


def format_pdf_as_markdown(pages_content, filename):
    """将PDF提取内容格式化为Markdown"""
    lines = [f"# {filename}\n"]
    
    for page in pages_content:
        lines.append(f"## 第 {page['page_number']} 页\n")
        lines.append(f"{page['content']}\n")
        lines.append("---\n")
    
    return "\n".join(lines)


SUPPORTED_EXTS = {
    ".pptx", ".pdf", ".txt", ".md",
    ".docx", ".xlsx", ".csv", ".tsv",
    ".html", ".htm", ".ipynb",
    ".jpg", ".jpeg", ".png", ".bmp",
}


def process_file(filepath, output_dir):
    """处理单个文件。无法处理的格式静默跳过（返回 None，退出码 0）。"""
    filepath = Path(filepath)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    ext = filepath.suffix.lower()
    filename = filepath.stem
    markdown = None

    if ext == ".pptx":
        print(f"[PPT] 正在提取PPT: {filepath.name}")
        content = extract_pptx(str(filepath))
        markdown = format_pptx_as_markdown(content, filename)
        with open(output_dir / f"{filename}.json", "w", encoding="utf-8") as f:
            json.dump(content, f, ensure_ascii=False, indent=2)

    elif ext == ".pdf":
        print(f"[PDF] 正在提取PDF: {filepath.name}")
        content = extract_pdf(str(filepath))
        markdown = format_pdf_as_markdown(content, filename)
        with open(output_dir / f"{filename}.json", "w", encoding="utf-8") as f:
            json.dump(content, f, ensure_ascii=False, indent=2)

    elif ext == ".docx":
        print(f"[DOC] 正在提取Word: {filepath.name}")
        text = extract_docx(str(filepath))
        markdown = f"# {filename}\n\n{text}\n" if text else f"# {filename}\n\n(Word 文档无文本内容)\n"

    elif ext == ".xlsx":
        print(f"[XLS] 正在提取Excel: {filepath.name}")
        sheets = extract_xlsx(str(filepath))
        parts = [f"# {filename}\n"]
        if not sheets:
            parts.append("(空工作簿)\n")
        for s in sheets:
            parts.append(f"## {s['name']}\n")
            parts.append(_md_table(s["rows"]))
            parts.append("")
        markdown = "\n".join(parts)

    elif ext in (".csv", ".tsv"):
        print(f"[CSV] 正在提取表格: {filepath.name}")
        delim = "\t" if ext == ".tsv" else None
        rows = extract_csv(str(filepath), delim)
        markdown = f"# {filename}\n\n{_md_table(rows)}\n"

    elif ext in (".html", ".htm"):
        print(f"[HTML] 正在提取网页: {filepath.name}")
        text = extract_html(str(filepath))
        markdown = f"# {filename}\n\n{text}\n"

    elif ext == ".ipynb":
        print(f"[IPYNB] 正在提取 Notebook: {filepath.name}")
        text = extract_ipynb(str(filepath))
        markdown = f"# {filename}\n\n{text}\n"

    elif ext in (".jpg", ".jpeg", ".png", ".bmp"):
        print(f"[IMG] 正在对图片 OCR: {filepath.name}")
        text, note = extract_image_ocr(str(filepath))
        if text is None:
            # OCR 依赖缺失 —— 生成占位 md，标注需要安装 tesseract
            markdown = (f"# {filename}\n\n[图片文件] 需要安装 tesseract 才能处理图片。\n\n"
                        f"> 原因: {note}\n\n> 安装指南: `pip install pytesseract Pillow` "
                        f"并安装 Tesseract 可执行文件（Windows 可在 "
                        f"https://github.com/UB-Mannheim/tesseract/wiki 下载）。\n")
            print(f"[SKIP] {note}，写入占位 markdown")
        elif not text.strip():
            markdown = f"# {filename}\n\n[图片文件] OCR 未识别出文字。{(' — ' + note) if note else ''}\n"
        else:
            markdown = f"# {filename}\n\n{text}\n"

    elif ext in (".txt", ".md"):
        print(f"[TXT] 正在提取文本: {filepath.name}")
        text = filepath.read_text(encoding="utf-8", errors="replace")
        markdown = f"# {filename}\n\n{text}\n"

    else:
        # 不认识的格式：不报错，不退出，直接跳过。
        print(f"[SKIP] 不支持的格式: {ext}，跳过 {filepath.name}")
        return None

    # Save markdown version
    md_path = output_dir / f"{filename}.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(markdown)

    print(f"[OK] 已保存: {md_path}")
    return md_path


def main():
    if len(sys.argv) < 3:
        print("Usage: python process_materials.py <input_path> <output_dir>")
        sys.exit(1)
    
    input_path = Path(sys.argv[1])
    output_dir = Path(sys.argv[2])
    
    if input_path.is_file():
        process_file(input_path, output_dir)
    elif input_path.is_dir():
        files = [p for p in input_path.iterdir()
                 if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS]
        if not files:
            print(f"[WARN] 在 {input_path} 中没有找到可处理的文件")
            sys.exit(1)

        print(f"[DIR] 找到 {len(files)} 个可处理文件，开始处理...\n")
        for f in sorted(files):
            process_file(f, output_dir)
        print(f"\n[DONE] 全部处理完成！结果保存在: {output_dir}")
    else:
        print(f"[ERR] 路径不存在: {input_path}")
        sys.exit(1)


if __name__ == "__main__":
    main()
