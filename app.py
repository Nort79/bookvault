import os, re, json, shutil, sqlite3, unicodedata, hashlib, socket, html
from pathlib import Path
from urllib.parse import quote
from flask import Flask, request, jsonify, send_from_directory, render_template, Response, redirect, send_file
from PIL import Image, ImageDraw, ImageFont
import fitz, ebooklib, mobi
from ebooklib import epub
from docx import Document

app = Flask(__name__)
BASE_DIR = Path(__file__).resolve().parent
BOOKS_DIR = BASE_DIR / "books"
COVERS_DIR = BASE_DIR / "covers"
STATIC_DIR = BASE_DIR / "static"
DB_PATH = BASE_DIR / "library.db"
SUPPORTED_EXTS = {".pdf", ".epub", ".mobi", ".docx", ".txt", ".md"}
EXTERNAL_DOCS = {}

BOOKS_DIR.mkdir(exist_ok=True)
COVERS_DIR.mkdir(exist_ok=True)
STATIC_DIR.mkdir(exist_ok=True)

GENRE_RULES = {
    "Horror & Gothic": ["dracula", "vampire", "frankenstein", "horror", "ghost", "strigoi", "groaza", "gothic"],
    "Adventure": ["monte cristo", "cavaler", "mystere", "musketeers", "adventure", "aventur", "island", "treasure", "calator", "templier", "harlequin"],
    "Memoirs & Biography": ["amintiri", "copilarie", "memorii", "memoir", "biography", "biografi", "jurnal", "diary"],
    "Romance & Drama": ["amor", "dragoste", "iubire", "romance", "pride", "prejudice", "emma", "passion", "fiica"],
    "Poetry": ["poezii", "poeme", "versuri", "luceafar", "poetry", "poems", "sonnets"],
    "Sci-Fi & Fantasy": ["dune", "space", "robot", "galaxy", "magic", "wizard", "dragon", "fantasy", "science fiction"],
    "History & Philosophy": ["istorie", "history", "war", "razboi", "filozof", "philosophy", "empire", "imperiu", "crusad"],
    "Tech & Science": ["python", "programming", "code", "software", "data", "science", "fizica", "matematica"],
    "Mystery & Thriller": ["crime", "murder", "detective", "mystery", "thriller", "politist", "secret", "sangele"]
}

KNOWN_GENRES = {"adventure","history","fiction","classic fiction","horror","romance","sci-fi","fantasy","poetry","biography","memoirs","science","philosophy","psychology","religion","thriller","mystery","drama","art","business","self-help","children","general","istorie","beletristica","poezie","psihologie","filozofie","tehnica","stiinta","religie","dezvoltare personala"}

def md5_short(text: str, length: int = 10) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()[:length]

def sanitize_filename(filename: str) -> str:
    p = Path(filename)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", p.stem).strip()
    stem = re.sub(r"\s+", " ", stem) or "book"
    return f"{stem}{p.suffix.lower()}"

GENRE_WORDS = {"fiction", "history", "istorie", "adventure", "aventuri", "classic", "clasic", "horror", "romance", "fantasy", "poetry", "poezie", "biography", "biografii", "memoirs", "memorii", "science", "stiinta", "philosophy", "filozofie", "psychology", "psihologie", "religion", "religie", "thriller", "mystery", "drama", "art", "business", "children", "copii", "general", "crusades", "cruciade", "gothic", "beletristica", "tehnica", "books", "carti", "diverse", "seria"}

def is_author_folder(name: str) -> bool:
    clean = next(iter(name.split("/")), "").strip()
    low = clean.lower()
    if not clean or low in KNOWN_GENRES or any(c.isdigit() for c in clean):
        return False
    words = [w for w in re.split(r"[\s\.\-]+", low) if w]
    if any(w in GENRE_WORDS for w in words):
        return False
    return 2 <= len(words) <= 4

