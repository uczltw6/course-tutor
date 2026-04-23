"""
Course Tutor — AI课程助教工作台
================================
纯Python项目，一条命令启动：python server.py

启动后打开 http://localhost:5000 即可使用Dashboard。
"""

import os
import sys
import io
import json
import shutil
import subprocess
import re
import threading
import zipfile
from pathlib import Path
from flask import Flask, request, jsonify, render_template, send_from_directory, send_file
from flask_cors import CORS
from werkzeug.utils import secure_filename

# Force UTF-8 stdout/stderr for the server process (Windows default is cp936)
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ('utf-8', 'utf8'):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    except Exception:
        pass

app = Flask(__name__)
CORS(app)

# ─── 路径配置 ──────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
COURSES_DIR = BASE_DIR / "data" / "courses"
SCRIPTS_DIR = BASE_DIR / "scripts"
COURSES_DIR.mkdir(parents=True, exist_ok=True)

AUDIO_EXTS = {'mp3', 'm4a', 'wav', 'flac', 'ogg', 'aac'}
VIDEO_EXTS = {'mp4', 'mov', 'avi', 'mkv', 'webm'}
SLIDE_EXTS = {'pptx', 'ppt'}
TEXT_EXTS = {'txt', 'md'}
DOC_EXTS = {'doc', 'docx'}
SPREADSHEET_EXTS = {'xlsx', 'xls', 'csv', 'tsv'}
IMAGE_EXTS = {'jpg', 'jpeg', 'png', 'bmp'}
HTML_EXTS = {'html', 'htm'}
NOTEBOOK_EXTS = {'ipynb'}

# Logical categories we know how to process end-to-end.
MATERIAL_TYPES = {'ppt', 'pdf', 'text', 'doc', 'spreadsheet', 'image', 'html', 'notebook'}
MEDIA_TYPES = {'audio', 'video'}
JUNK_BASENAMES = {"thumbs.db", "desktop.ini"}
JUNK_SUFFIXES = (".tmp", ".bak", ".crdownload", ".part", "~")
MAX_FILE_BYTES = 500 * 1024 * 1024  # 500 MB — skip anything larger (likely raw video)

# Async progress tracking for /process-all. Keyed by course id.
_PROGRESS = {}          # cid -> {total, done, current, results, running, started_at}
_PROGRESS_LOCK = threading.Lock()


def _is_junk_name(name):
    """True if the filename looks like a system/temporary file we should ignore."""
    low = (name or "").lower()
    if not low or low in JUNK_BASENAMES:
        return True
    return any(low.endswith(s) for s in JUNK_SUFFIXES)


def get_file_type(filename):
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if ext in SLIDE_EXTS: return 'ppt'
    if ext == 'pdf': return 'pdf'
    if ext in DOC_EXTS: return 'doc'
    if ext in SPREADSHEET_EXTS: return 'spreadsheet'
    if ext in IMAGE_EXTS: return 'image'
    if ext in HTML_EXTS: return 'html'
    if ext in NOTEBOOK_EXTS: return 'notebook'
    if ext in AUDIO_EXTS: return 'audio'
    if ext in VIDEO_EXTS: return 'video'
    if ext in TEXT_EXTS: return 'text'
    return 'unknown'


