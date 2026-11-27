import os, re, json, shutil, sqlite3, unicodedata
from pathlib import Path
from flask import Flask, request, jsonify, send_from_directory, render_template
from PIL import Image, ImageDraw, ImageFont
import fitz, ebooklib, mobi
from ebooklib import epub
from docx import Document

app = Flask(__name__)
BASE_DIR = Path(__file__).resolve().parent
BOOKS_DIR = BASE_DIR / "books"
COVERS_DIR = BASE_DIR / "covers"
DB_PATH = BASE_DIR / "library.db"
SUPPORTED_EXTS = {".pdf", ".epub", ".mobi", ".docx"}

BOOKS_DIR.mkdir(exist_ok=True)
COVERS_DIR.mkdir(exist_ok=True)

GENRE_RULES = {
    "Horror & Gothic": ["dracula", "vampire", "frankenstein", "horror", "ghost", "strigoi", "groaza", "gothic"],
    "Adventure": ["monte cristo", "cavaler", "mystere", "musketeers", "adventure", "aventur", "island", "treasure", "calator"],
    "Memoirs & Biography": ["amintiri", "copilarie", "memorii", "memoir", "biography", "biografi", "jurnal", "diary"],
    "Romance & Drama": ["amor", "dragoste", "iubire", "romance", "pride", "prejudice", "emma", "passion"],
    "Poetry": ["poezii", "poeme", "versuri", "luceafar", "poetry", "poems", "sonnets"],
    "Sci-Fi & Fantasy": ["dune", "space", "robot", "galaxy", "magic", "wizard", "dragon", "fantasy", "science fiction"],
    "History & Philosophy": ["istorie", "history", "war", "razboi", "filozof", "philosophy", "empire", "imperiu"],
    "Tech & Science": ["python", "programming", "code", "software", "data", "science", "fizica", "matematica"]
}