def clean_title_str(raw: str) -> str:
    s = re.sub(r"\[.*?\]", " ", raw)
    s = re.sub(r"#\d+(\.\d+)*~\d+", " ", s)
    s = re.sub(r"^\d+(\.\d+)*[\.\-\s_]+", "", s)
    s = re.sub(r"[_\-]+", " ", s)
    s = re.sub(r"\b(v\.?\s*\d+(\.\d+)*|ver\.?\s*\d+|draft|final|rev\.?\s*\d*|copy|copie|pdf|epub|mobi|docx|retail|qxd)\b", "", s, flags=re.IGNORECASE)
    return " ".join(s.split()).strip() or raw.strip()

def clean_author_str(raw: str) -> str:
    a = re.sub(r"^\d+(\.\d+)*[\.\-\s_]+", "", raw.strip())
    a = re.sub(r"^\[.*?\]\s*", "", a).strip()
    if not a or len(a) < 3 or "@" in a or "?" in a or re.match(r"^[\d\s\.\-\(\)]+$", a) or a.startswith("("): return "Unknown Author"
    return a

def guess_genre(text_blob: str, folder_hint: str = "General") -> str:
    clean_hint = folder_hint.lstrip("_").strip() if folder_hint else "General"
    if clean_hint and clean_hint != "General" and not is_author_folder(clean_hint):
        return clean_hint
    low = unicodedata.normalize("NFKD", text_blob).encode("ascii", "ignore").decode("ascii").lower()
    for genre, keywords in GENRE_RULES.items():
        if any(kw in low for kw in keywords): return genre
    return "Classic & General Fiction"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT, norm_key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL, author TEXT DEFAULT 'Unknown Author', genre TEXT DEFAULT 'General',
            cover TEXT, formats TEXT DEFAULT '[]', status TEXT DEFAULT 'Unread',
            rating INTEGER DEFAULT 0, notes TEXT DEFAULT '',
            progress INTEGER DEFAULT 0, last_pos TEXT DEFAULT '')""")
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()]
        if "progress" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN progress INTEGER DEFAULT 0")
        if "last_pos" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN last_pos TEXT DEFAULT ''")
        conn.execute("""CREATE TABLE IF NOT EXISTS highlights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            quote TEXT NOT NULL,
            note TEXT DEFAULT '',
            color TEXT DEFAULT 'yellow',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")

def normalize_author_tokens(author: str) -> str:
    a = unicodedata.normalize("NFKD", author or "").encode("ascii", "ignore").decode("ascii").lower()
    tokens = sorted(re.sub(r"[^a-z0-9\s]", " ", a).split())
    return " ".join(tokens)

def normalize_title(title: str, author: str = "") -> str:
    t = unicodedata.normalize("NFKD", clean_title_str(title)).encode("ascii", "ignore").decode("ascii").lower()
    a = unicodedata.normalize("NFKD", author or "").encode("ascii", "ignore").decode("ascii").lower()
    if a and a != "unknown author":
        for tok in re.sub(r"[^a-z0-9\s]", " ", a).split():
            if len(tok) > 2:
                t = re.sub(rf"\b{re.escape(tok)}\b", " ", t)
    t_clean = " ".join(re.sub(r"[^a-z0-9\s]", " ", t).split())
    a_clean = normalize_author_tokens(author) if (author and author != "Unknown Author") else ""
    return f"{t_clean}::{a_clean}" if a_clean else t_clean


def clean_filename_info(filename: str):
    raw_stem = Path(filename).stem
    left, _, right = raw_stem.partition(" - ")
    if right:
        return clean_title_str(right), clean_author_str(left)
    return clean_title_str(raw_stem), "Unknown Author"

