#!/usr/bin/env python3
"""
transcribe_audio.py — 使用OpenAI Whisper转录课程音频

Usage:
    python transcribe_audio.py <audio_path> <output_dir> [--language zh] [--model base]
    
    audio_path: 音频文件路径（支持 mp3, wav, m4a, flac, ogg）
    output_dir: 输出目录
    --language: 语言代码（zh=中文, en=英文，默认自动检测）
    --model: Whisper模型大小（tiny/base/small/medium/large，默认base）

首次运行会自动下载Whisper模型，请耐心等待。
"""

import sys
import os
import io
import argparse
import json
from pathlib import Path
from datetime import timedelta

# Force UTF-8 stdout/stderr so prints don't trip on Windows cp936
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass


def ensure_whisper_installed():
    """确保whisper已安装"""
    try:
        import whisper
        return True
    except ImportError:
        print("[PKG] 正在安装 openai-whisper...")
        os.system("pip install openai-whisper --break-system-packages -q")
        try:
            import whisper
            return True
        except ImportError:
            print("[ERR] Whisper安装失败，请手动运行: pip install openai-whisper --break-system-packages")
            return False


def format_timestamp(seconds):
    """将秒数转换为 HH:MM:SS 格式"""
    td = timedelta(seconds=int(seconds))
    return str(td)


def transcribe(audio_path, output_dir, language=None, model_name="base"):
    """转录音频文件"""
    import whisper
    
    audio_path = Path(audio_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    print(f"[MIC] 正在加载 Whisper {model_name} 模型...")
    model = whisper.load_model(model_name)

    print(f"[AUDIO] 正在转录: {audio_path.name}")
    print("   （这可能需要几分钟，取决于音频长度...）")
    
    options = {"verbose": False}
    if language:
        options["language"] = language
    
    result = model.transcribe(str(audio_path), **options)
    
    detected_lang = result.get("language", "unknown")
    print(f"   检测到语言: {detected_lang}")
    
    # Save full transcript as markdown (readable)
    filename = audio_path.stem
    
    # Plain text version
    plain_text = result["text"]
    plain_path = output_dir / f"{filename}_plain.txt"
    with open(plain_path, "w", encoding="utf-8") as f:
        f.write(plain_text)
    
    # Timestamped version (more useful for locating specific moments)
    timestamped_lines = []
    for segment in result["segments"]:
        start = format_timestamp(segment["start"])
        end = format_timestamp(segment["end"])
        text = segment["text"].strip()
        timestamped_lines.append(f"[{start} → {end}] {text}")
    
    ts_path = output_dir / f"{filename}_timestamped.txt"
    with open(ts_path, "w", encoding="utf-8") as f:
        f.write("\n".join(timestamped_lines))
    
    # Markdown version for knowledge base integration
    md_lines = [f"# 课程录音转录: {filename}\n"]
    md_lines.append(f"- **语言**: {detected_lang}")
    md_lines.append(f"- **总时长**: {format_timestamp(result['segments'][-1]['end'] if result['segments'] else 0)}")
    md_lines.append(f"- **Whisper模型**: {model_name}\n")
    md_lines.append("---\n")
    
    # Group into ~5 minute chunks for readability
    chunk_duration = 300  # 5 minutes in seconds
    current_chunk_start = 0
    current_chunk_texts = []
    chunk_num = 1
    
    for segment in result["segments"]:
        if segment["start"] >= current_chunk_start + chunk_duration and current_chunk_texts:
            chunk_start_ts = format_timestamp(current_chunk_start)
            chunk_end_ts = format_timestamp(current_chunk_start + chunk_duration)
            md_lines.append(f"## 段落 {chunk_num} [{chunk_start_ts} - {chunk_end_ts}]\n")
            md_lines.append(" ".join(current_chunk_texts) + "\n")
            
            chunk_num += 1
            current_chunk_start = segment["start"]
            current_chunk_texts = []
        
        current_chunk_texts.append(segment["text"].strip())
    
    # Last chunk
    if current_chunk_texts:
        chunk_start_ts = format_timestamp(current_chunk_start)
        chunk_end_ts = format_timestamp(result["segments"][-1]["end"])
        md_lines.append(f"## 段落 {chunk_num} [{chunk_start_ts} - {chunk_end_ts}]\n")
        md_lines.append(" ".join(current_chunk_texts) + "\n")
    
    md_path = output_dir / f"{filename}.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))
    
    # Save raw segments as JSON for programmatic access
    json_path = output_dir / f"{filename}_segments.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({
            "language": detected_lang,
            "text": plain_text,
            "segments": [
                {
                    "start": s["start"],
                    "end": s["end"],
                    "text": s["text"].strip()
                }
                for s in result["segments"]
            ]
        }, f, ensure_ascii=False, indent=2)
    
    print(f"\n[OK] 转录完成！")
    print(f"   [TXT]  纯文本: {plain_path}")
    print(f"   [TIME] 带时间戳: {ts_path}")
    print(f"   [MD]   Markdown: {md_path}")
    print(f"   [JSON] JSON: {json_path}")
    
    return md_path


def main():
    parser = argparse.ArgumentParser(description="使用Whisper转录课程音频")
    parser.add_argument("audio_path", help="音频文件路径")
    parser.add_argument("output_dir", help="输出目录")
    parser.add_argument("--language", "-l", default=None, help="语言代码 (zh/en/ja/...)")
    parser.add_argument("--model", "-m", default="base", 
                        choices=["tiny", "base", "small", "medium", "large"],
                        help="Whisper模型大小 (默认: base)")
    
    args = parser.parse_args()
    
    if not Path(args.audio_path).exists():
        print(f"[ERR] 文件不存在: {args.audio_path}")
        sys.exit(1)
    
    if not ensure_whisper_installed():
        sys.exit(1)
    
    transcribe(args.audio_path, args.output_dir, args.language, args.model)


if __name__ == "__main__":
    main()