def _subprocess_env():
    """Child env that forces UTF-8 I/O so prints don't die on Windows cp936."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_script(args):
    """Run a helper script with UTF-8 I/O and return (ok, stderr)."""
    return subprocess.run(
        args, check=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=_subprocess_env(),
    )


def fmt_size(n):
    if n < 1024: return f"{n} B"
    if n < 1048576: return f"{n/1024:.1f} KB"
    return f"{n/1048576:.1f} MB"


def load_course(d):
    cfg_path = d / "config.json"
    if not cfg_path.exists():
        return None
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    raw = d / "raw"
    files = []
    if raw.exists():
        for fp in sorted(raw.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(raw)
            # Same filter as upload path: dotfiles, __MACOSX, ~$ Office locks, Thumbs.db, *.tmp, etc.
            if _skip_path_member(str(rel).replace("\\", "/")):
                continue

            folder = str(rel.parent).replace("\\", "/") if rel.parent != Path(".") else ""
            path = str(rel).replace("\\", "/")
            size_bytes = fp.stat().st_size
            ft = get_file_type(fp.name)

            if ft == 'unknown':
                status = "unsupported"
            elif size_bytes > MAX_FILE_BYTES:
                status = "oversized"
            else:
                status = "pending"
                if ft in MATERIAL_TYPES:
                    if (d / "materials" / rel.parent / f"{fp.stem}.md").exists():
                        status = "processed"
                elif ft in MEDIA_TYPES:
                    if (d / "transcripts" / rel.parent / f"{fp.stem}.md").exists():
                        status = "transcribed"

            files.append({
                "name": fp.name,
                "folder": folder,
                "path": path,
                "type": ft,
                "size": fmt_size(size_bytes),
                "size_bytes": size_bytes,
                "status": status,
            })

    kb = None
    kb_path = d / "knowledge_base.md"
    if kb_path.exists():
        txt = kb_path.read_text(encoding="utf-8")
        kb = {"size": f"{len(txt):,} 字符",
              "chars": len(txt),
              "chapters": max(txt.count("\n## "), 1)}

    return {
        "id": d.name,
        "name": cfg.get("course_name", d.name),
        "teacher": cfg.get("teacher_name", "未设置"),
        "color": cfg.get("color", "#6366F1"),
        "files": files,
        "style": cfg.get("teacher_style"),
        "kb": kb,
    }


def _skip_path_member(name):
    """Skip macOS metadata, dotfiles, Windows junk, Office lock files, and temp/backup
    files at any depth. Shared by zip extract and direct upload."""
    if not name:
        return True
    parts = name.replace("\\", "/").split("/")
    for seg in parts:
        if not seg:
            continue
        if seg.startswith("__MACOSX"):
            return True
        if seg.startswith(".") or seg.startswith("~$"):
            return True
        if seg.lower() in JUNK_BASENAMES:
            return True
    last = parts[-1].lower()
    if any(last.endswith(s) for s in JUNK_SUFFIXES):
        return True
    return False


# Legacy alias — keep the old name so existing callers still work.
_skip_zip_member = _skip_path_member


def _safe_relative_parts(rel):
    """Normalize and sanitize a user-supplied relative path.

    Returns a tuple of path components (str) safe to join under raw/, or None
    if the path is empty / escapes / hits a system file. Strips `..`, `.`,
    empty segments, absolute prefixes, and drive letters.
    """
    if not rel:
        return None
    rel = rel.replace("\\", "/").lstrip("/")
    parts = []
    for seg in rel.split("/"):
        if not seg or seg == "." or seg == "..":
            continue
        # Strip any Windows drive-letter artifact like "C:" — just in case.
        seg = seg.replace(":", "_")
        parts.append(seg)
    if not parts:
        return None
    if _skip_path_member("/".join(parts)):
        return None
    return tuple(parts)


def _zip_member_name(info):
    """Best-effort fix for legacy GBK-encoded filenames in zips from Chinese Windows."""
    name = info.filename
    # ZIP spec bit 11 = UTF-8 flag; if unset, zipfile decodes as CP437 which mangles Chinese.
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("gbk")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name.replace("\\", "/").lstrip("/")


def extract_zip_to_raw(zip_path, raw_dir):
    """Extract zip into raw_dir preserving subdirectory structure.

    If every member is under one common top-level folder (e.g. 考研英语/...),
    strip that wrapper. Returns list of extracted POSIX-style relative paths.
    """
    with zipfile.ZipFile(zip_path) as zf:
        members = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = _zip_member_name(info)
            if _skip_zip_member(name):
                continue
            members.append((info, name))

        # If every member sits under the same top-level dir, drop it.
        top_levels = {n.split("/", 1)[0] for _, n in members}
        strip_prefix = None
        if len(members) > 0 and len(top_levels) == 1 and all("/" in n for _, n in members):
            strip_prefix = next(iter(top_levels)) + "/"

        raw_resolved = raw_dir.resolve()
        extracted = []
        for info, name in members:
            if strip_prefix and name.startswith(strip_prefix):
                name = name[len(strip_prefix):]
            if not name:
                continue
            dest = raw_dir / name
            # Zip-slip guard: refuse anything escaping raw_dir.
            try:
                dest.resolve().relative_to(raw_resolved)
            except ValueError:
                continue
            # Avoid overwriting existing files; add a counter.
            if dest.exists():
                stem, suffix = dest.stem, dest.suffix
                parent = dest.parent
                i = 1
                while (parent / f"{stem} ({i}){suffix}").exists():
                    i += 1
                dest = parent / f"{stem} ({i}){suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(str(dest.relative_to(raw_dir)).replace("\\", "/"))
    return extracted


def save_config(d, updates):
    p = d / "config.json"
    cfg = {}
    if p.exists():
        with open(p, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    cfg.update(updates)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ─── 页面路由 ──────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/static/<path:filename>")
def static_files(filename):
    return send_from_directory("static", filename)


# ─── API路由 ──────────────────────────────────────────────────

@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/api/courses")
def list_courses():
    courses = []
    for d in sorted(COURSES_DIR.iterdir()) if COURSES_DIR.exists() else []:
        if d.is_dir() and not d.name.startswith('.'):
            c = load_course(d)
            if c: courses.append(c)
    return jsonify({"courses": courses})


@app.route("/api/courses", methods=["POST"])
def create_course():
    data = request.json
    name = data.get("name", "").strip()
    teacher = data.get("teacher", "").strip()
    if not name:
        return jsonify({"error": "课程名称不能为空"}), 400

    cid = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff-]', '', name.replace(" ", "-"))
    if not cid:
        cid = f"course-{os.urandom(4).hex()}"

    d = COURSES_DIR / cid
    d.mkdir(parents=True, exist_ok=True)
    (d / "raw").mkdir(exist_ok=True)
    (d / "materials").mkdir(exist_ok=True)
    (d / "transcripts").mkdir(exist_ok=True)

    colors = ['#6366F1', '#EC4899', '#F59E0B', '#10B981', '#3B82F6']
    save_config(d, {
        "course_name": name,
        "teacher_name": teacher or "未设置",
        "color": colors[hash(name) % len(colors)],
        "language": "zh",
    })
    return jsonify({"success": True, "id": cid})


@app.route("/api/courses/<cid>", methods=["PUT"])
def update_course(cid):
    d = COURSES_DIR / cid
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404

    data = request.json or {}
    updates = {}
    if "name" in data:
        name = str(data["name"]).strip()
        if not name:
            return jsonify({"error": "课程名称不能为空"}), 400
        updates["course_name"] = name
    if "teacher" in data:
        teacher = str(data["teacher"]).strip()
        updates["teacher_name"] = teacher or "未设置"

    if not updates:
        return jsonify({"error": "没有要更新的字段"}), 400

    save_config(d, updates)
    return jsonify({"success": True})


@app.route("/api/courses/<cid>", methods=["DELETE"])
def delete_course(cid):
    d = COURSES_DIR / cid
    # Guard against path traversal via malformed cid.
    try:
        d.resolve().relative_to(COURSES_DIR.resolve())
    except ValueError:
        return jsonify({"error": "非法的课程 ID"}), 400
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404
    shutil.rmtree(d)
    return jsonify({"success": True})


@app.route("/api/courses/<cid>/upload", methods=["POST"])
def upload_files(cid):
    """Accept a mix of single files, folder uploads (paths carry subdir info), and zips.

    Form fields:
      files: multiple file parts (required)
      paths: parallel list of relative paths, one per file (optional — defaults to filename)

    Behavior:
      - Each file is saved at raw/<safe-rel-path> (subdirs created as needed).
      - System/junk files (__MACOSX, .DS_Store, ~$lock, Thumbs.db, .tmp/.bak …) are skipped.
      - .zip files are expanded in place (into their parent dir) after save, then deleted.
    """
    d = COURSES_DIR / cid
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404

    raw = d / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    raw_resolved = raw.resolve()

    files = request.files.getlist("files")
    paths = request.form.getlist("paths")

    uploaded = []
    skipped = 0
    extracted_total = 0
    zip_paths = []  # tuples of (saved_Path, parent_raw_subdir_Path) to extract after save loop

    for i, f in enumerate(files):
        if not f.filename:
            continue
        # Prefer the explicit `paths[i]` (folder upload preserves subdir structure);
        # fall back to f.filename (single-file drop/select — no subdir).
        raw_rel = paths[i] if i < len(paths) and paths[i] else f.filename
        parts = _safe_relative_parts(raw_rel)
        if parts is None:
            skipped += 1
            continue

        dest = raw.joinpath(*parts)
        # Resolve and verify the target stays within raw/ — defense in depth.
        try:
            dest.resolve().relative_to(raw_resolved)
        except ValueError:
            skipped += 1
            continue

        # Collision: auto-suffix with (1), (2), ...
        if dest.exists():
            stem, suffix = dest.stem, dest.suffix
            parent = dest.parent
            n = 1
            while (parent / f"{stem} ({n}){suffix}").exists():
                n += 1
            dest = parent / f"{stem} ({n}){suffix}"

        dest.parent.mkdir(parents=True, exist_ok=True)
        f.save(str(dest))

        rel_posix = "/".join(parts)
        if dest.suffix.lower() == ".zip":
            zip_paths.append((dest, dest.parent))
            uploaded.append(rel_posix)
        else:
            uploaded.append(rel_posix)

    # Second pass: expand any uploaded zip into the same parent directory, then delete.
    for zip_path, parent_dir in zip_paths:
        try:
            names = extract_zip_to_raw(zip_path, parent_dir)
            extracted_total += len(names)
        except zipfile.BadZipFile:
            # Keep going; just note it as a skipped extraction (the zip itself remains uploaded).
            print(f"[WARN] Invalid zip, leaving as-is: {zip_path.name}")
            continue
        finally:
            try:
                zip_path.unlink()
            except OSError:
                pass

    return jsonify({
        "success": True,
        "count": len(uploaded),
        "skipped": skipped,
        "extracted": extracted_total,
    })


def _resolve_raw_path(d, rel):
    """Resolve a user-supplied relative path inside raw/, guarding against traversal.

    Returns (fp, rel_path) or (None, error_msg).
    """
    if not rel:
        return None, "缺少 path 参数"
    rel = rel.replace("\\", "/").lstrip("/")
    raw = d / "raw"
    fp = raw / rel
    try:
        fp.resolve().relative_to(raw.resolve())
    except ValueError:
        return None, "非法路径"
    if not fp.exists() or not fp.is_file():
        return None, f"文件不存在: {rel}"
    return fp, None


def _course_lang(d):
    cfg_path = d / "config.json"
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as f:
            return json.load(f).get("language", "zh")
    return "zh"


def _process_one(d, fp):
    """Process a single file. Raises on subprocess failure. Returns output md Path or None."""
    raw = d / "raw"
    rel = fp.relative_to(raw)
    ft = get_file_type(fp.name)
    if ft in MATERIAL_TYPES:
        out_dir = d / "materials" / rel.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        _run_script([sys.executable, str(SCRIPTS_DIR / "process_materials.py"),
                     str(fp), str(out_dir)])
        return out_dir / f"{fp.stem}.md"
    elif ft in MEDIA_TYPES:
        out_dir = d / "transcripts" / rel.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        _run_script([sys.executable, str(SCRIPTS_DIR / "transcribe_audio.py"),
                     str(fp), str(out_dir),
                     "--language", _course_lang(d), "--model", "base"])
        return out_dir / f"{fp.stem}.md"
    # Unknown type — silently skip.
    return None


@app.route("/api/courses/<cid>/process", methods=["POST"])
def process_file(cid):
    d = COURSES_DIR / cid
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404

    data = request.json or {}
    # Prefer `path` (relative to raw/, may contain subdirs); fall back to legacy `filename`.
    rel = data.get("path") or data.get("filename")
    fp, err = _resolve_raw_path(d, rel)
    if err:
        return jsonify({"error": err}), 404 if "不存在" in err else 400

    ft = get_file_type(fp.name)
    if ft == 'unknown':
        return jsonify({"error": "该格式暂不支持，已自动跳过"}), 400
    if fp.stat().st_size > MAX_FILE_BYTES:
        return jsonify({"error": "文件过大（>500MB），建议本地处理"}), 400

    try:
        _process_one(d, fp)
        return jsonify({"success": True})
    except subprocess.CalledProcessError as e:
        err = (e.stderr or "")[:500]
        return jsonify({"error": f"处理失败: {err}"}), 500


def _collect_pending(d):
    """List raw/ files that are eligible for /process-all (skips processed + oversized)."""
    raw = d / "raw"
    pending = []
    if not raw.exists():
        return pending
    for fp in sorted(raw.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(raw)
        if _skip_path_member(str(rel).replace("\\", "/")):
            continue
        if fp.stat().st_size > MAX_FILE_BYTES:
            continue
        ft = get_file_type(fp.name)
        if ft in MATERIAL_TYPES:
            if (d / "materials" / rel.parent / f"{fp.stem}.md").exists():
                continue
        elif ft in MEDIA_TYPES:
            if (d / "transcripts" / rel.parent / f"{fp.stem}.md").exists():
                continue
        else:
            # Unknown — never enqueue.
            continue
        pending.append(fp)
    return pending


def _run_process_all(cid, d, pending):
    """Background worker for /process-all — updates _PROGRESS[cid]."""
    raw = d / "raw"
    try:
        for fp in pending:
            rel = str(fp.relative_to(raw)).replace("\\", "/")
            with _PROGRESS_LOCK:
                _PROGRESS[cid]["current"] = rel
            try:
                _process_one(d, fp)
                with _PROGRESS_LOCK:
                    _PROGRESS[cid]["results"].append({"file": rel, "ok": True})
            except subprocess.CalledProcessError as e:
                err = (e.stderr or str(e))[:200]
                with _PROGRESS_LOCK:
                    _PROGRESS[cid]["results"].append({"file": rel, "ok": False, "err": err})
            except Exception as e:
                with _PROGRESS_LOCK:
                    _PROGRESS[cid]["results"].append({"file": rel, "ok": False, "err": str(e)[:200]})
            with _PROGRESS_LOCK:
                _PROGRESS[cid]["done"] += 1
    finally:
        with _PROGRESS_LOCK:
            _PROGRESS[cid]["running"] = False
            _PROGRESS[cid]["current"] = ""


@app.route("/api/courses/<cid>/process-all", methods=["POST"])
def process_all(cid):
    d = COURSES_DIR / cid
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404

    # If a previous run is still going, don't start a second one.
    with _PROGRESS_LOCK:
        cur = _PROGRESS.get(cid)
        if cur and cur.get("running"):
            return jsonify({"success": True, "already_running": True,
                            "total": cur["total"], "done": cur["done"]})

    pending = _collect_pending(d)
    with _PROGRESS_LOCK:
        _PROGRESS[cid] = {
            "total": len(pending),
            "done": 0,
            "current": "",
            "results": [],
            "running": len(pending) > 0,
        }

    if not pending:
        return jsonify({"success": True, "started": False, "total": 0})

    t = threading.Thread(target=_run_process_all, args=(cid, d, pending), daemon=True)
    t.start()
    return jsonify({"success": True, "started": True, "total": len(pending)})


@app.route("/api/courses/<cid>/process-all/progress")
def process_all_progress(cid):
    with _PROGRESS_LOCK:
        cur = _PROGRESS.get(cid)
        if not cur:
            return jsonify({"running": False, "total": 0, "done": 0,
                            "current": "", "results": []})
        # Return a shallow copy so the caller can't mutate our state.
        return jsonify({**cur, "results": list(cur["results"])})


@app.route("/api/courses/<cid>/extract-style", methods=["POST"])
def extract_style(cid):
    d = COURSES_DIR / cid
    trans_dir = d / "transcripts"
    all_text = ""
    for f in trans_dir.rglob("*.md") if trans_dir.exists() else []:
        all_text += f.read_text(encoding="utf-8") + "\n"
    if not all_text.strip():
        return jsonify({"error": "没有转录文本可分析"}), 400

    # 简单高频短语提取
    phrases = []
    for p in [r'比如说', r'你们想一想', r'关键在于', r'也就是说', r'换句话说',
              r'注意[了啊哈]?', r'重点来了', r'简单来说', r'所以说', r'换个角度']:
        if re.search(p, all_text):
            phrases.append(re.search(p, all_text).group())
    if not phrases:
        phrases = ["需要更多文本来分析"]

    style = {
        "口头禅": phrases[:8],
        "解释策略": "从转录文本分析得出（可手动编辑完善）",
        "举例偏好": "待深度分析",
        "语气特征": "待深度分析",
    }
    save_config(d, {"teacher_style": style})
    return jsonify({"success": True, "style": style})


@app.route("/api/courses/<cid>/build-kb", methods=["POST"])
def build_kb(cid):
    d = COURSES_DIR / cid
    if not d.exists():
        return jsonify({"error": "课程不存在"}), 404
    try:
        _run_script([sys.executable, str(SCRIPTS_DIR / "build_knowledge_base.py"),
                     str(d)])
        return jsonify({"success": True})
    except subprocess.CalledProcessError as e:
        err = (e.stderr or "")[:500]
        return jsonify({"error": f"构建失败: {err}"}), 500


def _kb_path(cid):
    """Resolve knowledge_base.md for <cid>, guarding against path traversal."""
    d = COURSES_DIR / cid
    try:
        d.resolve().relative_to(COURSES_DIR.resolve())
    except ValueError:
        return None
    kb = d / "knowledge_base.md"
    return kb if kb.exists() else None


@app.route("/api/courses/<cid>/kb-content")
def get_kb_content(cid):
    kb = _kb_path(cid)
    if not kb:
        return jsonify({"error": "知识库不存在"}), 404
    return jsonify({"content": kb.read_text(encoding="utf-8")})


@app.route("/api/courses/<cid>/kb-download")
def download_kb(cid):
    kb = _kb_path(cid)
    if not kb:
        return "知识库不存在", 404
    return send_file(
        kb, as_attachment=True,
        download_name=f"knowledge_base_{cid}.md",
        mimetype="text/markdown; charset=utf-8",
    )


# ─── 启动 ──────────────────────────────────────────────────────
if __name__ == "__main__":
    print()
    print("  [APP] Course Tutor — AI课程助教工作台")
    print("  ----------------------------------")
    print(f"  [DATA] 课程数据: {COURSES_DIR}")
    print(f"  [URL]  打开浏览器: http://localhost:5000")
    print()
    # use_reloader=False: Flask's watchdog watches the whole project dir by default,
    # so uploads into data/courses/ or background output files would trigger a reload
    # mid-processing and wipe in-memory state (e.g. _PROGRESS).
    app.run(debug=True, port=5000, use_reloader=False)