def generate_placeholder_cover(title: str, author: str, out_path: Path):
    w, h = 400, 600
    colors = [(30, 41, 59), (37, 99, 235), (5, 150, 105), (124, 58, 237), (190, 18, 60)]
    img = Image.new("RGB", (w, h), color=colors[sum(ord(c) for c in title) % len(colors)])
    draw = ImageDraw.Draw(img)
    draw.rectangle([22, 22, w - 22, h - 22], outline=(240, 240, 240), width=2)
    try:
        ft, fa = ImageFont.truetype("arialbd.ttf", 28), ImageFont.truetype("arial.ttf", 20)
    except IOError:
        ft = fa = ImageFont.load_default()
    lines, cur = [], ""
    for word in title.split():
        if len(f"{cur} {word}".strip()) <= 19: cur = f"{cur} {word}".strip()
        else: lines.append(cur); cur = word
    if cur: lines.append(cur)
    y = 130
    for line in lines[:7]:
        draw.text((42, y), line, fill=(255, 255, 255), font=ft); y += 38
    draw.line([42, h - 125, w - 42, h - 125], fill=(210, 210, 210), width=1)
    draw.text((42, h - 100), author[:28], fill=(230, 230, 230), font=fa)
    img.save(out_path, "JPEG", quality=88)

def extract_metadata(filepath: Path, temp_cover: Path):
    ext = filepath.suffix.lower()
    title, author = clean_filename_info(filepath.name)
    has_cover, extra_text = False, f"{title} {filepath.stem}"
    try:
        if ext == ".pdf":
            doc = fitz.open(filepath)
            meta = doc.metadata or {}
            if meta.get("title") and len(meta["title"].strip()) > 2: title = clean_title_str(meta["title"])
            if meta.get("author") and len(meta["author"].strip()) > 1: author = clean_author_str(meta["author"])
            extra_text += " " + (meta.get("subject") or "") + " " + "".join(p.get_text() for p in doc[:2])[:1500]
            if len(doc) > 0:
                doc[0].get_pixmap(matrix=fitz.Matrix(1.2, 1.2)).save(str(temp_cover))
                has_cover = True
        elif ext == ".epub":
            book = epub.read_epub(str(filepath))
            tm, am, sm = book.get_metadata("DC", "title"), book.get_metadata("DC", "creator"), book.get_metadata("DC", "subject")
            if tm: title = clean_title_str(str(next(iter(next(iter(tm))))))
            if am: author = clean_author_str(str(next(iter(next(iter(am))))))
            if sm: extra_text += " " + " ".join(str(s) for s in sm if s)
            for item in book.get_items():
                if (item.get_type() == ebooklib.ITEM_COVER or "cover" in item.get_name().lower()) and item.get_name().lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    temp_cover.write_bytes(item.get_content()); has_cover = True; break
        elif ext == ".mobi":
            td, ep = mobi.extract(str(filepath))
            try:
                if Path(ep).suffix.lower() == ".epub":
                    t, a, hc, et = extract_metadata(Path(ep), temp_cover)
                    if len(t) > 2: title = clean_title_str(t)
                    if a != "Unknown Author": author = clean_author_str(a)
                    has_cover, extra_text = hc, extra_text + " " + et
                else:
                    for imgf in Path(td).rglob("*"):
                        if imgf.suffix.lower() in {".jpg", ".jpeg", ".png"} and "cover" in imgf.name.lower():
                            shutil.copy(imgf, temp_cover); has_cover = True; break
            finally: shutil.rmtree(td, ignore_errors=True)
        elif ext == ".docx":
            doc = Document(str(filepath))
            props = doc.core_properties
            if props.title and len(props.title.strip()) > 2: title = clean_title_str(props.title)
            if props.author and len(props.author.strip()) > 1: author = clean_author_str(props.author)
            extra_text += " " + " ".join(p.text for p in doc.paragraphs[:15])[:1500]
    except Exception: pass
    return title, author, has_cover, extra_text