def guess_genre(text_blob: str, fallback: str = "General") -> str:
    if fallback and fallback != "General":
        return fallback
    low = unicodedata.normalize("NFKD", text_blob).encode("ascii", "ignore").decode("ascii").lower()
    for genre, keywords in GENRE_RULES.items():
        if any(kw in low for kw in keywords):
            return genre
    return "Classic Fiction" if any(w in low for w in ["roman", "novel", "povest", "story", "tales"]) else "General"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            norm_key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            author TEXT DEFAULT 'Unknown Author',
            genre TEXT DEFAULT 'General',
            cover TEXT,
            formats TEXT DEFAULT '[]',
            status TEXT DEFAULT 'Unread',
            rating INTEGER DEFAULT 0,
            notes TEXT DEFAULT ''
        )""")

def normalize_title(title: str, author: str = "") -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    a = unicodedata.normalize("NFKD", author).encode("ascii", "ignore").decode("ascii").lower()
    if a and a != "unknown author":
        t = t.replace(a, " ")
    t = re.sub(r"\b(v\.?\s*\d+(\.\d+)*|ver\.?\s*\d+|draft|final|rev\.?\s*\d*|copy|copie|pdf|epub|mobi|docx|retail|ed|editura)\b", " ", t)
    return " ".join(re.sub(r"[^a-zA-Z0-9\s]", " ", t).split())
def clean_filename_info(filename: str):
    raw_stem = Path(filename).stem
    stem = re.sub(r"[_\-]+", " ", raw_stem)
    stem = " ".join(re.sub(r"\b(v\.?\s*\d+(\.\d+)*|ver\.?\s*\d+|draft|final|rev\.?\s*\d*|copy|copie|pdf|epub|mobi|docx|retail)\b", "", stem, flags=re.IGNORECASE).split()).strip()
    if " - " in raw_stem:
        parts = [p.strip() for p in raw_stem.split(" - ", 1)]
        return parts[1], parts[0]
    return stem, "Unknown Author"

def generate_placeholder_cover(title: str, author: str, out_path: Path):
    w, h = 400, 600
    colors = [(30, 41, 59), (37, 99, 235), (5, 150, 105), (124, 58, 237), (190, 18, 60)]
    img = Image.new("RGB", (w, h), color=colors[sum(ord(c) for c in title) % len(colors)])
    draw = ImageDraw.Draw(img)
    draw.rectangle([22, 22, w - 22, h - 22], outline=(240, 240, 240), width=2)
    try:
        ft = ImageFont.truetype("arialbd.ttf", 28)
        fa = ImageFont.truetype("arial.ttf", 20)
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
            if meta.get("title") and len(meta["title"].strip()) > 2: title = meta["title"].strip()
            if meta.get("author") and len(meta["author"].strip()) > 1: author = meta["author"].strip()
            extra_text += " " + (meta.get("subject") or "") + " " + "".join(p.get_text() for p in doc[:2])[:1500]
            if len(doc) > 0:
                doc[0].get_pixmap(matrix=fitz.Matrix(1.2, 1.2)).save(str(temp_cover))
                has_cover = True
        elif ext == ".epub":
            book = epub.read_epub(str(filepath))
            tm = book.get_metadata("DC", "title")
            am = book.get_metadata("DC", "creator")
            sm = book.get_metadata("DC", "subject")
            if tm and tm[0] and tm[0][0]: title = str(tm[0][0]).strip()
            if am and am[0] and am[0][0]: author = str(am[0][0]).strip()
            if sm: extra_text += " " + " ".join(str(s[0]) for s in sm if s)
            for item in book.get_items():
                if (item.get_type() == ebooklib.ITEM_COVER or "cover" in item.get_name().lower()) and item.get_name().lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    temp_cover.write_bytes(item.get_content())
                    has_cover = True; break
        elif ext == ".mobi":
            td, ep = mobi.extract(str(filepath))
            try:
                if Path(ep).suffix.lower() == ".epub":
                    t, a, hc, et = extract_metadata(Path(ep), temp_cover)
                    if len(t) > 2: title = t
                    if a != "Unknown Author": author = a
                    has_cover, extra_text = hc, extra_text + " " + et
                else:
                    for imgf in Path(td).rglob("*"):
                        if imgf.suffix.lower() in {".jpg", ".jpeg", ".png"} and "cover" in imgf.name.lower():
                            shutil.copy(imgf, temp_cover); has_cover = True; break
            finally:
                shutil.rmtree(td, ignore_errors=True)
        elif ext == ".docx":
            doc = Document(str(filepath))
            props = doc.core_properties
            if props.title and len(props.title.strip()) > 2: title = props.title.strip()
            if props.author and len(props.author.strip()) > 1: author = props.author.strip()
            extra_text += " " + " ".join(p.text for p in doc.paragraphs[:15])[:1500]
    except Exception:
        pass
    return title, author, has_cover, extra_text

def index_file(filepath: Path, genre_override: str = None):
    ext = filepath.suffix.lower()
    if ext not in SUPPORTED_EXTS: return
    rel_folder = filepath.parent.relative_to(BOOKS_DIR)
    inferred = str(rel_folder).replace("\\", "/") if str(rel_folder) != "." else "General"
    temp_cover = COVERS_DIR / f"tmp_{abs(hash(str(filepath)))}.jpg"
    title, author, has_cover, extra_text = extract_metadata(filepath, temp_cover)
    genre = genre_override.strip() if (genre_override and genre_override.strip() and genre_override.strip() != "General") else guess_genre(f"{title} {extra_text}", inferred)
    norm_key = normalize_title(title, author) or normalize_title(filepath.stem)
    rel_path = filepath.relative_to(BASE_DIR).as_posix()
    fmt = ext.lstrip(".").upper()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE norm_key = ?", (norm_key,)).fetchone()
        if row is None:
            cname = f"{norm_key[:35].replace(' ', '_')}_{abs(hash(norm_key)) % 100000}.jpg"
            fcover = COVERS_DIR / cname
            if has_cover and temp_cover.exists(): shutil.move(str(temp_cover), str(fcover))
            else: generate_placeholder_cover(title, author, fcover)
            conn.execute("INSERT INTO books (norm_key, title, author, genre, cover, formats) VALUES (?, ?, ?, ?, ?, ?)",
                         (norm_key, title, author, genre, f"covers/{cname}", json.dumps([{"ext": fmt, "path": rel_path}])))
        else:
            if temp_cover.exists(): temp_cover.unlink()
            formats = [f for f in json.loads(row["formats"]) if f["ext"] != fmt]
            formats.append({"ext": fmt, "path": rel_path})
            new_author = author if (row["author"] == "Unknown Author" and author != "Unknown Author") else row["author"]
            conn.execute("UPDATE books SET formats = ?, author = ? WHERE id = ?", (json.dumps(formats), new_author, row["id"]))

@app.route("/")
def home(): return render_template("index.html")

@app.route("/covers/<path:fn>")
def serve_cover(fn): return send_from_directory(COVERS_DIR, fn)

@app.route("/books/<path:fn>")
def serve_book(fn): return send_from_directory(BOOKS_DIR, fn)

@app.route("/api/books")
def api_books():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM books ORDER BY title COLLATE NOCASE ASC").fetchall()
    return jsonify([{**dict(r), "formats": json.loads(r["formats"])} for r in rows])

@app.route("/api/upload", methods=["POST"])
def api_upload():
    genre = request.form.get("genre", "General").strip() or "General"
    safe_dir = re.sub(r'[<>:"/\\|?*]', "", genre)
    tdir = BOOKS_DIR / safe_dir if safe_dir != "General" else BOOKS_DIR
    tdir.mkdir(parents=True, exist_ok=True)
    for f in request.files.getlist("files"):
        if f.filename and Path(f.filename).suffix.lower() in SUPPORTED_EXTS:
            dest = tdir / Path(f.filename).name
            f.save(dest)
            index_file(dest, genre_override=genre)
    return jsonify({"status": "ok"})

@app.route("/api/books/<int:bid>", methods=["POST"])
def api_update(bid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
        if not row: return jsonify({"error": "Not found"}), 404
        cover_rel = row["cover"]
        cf = request.files.get("cover")
        if cf and cf.filename and Path(cf.filename).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            cname = f"custom_{bid}_{abs(hash(cf.filename)) % 10000}{Path(cf.filename).suffix.lower()}"
            cf.save(COVERS_DIR / cname)
            cover_rel = f"covers/{cname}"
        conn.execute("UPDATE books SET title=?, author=?, genre=?, status=?, rating=?, notes=?, cover=? WHERE id=?",
                     (request.form.get("title") or row["title"], request.form.get("author") or "Unknown Author",
                      request.form.get("genre") or "General", request.form.get("status", "Unread"),
                      int(request.form.get("rating", 0)), request.form.get("notes", ""), cover_rel, bid))
    return jsonify({"status": "ok"})

@app.route("/api/books/<int:bid>", methods=["DELETE"])
def api_delete(bid):
    with get_db() as conn: conn.execute("DELETE FROM books WHERE id = ?", (bid,))
    return jsonify({"status": "ok"})

if __name__ == "__main__":
    init_db()
    for r, _, fs in os.walk(BOOKS_DIR):
        for fn in sorted(fs):
            if Path(fn).suffix.lower() in SUPPORTED_EXTS: index_file(Path(r) / fn)
    app.run(debug=True, port=5000)


