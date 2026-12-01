import os, re, io, json, shutil, sqlite3, unicodedata, hashlib, socket, html
import urllib.request, urllib.error
import threading, time, asyncio
from pathlib import Path
from urllib.parse import quote, urlencode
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

try:
    import edge_tts
except Exception:
    edge_tts = None
try:
    from rapidocr_onnxruntime import RapidOCR
except Exception:
    RapidOCR = None

TTS_CACHE_DIR = BASE_DIR / "tts_cache"
TTS_MAX_AGE = 15 * 60
TTS_VOICE_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2,4}-[A-Za-z]+Neural$")
TTS_VOICES = ["ro-RO-EmilNeural", "ro-RO-AlinaNeural", "en-US-AndrewNeural", "fr-FR-HenriNeural"]
OCR_JOBS = {}          # pdf path (str) -> {"state","done","total","error"}
OCR_LOCK = threading.Lock()
_OCR_ENGINE = None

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
        for col in ("synopsis", "publisher", "published_year", "series"):
            if col not in cols:
                conn.execute(f"ALTER TABLE books ADD COLUMN {col} TEXT DEFAULT ''")
        conn.execute("""CREATE TABLE IF NOT EXISTS highlights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            quote TEXT NOT NULL,
            note TEXT DEFAULT '',
            color TEXT DEFAULT 'yellow',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        if "finished_at" not in cols:
            conn.execute("ALTER TABLE books ADD COLUMN finished_at TEXT")
        conn.execute("""CREATE TABLE IF NOT EXISTS collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            icon TEXT DEFAULT '📚',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS book_collections (
            book_id INTEGER NOT NULL,
            collection_id INTEGER NOT NULL,
            PRIMARY KEY (book_id, collection_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reading_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER,
            duration_seconds INTEGER DEFAULT 0,
            pages_read INTEGER DEFAULT 0,
            session_date TEXT DEFAULT (date('now','localtime')))""")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        hcols = [r["name"] for r in conn.execute("PRAGMA table_info(highlights)").fetchall()]
        if "color" not in hcols:
            conn.execute("ALTER TABLE highlights ADD COLUMN color TEXT DEFAULT 'yellow'")
        conn.execute("""CREATE TABLE IF NOT EXISTS bookmarks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            chapter_index INTEGER DEFAULT 0,
            scroll_position REAL DEFAULT 0,
            label TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
            book_id UNINDEXED, chapter_index UNINDEXED, chapter_title, content,
            tokenize='unicode61 remove_diacritics 2')""")
        conn.execute("CREATE TABLE IF NOT EXISTS fts_indexed (book_id INTEGER PRIMARY KEY, indexed_at TEXT DEFAULT (datetime('now','localtime')))")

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

OCR_SCHEMA = "CREATE TABLE IF NOT EXISTS ocr_pages (path TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY(path, page))"

def ocr_key(filepath: Path) -> str:
    try: return Path(filepath).resolve().relative_to(BASE_DIR).as_posix()
    except ValueError: return str(Path(filepath).resolve())

def load_ocr_pages(filepath: Path) -> dict:
    try:
        with get_db() as conn:
            conn.execute(OCR_SCHEMA)
            rows = conn.execute("SELECT page, text FROM ocr_pages WHERE path = ?", (ocr_key(filepath),)).fetchall()
        return {r["page"]: json.loads(r["text"]) for r in rows}
    except Exception:
        return {}

def pdf_scanned_pages(doc):
    return [i for i in range(len(doc)) if not doc[i].get_text("text").strip()]

def parse_pdf_chapters(filepath: Path):
    doc = fitz.open(str(filepath))
    chapters = []
    pages_per_ch = 15
    ocr_cache = load_ocr_pages(filepath)
    noise_re = re.compile(r"^(oceanofpdf\.com|www\.\S+|https?://\S+|pagina\s+\d+|page\s+\d+)$", re.IGNORECASE)
    for start in range(0, len(doc), pages_per_ch):
        end = min(start + pages_per_ch, len(doc))
        paras = []
        for pno in range(start, end):
            if pno in ocr_cache and not doc[pno].get_text("text").strip():
                paras.extend(ocr_cache[pno])
                continue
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
        info = {"mode": "pdf", "url": url, "ocr_available": RapidOCR is not None}
        try:
            d = fitz.open(str(filepath))
            info["scanned"] = len(d) > 0 and len(pdf_scanned_pages(d)) > 0
        except Exception:
            info["scanned"] = False
        return info
    return {"mode": "unsupported"}

# ---------- OCR (rapidocr-onnxruntime, background thread) ----------
def _lines_to_paragraphs(result):
    items = []
    for box, text, *_ in result or []:
        ys = [p[1] for p in box]
        items.append((min(ys), max(ys) - min(ys), min(p[0] for p in box), str(text).strip()))
    items.sort(key=lambda t: (round(t[0] / 8), t[2]))
    paras, cur, last_bottom, last_h = [], [], None, 0
    for top, h, _x, text in items:
        if not text: continue
        if cur and last_bottom is not None and top - last_bottom > max(last_h, h) * 0.8:
            paras.append(" ".join(cur)); cur = []
        cur.append(text); last_bottom, last_h = top + h, h
    if cur: paras.append(" ".join(cur))
    return [re.sub(r"-\s+(?=[a-zăâîșț])", "", p).strip() for p in paras if p.strip()]

def _ocr_worker(pdf_path: Path, key: str, job: dict):
    global _OCR_ENGINE
    try:
        import numpy as np
        if _OCR_ENGINE is None: _OCR_ENGINE = RapidOCR()
        doc = fitz.open(str(pdf_path))
        with get_db() as conn:
            conn.execute(OCR_SCHEMA)
            done_pages = {r["page"] for r in conn.execute("SELECT page FROM ocr_pages WHERE path = ?", (key,)).fetchall()}
        todo = [i for i in pdf_scanned_pages(doc) if i not in done_pages]
        job["total"] = len(todo) + len(done_pages & set(pdf_scanned_pages(doc)))
        job["done"] = job["total"] - len(todo)
        for pno in todo:
            pix = doc[pno].get_pixmap(matrix=fitz.Matrix(2, 2), colorspace=fitz.csRGB, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
            result, _ = _OCR_ENGINE(img)
            paras = _lines_to_paragraphs(result)
            with get_db() as conn:
                conn.execute("INSERT OR REPLACE INTO ocr_pages(path, page, text) VALUES (?,?,?)", (key, pno, json.dumps(paras, ensure_ascii=False)))
            job["done"] += 1
        job["state"] = "done"
    except Exception as e:
        job["state"] = "error"; job["error"] = str(e)

def _book_pdf_path(bid: int):
    with get_db() as conn:
        row = conn.execute("SELECT formats FROM books WHERE id = ?", (bid,)).fetchone()
    if not row: return None
    for fmt in json.loads(row["formats"]):
        if fmt["ext"] == "PDF" and (BASE_DIR / fmt["path"]).exists():
            return BASE_DIR / fmt["path"]
    return None

@app.route("/api/books/<int:bid>/ocr", methods=["GET", "POST"])
def api_ocr(bid):
    pdf = _book_pdf_path(bid)
    if not pdf: return jsonify({"error": "Cartea nu are PDF"}), 404
    key = ocr_key(pdf)
    with OCR_LOCK:
        job = OCR_JOBS.get(key)
        if request.method == "GET":
            return jsonify(job or {"state": "idle", "available": RapidOCR is not None})
        if RapidOCR is None:
            return jsonify({"error": "rapidocr-onnxruntime nu este instalat (pip install rapidocr-onnxruntime)"}), 501
        if job and job["state"] == "running":
            return jsonify(job)
        job = OCR_JOBS[key] = {"state": "running", "done": 0, "total": 0, "error": ""}
        threading.Thread(target=_ocr_worker, args=(pdf, key, job), daemon=True).start()
    return jsonify(job), 202

# ---------- Full-Text Search (SQLite FTS5, indexare în fundal) ----------
FTS_JOB = {"state": "idle", "done": 0, "total": 0, "errors": 0, "current": ""}
FTS_LOCK = threading.Lock()

def fts_remove(conn, bid: int):
    conn.execute("DELETE FROM books_fts WHERE book_id = ?", (bid,))
    conn.execute("DELETE FROM fts_indexed WHERE book_id = ?", (bid,))

def _fts_book_chapters(formats_json: str):
    formats = json.loads(formats_json or "[]")
    prio = {"EPUB": 1, "MOBI": 2, "DOCX": 3, "PDF": 4}
    formats.sort(key=lambda x: prio.get(x["ext"], 99))
    for fmt in formats:
        fp = BASE_DIR / fmt["path"]
        if fp.exists():
            data = parse_book_for_reader(fp)
            return data.get("chapters") or [] if data.get("mode") == "text" else []
    return None  # niciun fișier pe disc

def _fts_worker():
    try:
        with get_db() as conn:
            todo = conn.execute("SELECT id, title, formats FROM books WHERE id NOT IN (SELECT book_id FROM fts_indexed) ORDER BY id").fetchall()
        FTS_JOB["total"], FTS_JOB["done"], FTS_JOB["errors"] = len(todo), 0, 0
        for r in todo:
            FTS_JOB["current"] = r["title"]
            try:
                chapters = _fts_book_chapters(r["formats"])
                if chapters is not None:
                    with get_db() as conn:
                        conn.execute("DELETE FROM books_fts WHERE book_id = ?", (r["id"],))
                        conn.executemany("INSERT INTO books_fts(book_id, chapter_index, chapter_title, content) VALUES (?,?,?,?)",
                                         [(r["id"], i, c["title"], "\n".join(c["paragraphs"])) for i, c in enumerate(chapters)])
                        conn.execute("INSERT OR REPLACE INTO fts_indexed(book_id) VALUES (?)", (r["id"],))
                else:
                    FTS_JOB["errors"] += 1
            except Exception:
                FTS_JOB["errors"] += 1
            FTS_JOB["done"] += 1
        FTS_JOB["state"] = "done"
    except Exception as e:
        FTS_JOB["state"] = "error"; FTS_JOB["error"] = str(e)
    FTS_JOB["current"] = ""

@app.route("/api/fts/index", methods=["POST"])
def api_fts_index():
    with FTS_LOCK:
        if FTS_JOB["state"] == "running":
            return jsonify(FTS_JOB)
        FTS_JOB.update({"state": "running", "done": 0, "total": 0, "errors": 0, "current": ""})
        threading.Thread(target=_fts_worker, daemon=True).start()
    return jsonify(FTS_JOB), 202

@app.route("/api/fts/status")
def api_fts_status():
    with get_db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        indexed = conn.execute("SELECT COUNT(*) FROM fts_indexed WHERE book_id IN (SELECT id FROM books)").fetchone()[0]
    return jsonify({**FTS_JOB, "books_total": total, "books_indexed": indexed, "pending": total - indexed})

@app.route("/api/fts/search")
def api_fts_search():
    q = (request.args.get("q") or "").strip()
    limit = max(1, min(100, request.args.get("limit", 40, type=int)))
    tokens = re.findall(r"\w+", q, flags=re.UNICODE)
    if not tokens: return jsonify([])
    match = " ".join(f'"{t}"' for t in tokens[:-1]) + (" " if len(tokens) > 1 else "") + f'"{tokens[-1]}"*'
    try:
        with get_db() as conn:
            rows = conn.execute("""SELECT f.book_id, f.chapter_index, f.chapter_title, b.title, b.author,
                                          snippet(books_fts, 3, char(2), char(3), '…', 24) AS snippet
                                   FROM books_fts f JOIN books b ON b.id = f.book_id
                                   WHERE books_fts MATCH ? ORDER BY bm25(books_fts) LIMIT ?""", (match, limit)).fetchall()
    except sqlite3.OperationalError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify([dict(r) for r in rows])

# ---------- TTS (edge-tts, cache pe disc) ----------
def cleanup_tts_cache():
    if not TTS_CACHE_DIR.exists(): return
    now = time.time()
    for f in TTS_CACHE_DIR.glob("*.mp3"):
        try:
            if now - f.stat().st_mtime > TTS_MAX_AGE: f.unlink()
        except OSError: pass

@app.route("/api/tts/status")
def api_tts_status():
    return jsonify({"available": edge_tts is not None, "voices": TTS_VOICES, "ocr": RapidOCR is not None})

@app.route("/api/tts", methods=["POST"])
def api_tts():
    if edge_tts is None:
        return jsonify({"error": "edge-tts nu este instalat"}), 501
    data = request.get_json(silent=True) or {}
    text = " ".join(str(data.get("text", "")).split())[:5000]
    voice = str(data.get("voice", "ro-RO-EmilNeural"))
    if not text: return jsonify({"error": "text gol"}), 400
    if not TTS_VOICE_RE.match(voice): return jsonify({"error": "voce invalida"}), 400
    TTS_CACHE_DIR.mkdir(exist_ok=True)
    cleanup_tts_cache()
    out = TTS_CACHE_DIR / (hashlib.md5((voice + "|" + text).encode("utf-8")).hexdigest() + ".mp3")
    if not out.exists():
        tmp = out.with_suffix(".part")
        try:
            asyncio.run(edge_tts.Communicate(text, voice).save(str(tmp)))
            if not tmp.exists() or tmp.stat().st_size == 0: raise RuntimeError("audio gol")
            os.replace(tmp, out)
        except Exception as e:
            try: tmp.unlink()
            except OSError: pass
            return jsonify({"error": f"TTS indisponibil: {e}"}), 503
    return send_file(str(out), mimetype="audio/mpeg")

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
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM books ORDER BY title COLLATE NOCASE ASC").fetchall()
        cmap = {}
        for bc in conn.execute("SELECT book_id, collection_id FROM book_collections").fetchall():
            cmap.setdefault(bc["book_id"], []).append(bc["collection_id"])
    return jsonify([{**dict(r), "formats": json.loads(r["formats"]), "collections": cmap.get(r["id"], [])} for r in rows])

@app.route("/api/collections", methods=["GET", "POST"])
def api_collections():
    with get_db() as conn:
        if request.method == "POST":
            d = request.get_json(silent=True) or {}
            name = (d.get("name") or "").strip()[:60]
            if not name: return jsonify({"error": "Name required"}), 400
            try:
                cur = conn.execute("INSERT INTO collections (name, icon) VALUES (?, ?)", (name, (d.get("icon") or "📚").strip()[:8]))
            except sqlite3.IntegrityError:
                return jsonify({"error": "Collection already exists"}), 409
            return jsonify({"status": "ok", "id": cur.lastrowid})
        rows = conn.execute("""SELECT c.id, c.name, c.icon, c.created_at, COUNT(bc.book_id) AS count
                               FROM collections c LEFT JOIN book_collections bc ON bc.collection_id = c.id
                               GROUP BY c.id ORDER BY c.name COLLATE NOCASE""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/collections/<int:cid>", methods=["DELETE"])
def api_delete_collection(cid):
    with get_db() as conn:
        conn.execute("DELETE FROM book_collections WHERE collection_id = ?", (cid,))
        conn.execute("DELETE FROM collections WHERE id = ?", (cid,))
    return jsonify({"status": "ok"})

@app.route("/api/collections/<int:cid>/books/<int:bid>", methods=["POST", "DELETE"])
def api_collection_book(cid, bid):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM collections WHERE id = ?", (cid,)).fetchone() or \
           not conn.execute("SELECT 1 FROM books WHERE id = ?", (bid,)).fetchone():
            return jsonify({"error": "Not found"}), 404
        if request.method == "POST":
            conn.execute("INSERT OR IGNORE INTO book_collections (book_id, collection_id) VALUES (?, ?)", (bid, cid))
        else:
            conn.execute("DELETE FROM book_collections WHERE book_id = ? AND collection_id = ?", (bid, cid))
    return jsonify({"status": "ok"})

@app.route("/api/reading-session", methods=["POST"])
def api_reading_session():
    d = request.get_json(silent=True) or {}
    try:
        dur = max(0, min(6 * 3600, int(d.get("duration_seconds", 0))))
        pages = max(0, int(d.get("pages_read", 0)))
        bid = int(d["book_id"]) if d.get("book_id") else None
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid"}), 400
    if dur < 5: return jsonify({"status": "ignored"})
    with get_db() as conn:
        conn.execute("INSERT INTO reading_sessions (book_id, duration_seconds, pages_read) VALUES (?, ?, ?)", (bid, dur, pages))
    return jsonify({"status": "ok"})

@app.route("/api/stats", methods=["GET", "POST"])
def api_stats():
    from datetime import date, timedelta
    with get_db() as conn:
        if request.method == "POST":
            try: goal = max(1, min(1000, int((request.get_json(silent=True) or {}).get("yearly_goal"))))
            except (TypeError, ValueError): return jsonify({"error": "Invalid goal"}), 400
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('yearly_goal', ?)", (str(goal),))
        today = date.today()
        week_start = today - timedelta(days=today.weekday())
        def total(since):
            return conn.execute("SELECT COALESCE(SUM(duration_seconds),0) FROM reading_sessions WHERE session_date >= ?", (since.isoformat(),)).fetchone()[0]
        days = {r[0] for r in conn.execute("SELECT DISTINCT session_date FROM reading_sessions WHERE duration_seconds > 0").fetchall()}
        cur = today if today.isoformat() in days else today - timedelta(days=1)
        streak = 0
        while cur.isoformat() in days:
            streak += 1; cur -= timedelta(days=1)
        row = conn.execute("SELECT value FROM settings WHERE key='yearly_goal'").fetchone()
        goal = int(row[0]) if row else 24
        finished = conn.execute("SELECT COUNT(*) FROM books WHERE status='Finished' AND finished_at LIKE ?", (f"{today.year}%",)).fetchone()[0]
    return jsonify({"today_seconds": total(today), "week_seconds": total(week_start), "streak": streak,
                    "yearly_goal": goal, "finished_this_year": finished})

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
        if new_status == "Finished":
            conn.execute("UPDATE books SET finished_at = date('now','localtime') WHERE id = ? AND finished_at IS NULL", (bid,))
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
                fts_remove(conn, r["id"])
                conn.execute("DELETE FROM book_collections WHERE book_id = ?", (r["id"],))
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
                conn.execute("UPDATE bookmarks SET book_id = ? WHERE book_id = ?", (master["id"], dup["id"]))
                conn.execute("UPDATE OR IGNORE book_collections SET book_id = ? WHERE book_id = ?", (master["id"], dup["id"]))
                conn.execute("DELETE FROM book_collections WHERE book_id = ?", (dup["id"],))
                conn.execute("UPDATE reading_sessions SET book_id = ? WHERE book_id = ?", (master["id"], dup["id"]))
                fts_remove(conn, dup["id"])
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
        conn.execute("UPDATE books SET title=?, author=?, genre=?, status=?, rating=?, notes=?, cover=?, synopsis=?, publisher=?, published_year=?, series=? WHERE id=?",
                     (request.form.get("title", row["title"]), request.form.get("author", row["author"]),
                      request.form.get("genre", row["genre"]), request.form.get("status", row["status"]),
                      int(request.form.get("rating", row["rating"])), request.form.get("notes", row["notes"]), cpath,
                      request.form.get("synopsis", row["synopsis"]), request.form.get("publisher", row["publisher"]),
                      request.form.get("published_year", row["published_year"]), request.form.get("series", row["series"]), bid))
        if request.form.get("status", row["status"]) == "Finished":
            conn.execute("UPDATE books SET finished_at = date('now','localtime') WHERE id = ? AND finished_at IS NULL", (bid,))
    return jsonify({"status": "ok"})

class NetworkError(Exception):
    pass

def http_get(url: str, as_json: bool = True, timeout: int = 8):
    req = urllib.request.Request(url, headers={"User-Agent": "BookVault/3.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError:
        return None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        raise NetworkError(str(e))
    if not as_json: return data
    try: return json.loads(data.decode("utf-8", errors="ignore"))
    except ValueError: return None

def _strip_desc(d):
    if isinstance(d, dict): d = d.get("value", "")
    d = re.sub(r"<[^>]+>", " ", html.unescape(str(d or "")))
    return " ".join(d.split())[:3000]

def fetch_openlibrary(title: str, author: str):
    q = {"title": title, "limit": "5", "fields": "key,title,author_name,first_publish_year,publisher,cover_i"}
    if author and author != "Unknown Author": q["author"] = author
    data = http_get("https://openlibrary.org/search.json?" + urlencode(q))
    docs = (data or {}).get("docs") or []
    if not docs: return None
    doc = next((d for d in docs if d.get("cover_i")), docs[0])
    res = {"year": str(doc.get("first_publish_year") or ""), "publisher": (doc.get("publisher") or [""])[0],
           "synopsis": "", "series": "", "cover_url": f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg?default=false" if doc.get("cover_i") else ""}
    wkey = doc.get("key", "")
    if wkey.startswith("/works/"):
        work = http_get(f"https://openlibrary.org{wkey}.json")
        if work: res["synopsis"] = _strip_desc(work.get("description"))
        eds = http_get(f"https://openlibrary.org{wkey}/editions.json?limit=15")
        for e in ((eds or {}).get("entries") or []):
            if not res["series"] and e.get("series"):
                s = e["series"]; res["series"] = (s[0] if isinstance(s, list) else str(s))[:120]
            if not res["publisher"] and e.get("publishers"): res["publisher"] = e["publishers"][0]
    return res

def fetch_google_books(title: str, author: str):
    qs = f'intitle:"{title}"' + (f'+inauthor:"{author}"' if author and author != "Unknown Author" else "")
    data = http_get("https://www.googleapis.com/books/v1/volumes?" + urlencode({"q": qs, "maxResults": "5"}, safe=':+"'))
    items = (data or {}).get("items") or []
    if not items: return None
    vi = next((i["volumeInfo"] for i in items if i.get("volumeInfo", {}).get("description")), items[0].get("volumeInfo", {}))
    img = vi.get("imageLinks") or {}
    cu = img.get("extraLarge") or img.get("large") or img.get("medium") or img.get("thumbnail") or ""
    if cu: cu = cu.replace("http://", "https://").replace("&edge=curl", "") + ("&zoom=3" if "zoom=" not in cu else "")
    series = ""
    if isinstance(vi.get("seriesInfo"), dict): series = str(vi["seriesInfo"].get("bookDisplayNumber") or "")
    return {"year": (vi.get("publishedDate") or "")[:4], "publisher": vi.get("publisher", ""),
            "synopsis": _strip_desc(vi.get("description")), "series": series, "cover_url": cu}

def download_hd_cover(url: str, out_path: Path) -> bool:
    try:
        raw = http_get(url, as_json=False)
    except NetworkError:
        return False
    if not raw: return False
    try:
        img = Image.open(io.BytesIO(raw)); img.load()
    except Exception:
        return False
    if img.width < 250 or img.height < 350: return False
    img.convert("RGB").save(out_path, "JPEG", quality=90)
    return True

@app.route("/api/books/<int:bid>/autofill", methods=["POST"])
def api_autofill(bid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
    if not row: return jsonify({"error": "Not found"}), 404
    d = request.get_json(silent=True) or {}
    title = (d.get("title") or row["title"] or "").strip()
    author = (d.get("author") or row["author"] or "").strip()
    results, net_fail = [], 0
    for fn in (fetch_openlibrary, fetch_google_books):
        try:
            r = fn(title, author)
            if r: results.append(r)
        except NetworkError:
            net_fail += 1
        if results and all(results[0].get(k) for k in ("synopsis", "year", "publisher", "cover_url")): break
    if not results:
        if net_fail:
            return jsonify({"status": "offline", "error": "Nu există conexiune la internet (sau serviciile nu răspund)."}), 503
        return jsonify({"status": "not_found", "error": "No results found pentru această carte."}), 404
    merged = {k: next((r[k] for r in results if r.get(k)), "") for k in ("synopsis", "year", "publisher", "series")}
    cover = row["cover"]
    new_cover = False
    for r in results:
        if r.get("cover_url"):
            cname = f"hd_{bid}_{md5_short(r['cover_url'], 6)}.jpg"
            if download_hd_cover(r["cover_url"], COVERS_DIR / cname):
                cover, new_cover = f"covers/{cname}", True
                break
    with get_db() as conn:
        conn.execute("UPDATE books SET synopsis=?, published_year=?, publisher=?, series=?, cover=? WHERE id=?",
                     (merged["synopsis"] or row["synopsis"] or "", merged["year"] or row["published_year"] or "",
                      merged["publisher"] or row["publisher"] or "", merged["series"] or row["series"] or "", cover, bid))
    return jsonify({"status": "ok", "synopsis": merged["synopsis"] or row["synopsis"] or "",
                    "published_year": merged["year"] or row["published_year"] or "",
                    "publisher": merged["publisher"] or row["publisher"] or "",
                    "series": merged["series"] or row["series"] or "", "cover": cover, "cover_updated": new_cover})

@app.route("/api/books/<int:bid>", methods=["DELETE"])
def api_delete(bid):
    with get_db() as conn:
        conn.execute("DELETE FROM book_collections WHERE book_id = ?", (bid,))
        conn.execute("DELETE FROM bookmarks WHERE book_id = ?", (bid,))
        fts_remove(conn, bid)
        conn.execute("DELETE FROM books WHERE id = ?", (bid,))
    return jsonify({"status": "ok"})

@app.route("/api/highlights",methods=["GET", "POST"])
def api_highlights():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        q = (d.get("quote") or "").strip()
        if not q or not d.get("book_id"): return jsonify({"error": "Invalid"}), 400
        color = d.get("color") if d.get("color") in HL_COLORS else "yellow"
        with get_db() as conn:
            conn.execute("INSERT INTO highlights (book_id, quote, note, color) VALUES (?, ?, ?, ?)",
                         (int(d["book_id"]), q, (d.get("note") or "").strip(), color))
        return jsonify({"status": "ok"})
    bid = request.args.get("book_id")
    with get_db() as conn:
        if bid:
            rows = conn.execute("SELECT * FROM highlights WHERE book_id = ? ORDER BY id DESC", (int(bid),)).fetchall()
        else:
            rows = conn.execute("""SELECT h.*, b.title, b.author FROM highlights h
                                   JOIN books b ON h.book_id = b.id ORDER BY h.id DESC""").fetchall()
    return jsonify([dict(r) for r in rows])

HL_COLORS = {"yellow", "green", "pink"}

@app.route("/api/bookmarks", methods=["GET", "POST"])
def api_bookmarks():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        try:
            bid = int(d["book_id"]); ch = max(0, int(d.get("chapter_index", 0)))
            pos = min(1.0, max(0.0, float(d.get("scroll_position", 0))))
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Invalid"}), 400
        label = (d.get("label") or "").strip()[:80] or f"Chapter {ch + 1}"
        with get_db() as conn:
            if not conn.execute("SELECT 1 FROM books WHERE id = ?", (bid,)).fetchone():
                return jsonify({"error": "Not found"}), 404
            cur = conn.execute("INSERT INTO bookmarks (book_id, chapter_index, scroll_position, label) VALUES (?, ?, ?, ?)",
                               (bid, ch, pos, label))
        return jsonify({"status": "ok", "id": cur.lastrowid})
    bid = request.args.get("book_id", type=int)
    if bid is None: return jsonify({"error": "book_id required"}), 400
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM bookmarks WHERE book_id = ? ORDER BY chapter_index, scroll_position", (bid,)).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/bookmarks/<int:mid>", methods=["DELETE"])
def api_delete_bookmark(mid):
    with get_db() as conn:
        conn.execute("DELETE FROM bookmarks WHERE id = ?", (mid,))
    return jsonify({"status": "ok"})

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

# ---------- Etapa 6: Send to Kindle / Email (smtplib) ----------
import smtplib, ssl, zipfile, tempfile, mimetypes
from email.message import EmailMessage

SMTP_KEYS = ("smtp_host", "smtp_port", "smtp_user", "smtp_pass", "kindle_email")
EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]{2,}$")
MAX_ATTACH = 25 * 1024 * 1024

def get_smtp_settings() -> dict:
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key IN (%s)" % ",".join("?" * len(SMTP_KEYS)), SMTP_KEYS).fetchall()
    cfg = {k: "" for k in SMTP_KEYS}
    cfg.update({r["key"]: r["value"] or "" for r in rows})
    return cfg

@app.route("/api/settings/smtp", methods=["GET", "POST"])
def api_settings_smtp():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        host = str(d.get("smtp_host", "")).strip()
        port = str(d.get("smtp_port", "")).strip() or "587"
        user = str(d.get("smtp_user", "")).strip()
        kindle = str(d.get("kindle_email", "")).strip()
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            return jsonify({"error": "Portul SMTP trebuie să fie un număr între 1 și 65535."}), 400
        if kindle and not EMAIL_RE.match(kindle):
            return jsonify({"error": "Adresa Kindle / email destinație nu este validă."}), 400
        if user and "@" in user and not EMAIL_RE.match(user):
            return jsonify({"error": "Utilizatorul SMTP (email expeditor) nu este valid."}), 400
        vals = {"smtp_host": host, "smtp_port": port, "smtp_user": user, "kindle_email": kindle}
        pw = d.get("smtp_pass")
        if pw:  # parolă goală = păstrează parola existentă
            vals["smtp_pass"] = str(pw)
        with get_db() as conn:
            for k, v in vals.items():
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        return jsonify({"status": "ok"})
    cfg = get_smtp_settings()
    pw = cfg.pop("smtp_pass")
    cfg["has_pass"] = bool(pw)   # parola nu este niciodată returnată
    return jsonify(cfg)

@app.route("/api/books/<int:bid>/send-email", methods=["POST"])
def api_send_email(bid):
    d = request.get_json(silent=True) or {}
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
    if not row: return jsonify({"error": "Cartea nu există."}), 404
    cfg = get_smtp_settings()
    to = str(d.get("to") or cfg["kindle_email"]).strip()
    if not to: return jsonify({"error": "Nu ai setat adresa Kindle / email destinație (setări SMTP)."}), 400
    if not EMAIL_RE.match(to): return jsonify({"error": f"Adresa de destinație „{to}” nu este validă."}), 400
    if not cfg["smtp_host"]: return jsonify({"error": "Serverul SMTP nu este configurat (setări ✉️ Email)."}), 400
    port = int(cfg["smtp_port"]) if cfg["smtp_port"].isdigit() else 587
    sender = cfg["smtp_user"] if EMAIL_RE.match(cfg["smtp_user"] or "") else to
    formats = json.loads(row["formats"])
    prio = {"EPUB": 1, "PDF": 2, "MOBI": 3, "DOCX": 4}
    want = str(d.get("format") or "").upper()
    formats = [f for f in formats if (BASE_DIR / f["path"]).exists() and (not want or f["ext"] == want) and f["ext"] in prio]
    formats.sort(key=lambda f: prio[f["ext"]])
    if not formats:
        return jsonify({"error": "Cartea nu are un fișier EPUB/PDF/MOBI pe disc" + (f" în formatul {want}." if want else ".")}), 404
    fp = BASE_DIR / formats[0]["path"]
    size = fp.stat().st_size
    if size > MAX_ATTACH:
        return jsonify({"error": f"Fișierul are {size // (1024 * 1024)} MB; limita pentru atașament este 25 MB."}), 413
    msg = EmailMessage()
    msg["Subject"] = row["title"]
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(f"{row['title']} — {row['author']}\nTrimis din BookVault.")
    ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
    maintype, _, subtype = ctype.partition("/")
    safe_name = sanitize_filename(f"{row['title']}{fp.suffix}") if row["title"] else fp.name
    msg.add_attachment(fp.read_bytes(), maintype=maintype, subtype=subtype or "octet-stream", filename=safe_name)
    try:
        if port == 465:
            srv = smtplib.SMTP_SSL(cfg["smtp_host"], port, timeout=30, context=ssl.create_default_context())
        else:
            srv = smtplib.SMTP(cfg["smtp_host"], port, timeout=30)
        with srv:
            srv.ehlo()
            if port != 465 and srv.has_extn("starttls"):
                srv.starttls(context=ssl.create_default_context()); srv.ehlo()
            if cfg["smtp_user"] and cfg["smtp_pass"]:
                srv.login(cfg["smtp_user"], cfg["smtp_pass"])
            srv.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        return jsonify({"error": "Autentificare SMTP eșuată (utilizator/parolă greșite). Pentru Gmail folosește o „parolă de aplicație”."}), 502
    except smtplib.SMTPRecipientsRefused:
        return jsonify({"error": "Adresa destinatarului a fost refuzată de server."}), 502
    except smtplib.SMTPException as e:
        return jsonify({"error": f"Eroare SMTP: {e}"}), 502
    except (socket.timeout, TimeoutError):
        return jsonify({"error": "Serverul SMTP nu răspunde (timeout). Verifică host-ul și portul."}), 504
    except (socket.gaierror, ConnectionError, OSError, ssl.SSLError) as e:
        return jsonify({"error": f"Nu m-am putut conecta la serverul SMTP: {e}"}), 502
    return jsonify({"status": "ok", "sent_to": to, "format": formats[0]["ext"], "file": safe_name})

# ---------- Etapa 7: Backup .zip, rețea locală ----------
def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        try: return socket.gethostbyname(socket.gethostname())
        except OSError: return "127.0.0.1"
    finally:
        s.close()

def get_port() -> int:
    try:
        p = int(os.environ.get("BOOKVAULT_PORT", "5050"))
        if 1 <= p <= 65535: return p
    except ValueError:
        pass
    return 5050

@app.route("/api/network-info")
def api_network_info():
    ip, port = get_local_ip(), get_port()
    return jsonify({"ip": ip, "port": port, "local_url": f"http://127.0.0.1:{port}", "lan_url": f"http://{ip}:{port}"})

@app.route("/api/backup/export")
def api_backup_export():
    tmpdir = Path(tempfile.mkdtemp(prefix="bv_export_"))
    try:
        dbcopy = tmpdir / "library.db"
        src = sqlite3.connect(DB_PATH); dst = sqlite3.connect(dbcopy)
        try: src.backup(dst)
        finally: dst.close(); src.close()
        zpath = tmpdir / "bookvault_backup.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(dbcopy, "library.db")
            for f in COVERS_DIR.glob("*"):
                if f.is_file() and not f.name.startswith("tmp_"):
                    z.write(f, f"covers/{f.name}")
        data = zpath.read_bytes()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    name = f"bookvault_backup_{time.strftime('%Y%m%d_%H%M%S')}.zip"
    return Response(data, mimetype="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

@app.route("/api/backup/import", methods=["POST"])
def api_backup_import():
    f = request.files.get("file") or request.files.get("backup")
    if not f or not f.filename: return jsonify({"error": "Nu ai selectat nicio arhivă .zip."}), 400
    tmpdir = Path(tempfile.mkdtemp(prefix="bv_import_"))
    try:
        zp = tmpdir / "in.zip"; f.save(zp)
        try:
            z = zipfile.ZipFile(zp)
        except zipfile.BadZipFile:
            return jsonify({"error": "Fișierul nu este o arhivă .zip validă."}), 400
        with z:
            names = z.namelist()
            if "library.db" not in names:
                return jsonify({"error": "Arhiva nu conține library.db — nu este un backup BookVault."}), 400
            newdb = tmpdir / "library.db"
            with z.open("library.db") as s, open(newdb, "wb") as o: shutil.copyfileobj(s, o)
            try:
                c = sqlite3.connect(newdb)
                ok = c.execute("SELECT name FROM sqlite_master WHERE name='books'").fetchone()
                c.close()
            except sqlite3.DatabaseError:
                ok = None
            if not ok: return jsonify({"error": "library.db din arhivă este invalid (lipsește tabelul books)."}), 400
            cover_members = []
            for n in names:
                parts = n.replace("\\", "/").split("/")
                if len(parts) == 2 and parts[0] == "covers" and parts[1] and parts[1] not in (".", "..") and not n.endswith("/"):
                    cover_members.append((n, parts[1]))
            safety = None
            if DB_PATH.exists():
                safety = DB_PATH.with_name(f"library.db.bak_{time.strftime('%Y%m%d_%H%M%S')}")
                shutil.copy2(DB_PATH, safety)
            # backup API: suprascrie conținutul bazei active fără a înlocui fișierul (merge și pe Windows cu conexiuni deschise)
            src_c, dst_c = sqlite3.connect(newdb), sqlite3.connect(DB_PATH)
            try: src_c.backup(dst_c)
            finally: src_c.close(); dst_c.close()
            COVERS_DIR.mkdir(exist_ok=True)
            for n, base in cover_members:
                with z.open(n) as s, open(COVERS_DIR / base, "wb") as o: shutil.copyfileobj(s, o)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    init_db()
    return jsonify({"status": "ok", "covers_restored": len(cover_members), "safety_backup": safety.name if safety else None})

if __name__ == "__main__":
    init_db()
    with get_db() as conn:
        known_paths = {f["path"] for r in conn.execute("SELECT formats FROM books").fetchall() for f in json.loads(r["formats"])}
    for p in BOOKS_DIR.rglob("*"):
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
            if p.relative_to(BASE_DIR).as_posix() not in known_paths:
                index_file(p)
    ip, port = get_local_ip(), get_port()
    print(f"\n BookVault V3 running at: http://127.0.0.1:{port}  |  Phone/Tablet (same Wi-Fi): http://{ip}:{port}\n")
    app.run(host="0.0.0.0", port=port, debug=False)