def index_file(filepath: Path, genre_override: str = None) -> str:
    ext = filepath.suffix.lower()
    if ext not in SUPPORTED_EXTS: return "unsupported"
    rel_folder = filepath.parent.relative_to(BOOKS_DIR)
    raw_folder = str(rel_folder).replace("\\", "/") if str(rel_folder) != "." else "General"
    folder_author = clean_author_str(next(iter(raw_folder.split("/")), "").strip()) if is_author_folder(raw_folder) else None
    inferred = "General" if folder_author else raw_folder
    temp_cover = COVERS_DIR / f"tmp_{md5_short(str(filepath), 12)}.jpg"
    title, author, has_cover, extra_text = extract_metadata(filepath, temp_cover)
    if folder_author and folder_author != "Unknown Author": author = folder_author
    genre = genre_override.strip() if (genre_override and genre_override.strip() and genre_override.strip() != "General") else guess_genre(f"{title} {extra_text}", inferred)
    norm_key = normalize_title(title, author) or normalize_title(filepath.stem)
    title_only_key = normalize_title(title, "")
    rel_path, fmt = filepath.relative_to(BASE_DIR).as_posix(), ext.lstrip(".").upper()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE norm_key = ? OR norm_key = ? OR norm_key LIKE ?",
                           (norm_key, title_only_key, f"{title_only_key}::%")).fetchone()
        if row is None:
            cname = f"{re.sub(r'[^a-z0-9_]', '_', norm_key[:35])}_{md5_short(norm_key, 8)}.jpg"
            fcover = COVERS_DIR / cname
            if has_cover and temp_cover.exists(): shutil.move(str(temp_cover), str(fcover))
            else: generate_placeholder_cover(title, author, fcover)
            conn.execute("INSERT INTO books (norm_key, title, author, genre, cover, formats) VALUES (?, ?, ?, ?, ?, ?)",
                         (norm_key, title, author, genre, f"covers/{cname}", json.dumps([{"ext": fmt, "path": rel_path}])))
            return "added"
        else:
            if temp_cover.exists(): temp_cover.unlink()
            existing_formats = json.loads(row["formats"])
            if any(f["ext"] == fmt and (BASE_DIR / f["path"]).exists() for f in existing_formats):
                return "duplicate"
            formats = [f for f in existing_formats if f["ext"] != fmt]
            formats.append({"ext": fmt, "path": rel_path})
            new_author = author if (row["author"] == "Unknown Author" and author != "Unknown Author") else row["author"]
            conn.execute("UPDATE books SET formats = ?, author = ? WHERE id = ?", (json.dumps(formats), new_author, row["id"]))
            return "merged_format"

def strip_html_to_paragraphs(raw_html: str):
    clean = re.sub(r"<(script|style).*?>.*?</\1>", "", raw_html, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r"</(p|div|h1|h2|h3|h4|li|br)\s*>", "\n", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<[^>]+>", " ", clean)
    text = html.unescape(clean)
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]

def parse_epub_chapters(filepath: Path):
    book = epub.read_epub(str(filepath))
    chapters = []
    spine_ids = [next(iter(item)) for item in book.spine]
    items_map = {item.get_id(): item for item in book.get_items()}
    ordered = [items_map[sid] for sid in spine_ids if sid in items_map] or list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))
    for item in ordered:
        if item.get_type() != ebooklib.ITEM_DOCUMENT: continue
        raw = item.get_content().decode("utf-8", errors="ignore")
        h_match = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", raw, flags=re.DOTALL | re.IGNORECASE)
        ch_title = re.sub(r"<[^>]+>", "", h_match.group(1)).strip() if h_match else f"Section {len(chapters) + 1}"
        paras = strip_html_to_paragraphs(raw)
        if paras:
            chapters.append({"title": ch_title[:80] or f"Section {len(chapters) + 1}", "paragraphs": paras})
    return chapters

