#!/usr/bin/env python3
"""
build_knowledge_base.py — 整合课件和转录文本，生成结构化知识库

Usage:
    python build_knowledge_base.py <course_dir>
    
    course_dir: 课程目录，应包含 materials/ 和/或 transcripts/ 子目录

这个脚本将所有材料合并成一个 knowledge_base.md 文件，
方便AI助教在答疑时检索和引用。
"""

import sys
import io
import json
from pathlib import Path

# Force UTF-8 stdout/stderr so prints don't trip on Windows cp936
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass


def collect_by_folder(base_dir, kind_label):
    """Return {folder_posix: [{filename, content, kind}]} from rglob of *.md.

    folder_posix is the POSIX-style relative parent path, "" for base_dir itself.
    """
    base_dir = Path(base_dir)
    if not base_dir.exists():
        return {}

    by_folder = {}
    for md_file in sorted(base_dir.rglob("*.md")):
        rel = md_file.relative_to(base_dir)
        folder = str(rel.parent).replace("\\", "/") if rel.parent != Path(".") else ""
        with open(md_file, "r", encoding="utf-8") as f:
            content = f.read()
        by_folder.setdefault(folder, []).append({
            "filename": md_file.stem,
            "content": content,
            "kind": kind_label,
        })
    return by_folder


def collect_materials(materials_dir):
    """Backwards-compat flat list — used only for counts/summary."""
    by_folder = collect_by_folder(materials_dir, "材料")
    out = []
    for folder in sorted(by_folder):
        out.extend(by_folder[folder])
    return out


def collect_transcripts(transcripts_dir):
    by_folder = collect_by_folder(transcripts_dir, "录音")
    out = []
    for folder in sorted(by_folder):
        out.extend(by_folder[folder])
    return out


def build_knowledge_base(course_dir):
    """构建知识库文件"""
    course_dir = Path(course_dir)
    
    # Load config if exists
    config_path = course_dir / "config.json"
    config = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
    
    course_name = config.get("course_name", course_dir.name)

    mats_by_folder = collect_by_folder(course_dir / "materials", "材料")
    trans_by_folder = collect_by_folder(course_dir / "transcripts", "录音")

    mat_count = sum(len(v) for v in mats_by_folder.values())
    trans_count = sum(len(v) for v in trans_by_folder.values())

    if not mats_by_folder and not trans_by_folder:
        print(f"[WARN] 在 {course_dir} 中没有找到任何已处理的材料或转录文本。")
        print("   请先运行 process_materials.py 和/或 transcribe_audio.py")
        sys.exit(1)

    # Merge: for each folder, combine its materials and transcripts.
    folders = sorted(set(mats_by_folder) | set(trans_by_folder))
    merged = {f: (mats_by_folder.get(f, []) + trans_by_folder.get(f, [])) for f in folders}

    # Build the knowledge base markdown
    lines = []
    lines.append(f"# {course_name} — 知识库\n")
    lines.append(f"> 本知识库由 {mat_count} 份课件和 {trans_count} 份课程录音整合而成。\n")
    lines.append(f"> AI助教在答疑时应优先引用本知识库中的内容。\n")
    lines.append("---\n")

    # Teacher style summary if available
    if "teacher_style" in config:
        style = config["teacher_style"]
        lines.append("## 老师风格档案\n")
        for key, value in style.items():
            if isinstance(value, list):
                lines.append(f"- **{key}**: {', '.join(value)}")
            else:
                lines.append(f"- **{key}**: {value}")
        lines.append("\n---\n")

    # One chapter per folder (root files go under "根目录").
    for folder in folders:
        header = folder if folder else "根目录"
        lines.append(f"## {header}\n")
        for item in merged[folder]:
            lines.append(f"### {item['filename']} [{item['kind']}]\n")
            lines.append(item["content"])
            lines.append("\n---\n")
    
    # Write knowledge base
    kb_path = course_dir / "knowledge_base.md"
    with open(kb_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    
    # Print summary
    print(f"[OK] 知识库构建完成！")
    print(f"   [COURSE] 课程: {course_name}")
    print(f"   [CHAP]   章节数: {len(folders)}")
    print(f"   [PPT]    课件数: {mat_count}")
    print(f"   [AUDIO]  录音数: {trans_count}")
    print(f"   [SAVE]   保存至: {kb_path}")

    # Count approximate words/characters
    with open(kb_path, "r", encoding="utf-8") as f:
        content = f.read()
    char_count = len(content)
    print(f"   [SIZE]   知识库大小: ~{char_count:,} 字符")

    if char_count > 100000:
        print(f"\n[WARN] 知识库较大（{char_count:,}字符），建议分章节加载以提高效率。")
    
    return kb_path


def main():
    if len(sys.argv) < 2:
        print("Usage: python build_knowledge_base.py <course_dir>")
        sys.exit(1)
    
    course_dir = Path(sys.argv[1])
    if not course_dir.exists():
        print(f"[ERR] 目录不存在: {course_dir}")
        sys.exit(1)
    
    build_knowledge_base(course_dir)


if __name__ == "__main__":
    main()