def parse_pdf_chapters(filepath: Path):
    doc = fitz.open(str(filepath))
    chapters = []
    pages_per_ch = 15
    noise_re = re.compile(r"^(oceanofpdf\.com|www\.\S+|https?://\S+|pagina\s+\d+|page\s+\d+)$", re.IGNORECASE)
    for start in range(0, len(doc), pages_per_ch):
        end = min(start + pages_per_ch, len(doc))
        paras = []
        for pno in range(start, end):
            blocks = doc[pno].get_text("blocks")
            for b in blocks:
             b_iter = iter(b)
             next(b_iter); next(b_iter); next(b_iter); next(b_iter)
             txt = next(b_iter)
             next(b_iter)
             b_type = next(b_iter)
             if b_type == 0:
                 txt = re.sub(r"-\s*\n\s*", "", txt)

                 txt = " ".join(txt.split()).strip()
                 if txt and not txt.isdigit() and not noise_re.match(txt):
                        paras.append(txt)
        if paras:
            chapters.append({
                "title": f"Paginile {start + 1} – {end}",
                "paragraphs": paras
            })
    return chapters

def parse_book_for_reader(filepath: Path):
    ext = filepath.suffix.lower()
    if ext == ".epub":
        return {"mode": "text", "chapters": parse_epub_chapters(filepath)}
    elif ext == ".mobi":
        td, ep = mobi.extract(str(filepath))
        try:
            ep_path = Path(ep)
            if ep_path.suffix.lower() == ".epub":
                return {"mode": "text", "chapters": parse_epub_chapters(ep_path)}
            else:
                raw = ep_path.read_text(encoding="utf-8", errors="ignore")
                paras = strip_html_to_paragraphs(raw)
                chunk_size = 60
                chapters = [{"title": f"Part {i//chunk_size + 1}", "paragraphs": paras[i:i+chunk_size]} for i in range(0, len(paras), chunk_size)]
                return {"mode": "text", "chapters": chapters}
        finally:
            shutil.rmtree(td, ignore_errors=True)
    elif ext == ".docx":
        doc = Document(str(filepath))
        paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        chunk_size = 50
        chapters = [{"title": f"Part {i//chunk_size + 1}", "paragraphs": paras[i:i+chunk_size]} for i in range(0, len(paras), chunk_size)]
        return {"mode": "text", "chapters": chapters}
    elif ext in {".txt", ".md"}:
        raw = filepath.read_text(encoding="utf-8", errors="ignore")
        paras = [" ".join(line.split()) for line in raw.splitlines() if line.strip()]
        chunk_size = 50
        chapters = [{"title": f"Part {i//chunk_size + 1}", "paragraphs": paras[i:i+chunk_size]} for i in range(0, len(paras), chunk_size)]
        return {"mode": "text", "chapters": chapters}

    elif ext == ".pdf":
        chapters = parse_pdf_chapters(filepath)
        if chapters:
            return {"mode": "text", "chapters": chapters}
        try:
            url = "/" + filepath.relative_to(BASE_DIR).as_posix()
        except ValueError:
            url = f"/api/external-raw?path={quote(str(filepath))}"
        return {"mode": "pdf", "url": url}
    return {"mode": "unsupported"}

@app.route("/")
def home(): return render_template("index.html")

@app.route("/manifest.json")
def serve_manifest(): return send_from_directory(STATIC_DIR, "manifest.json", mimetype="application/manifest+json")

@app.route("/covers/<path:fn>")
def serve_cover(fn): return send_from_directory(COVERS_DIR, fn)

@app.route("/books/<path:fn>")
def serve_book(fn): return send_from_directory(BOOKS_DIR, fn)

@app.route("/api/books")
def api_books():
    with get_db() as conn: rows = conn.execute("SELECT * FROM books ORDER BY title COLLATE NOCASE ASC").fetchall()
    return jsonify([{**dict(r), "formats": json.loads(r["formats"])} for r in rows])

@app.route("/api/books/<int:bid>/read")
def api_read_book(bid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
    if not row: return jsonify({"error": "Not found"}), 404
    formats = json.loads(row["formats"])
    priority = {"EPUB": 1, "MOBI": 2, "DOCX": 3, "PDF": 4}
    formats.sort(key=lambda x: priority.get(x["ext"], 99))
    for fmt in formats:
        fp = BASE_DIR / fmt["path"]
        if fp.exists():
            data = parse_book_for_reader(fp)
            data["format"] = fmt["ext"]
            data["title"] = row["title"]
            data["author"] = row["author"]
            data["progress"] = row["progress"] or 0
            data["last_pos"] = row["last_pos"] or ""
            return jsonify(data)
    return jsonify({"error": "File not found on disk"}), 404

@app.route("/api/books/<int:bid>/progress", methods=["POST"])
def api_save_progress(bid):
    payload = request.get_json(silent=True) or {}
    prog = max(0, min(100, int(payload.get("progress", 0))))
    last_pos = str(payload.get("last_pos", ""))
    with get_db() as conn:
        row = conn.execute("SELECT status FROM books WHERE id = ?", (bid,)).fetchone()
        if not row: return jsonify({"error": "Not found"}), 404
        new_status = row["status"]
        if prog >= 98: new_status = "Finished"
        elif prog > 0 and new_status == "Unread": new_status = "Reading"
        conn.execute("UPDATE books SET progress = ?, last_pos = ?, status = ? WHERE id = ?", (prog, last_pos, new_status, bid))
    return jsonify({"status": "ok", "book_status": new_status})

@app.route("/api/upload", methods=["POST"])
def api_upload():
    genre = request.form.get("genre", "General").strip() or "General"
    safe_dir = re.sub(r'[<>:"/\\|?*]', "", genre)
    tdir = BOOKS_DIR / safe_dir if safe_dir != "General" else BOOKS_DIR
    tdir.mkdir(parents=True, exist_ok=True)
    added, merged, skipped = 0, 0, 0
    for f in request.files.getlist("files"):
        if f.filename and Path(f.filename).suffix.lower() in SUPPORTED_EXTS:
            dest = tdir / sanitize_filename(f.filename)
            is_new_file = not dest.exists()
            if is_new_file:
                f.save(dest)
            res = index_file(dest, genre_override=genre)
            if res == "added": added += 1
            elif res == "merged_format": merged += 1
            else:
                skipped += 1
                if is_new_file and dest.exists():
                    dest.unlink(missing_ok=True)
    return jsonify({"status": "ok", "added": added, "merged": merged, "skipped": skipped})

@app.route("/api/deduplicate", methods=["POST"])
def api_deduplicate():
    merged_books, removed_orphans = 0, 0
    with get_db() as conn:
        for r in conn.execute("SELECT id, title, author, genre, formats FROM books").fetchall():
            g = (r["genre"] or "").strip()
            if is_author_folder(g):
                fixed_author = clean_author_str(g)
                fmts = json.loads(r["formats"])
                folder_hint = "General"
                if fmts:
                    parts = Path(fmts[0]["path"]).parts
                    if len(parts) > 2 and not is_author_folder(parts[1]):
                        folder_hint = parts[1]
                fixed_genre = guess_genre(r["title"], folder_hint)
                conn.execute("UPDATE books SET author = ?, genre = ? WHERE id = ?", (fixed_author, fixed_genre, r["id"]))
            elif g.startswith("_"):
                conn.execute("UPDATE books SET genre = ? WHERE id = ?", (g.lstrip("_").strip() or "General", r["id"]))
        rows = conn.execute("SELECT * FROM books ORDER BY id ASC").fetchall()
        groups = {}
        for r in rows:
            valid_fmts = [f for f in json.loads(r["formats"]) if (BASE_DIR / f["path"]).exists()]
            if not valid_fmts:
                conn.execute("DELETE FROM highlights WHERE book_id = ?", (r["id"],))
                conn.execute("DELETE FROM books WHERE id = ?", (r["id"],))
                removed_orphans += 1
                continue
            item = dict(r)
            item["formats"] = json.dumps(valid_fmts)
            t_key = normalize_title(r["title"], "")
            a_key = normalize_author_tokens(r["author"]) if r["author"] != "Unknown Author" else ""
            g_key = f"{t_key}::{a_key}" if a_key else t_key
            groups.setdefault(g_key, []).append(item)

        for g_key, items in groups.items():
            items.sort(key=lambda x: (x["progress"] or 0, len(json.loads(x["formats"])), -x["id"]), reverse=True)
            master = items[0]
            fmt_map = {f["ext"]: f for f in json.loads(master["formats"])}
            max_prog = master["progress"] or 0
            best_pos = master["last_pos"] or ""
            max_rating = master["rating"] or 0
            best_author = master["author"]
            notes_list = [master["notes"]] if master["notes"] else []
            for dup in items[1:]:
                if (dup["progress"] or 0) > max_prog:
                    max_prog = dup["progress"] or 0
                    best_pos = dup["last_pos"] or best_pos
                max_rating = max(max_rating, dup["rating"] or 0)
                if best_author == "Unknown Author" and dup["author"] != "Unknown Author":
                    best_author = dup["author"]
                if dup["notes"] and dup["notes"] not in notes_list:
                    notes_list.append(dup["notes"])
                for f in json.loads(dup["formats"]):
                    if f["ext"] not in fmt_map:
                        fmt_map[f["ext"]] = f
                conn.execute("UPDATE highlights SET book_id = ? WHERE book_id = ?", (master["id"], dup["id"]))
                conn.execute("DELETE FROM books WHERE id = ?", (dup["id"],))
                merged_books += 1
            conn.execute("""UPDATE books SET formats = ?, progress = ?, last_pos = ?, rating = ?, author = ?, notes = ?
                            WHERE id = ?""",
                         (json.dumps(list(fmt_map.values())), max_prog, best_pos, max_rating, best_author, "\n".join(notes_list), master["id"]))
    return jsonify({"status": "ok", "merged_books": merged_books, "removed_orphans": removed_orphans})
@app.route("/api/books/<int:bid>", methods=["POST"])
def api_update(bid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
        if not row: return jsonify({"error": "Not found"}), 404
        cpath = row["cover"]
        cf = request.files.get("cover")
        if cf and cf.filename:
            cname = f"custom_{bid}_{md5_short(cf.filename, 6)}.jpg"
            Image.open(cf.stream).convert("RGB").save(COVERS_DIR / cname, "JPEG", quality=88)
            cpath = f"covers/{cname}"
        conn.execute("UPDATE books SET title=?, author=?, genre=?, status=?, rating=?, notes=?, cover=? WHERE id=?",
                     (request.form.get("title", row["title"]), request.form.get("author", row["author"]),
                      request.form.get("genre", row["genre"]), request.form.get("status", row["status"]),
                      int(request.form.get("rating", row["rating"])), request.form.get("notes", row["notes"]), cpath, bid))
    return jsonify({"status": "ok"})

@app.route("/api/books/<int:bid>", methods=["DELETE"])
def api_delete(bid):
    with get_db() as conn: conn.execute("DELETE FROM books WHERE id = ?", (bid,))
    return jsonify({"status": "ok"})

@app.route("/api/highlights", methods=["GET", "POST"])
def api_highlights():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        q = (d.get("quote") or "").strip()
        if not q or not d.get("book_id"): return jsonify({"error": "Invalid"}), 400
        with get_db() as conn:
            conn.execute("INSERT INTO highlights (book_id, quote, note, color) VALUES (?, ?, ?, ?)",
                         (int(d["book_id"]), q, (d.get("note") or "").strip(), d.get("color", "yellow")))
        return jsonify({"status": "ok"})
    bid = request.args.get("book_id")
    with get_db() as conn:
        if bid:
            rows = conn.execute("SELECT * FROM highlights WHERE book_id = ? ORDER BY id DESC", (int(bid),)).fetchall()
        else:
            rows = conn.execute("""SELECT h.*, b.title, b.author FROM highlights h
                                   JOIN books b ON h.book_id = b.id ORDER BY h.id DESC""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/highlights/<int:hid>", methods=["DELETE"])
def api_delete_highlight(hid):
    with get_db() as conn:
        conn.execute("DELETE FROM highlights WHERE id = ?", (hid,))
    return jsonify({"status": "ok"})

@app.route("/api/recall")
def api_recall():
    with get_db() as conn:
        rows = conn.execute("""SELECT h.id, h.quote, h.note, h.created_at, b.id AS book_id, b.title, b.author
                               FROM highlights h JOIN books b ON h.book_id = b.id
                               ORDER BY RANDOM() LIMIT 5""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/opds")
def opds_catalog():
    with get_db() as conn: rows = conn.execute("SELECT * FROM books ORDER BY title COLLATE NOCASE ASC").fetchall()
    entries = []
    for r in rows:
        links = ""
        for f in json.loads(r["formats"]):
            mime = {"EPUB": "application/epub+zip", "PDF": "application/pdf", "MOBI": "application/x-mobipocket-ebook"}.get(f["ext"], "application/octet-stream")
            links += f'<link rel="http://opds-spec.org" href="/{quote(f["path"])}" type="{mime}"/>'
        entries.append(f"<entry><title>{html.escape(r['title'])}</title><id>urn:bookvault:{r['id']}</id><author><name>{html.escape(r['author'])}</name></author>{links}</entry>")
    xml = f'<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://w3.org"><id>urn:bookvault:catalog</id><title>BookVault OPDS</title>{"".join(entries)}</feed>'
    return Response(xml, mimetype="application/atom+xml;profile=opds-catalog;kind=acquisition")

@app.route("/open-external")
def open_external_page():
    file_path = request.args.get("file", "").strip().strip('"')
    if not file_path or not os.path.exists(file_path):
        return "Fisierul nu a fost gasit pe disc.", 404
    ext_id = f"ext_{abs(hash(file_path))}"
    p = Path(file_path).resolve()
    EXTERNAL_DOCS[ext_id] = str(p)
    return redirect(f"/?open_ext={ext_id}")

@app.route("/api/external/<ext_id>/read")
def api_read_external(ext_id):
    fp_str = EXTERNAL_DOCS.get(ext_id)
    if not fp_str or not os.path.exists(fp_str):
        return jsonify({"error": "External file not found"}), 404
    fp = Path(fp_str)
    data = parse_book_for_reader(fp)
    data["format"] = fp.suffix.lower().lstrip(".").upper()
    data["title"] = fp.stem
    data["author"] = "Document Extern (Temporar)"
    data["progress"] = 0
    data["last_pos"] = ""
    data["is_external"] = True
    return jsonify(data)

@app.route("/api/external-raw")
def api_external_raw():
    fp_str = request.args.get("path", "")
    if not fp_str or not os.path.exists(fp_str):
        return "Not found", 404
    return send_file(fp_str)

if __name__ == "__main__":
    init_db()
    with get_db() as conn:
        known_paths = {f["path"] for r in conn.execute("SELECT formats FROM books").fetchall() for f in json.loads(r["formats"])}
    for p in BOOKS_DIR.rglob("*"):
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
            if p.relative_to(BASE_DIR).as_posix() not in known_paths:
                index_file(p)
    ip = socket.gethostbyname(socket.gethostname())
    print(f"\n BookVault V3 running at: http://127.0.0.1:5000  |  Phone/Tablet: http://{ip}:5000\n")
    app.run(host="0.0.0.0", port=5000, debug=False)


