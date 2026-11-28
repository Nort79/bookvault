import os, re, json, shutil, sqlite3, unicodedata, hashlib, socket, html
from pathlib import Path
from urllib.parse import quote
from flask import Flask, request, jsonify, send_from_directory, render_template, Response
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
SUPPORTED_EXTS = {".pdf", ".epub", ".mobi", ".docx"}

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

def is_author_folder(name: str) -> bool:
    clean = name.split("/")[0].strip()
    if not clean or clean.lower() in KNOWN_GENRES or any(c.isdigit() for c in clean): return False
    words = [w for w in re.split(r"[\s\.]+", clean) if w]
    return 2 <= len(words) <= 3 and all(w[0].isupper() for w in words if w.isalpha())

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
    if folder_hint and folder_hint != "General" and not is_author_folder(folder_hint): return folder_hint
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

def normalize_title(title: str, author: str = "") -> str:
    t = unicodedata.normalize("NFKD", clean_title_str(title)).encode("ascii", "ignore").decode("ascii").lower()
    a = unicodedata.normalize("NFKD", author).encode("ascii", "ignore").decode("ascii").lower()
    if a and a != "unknown author": t = t.replace(a, " ")
    return " ".join(re.sub(r"[^a-zA-Z0-9\s]", " ", t).split())

def clean_filename_info(filename: str):
    raw_stem = Path(filename).stem
    if " - " in raw_stem:
        parts = [p.strip() for p in raw_stem.split(" - ", 1)]
        return clean_title_str(parts[1]), clean_author_str(parts[0])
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
            if tm and tm[0] and tm[0][0]: title = clean_title_str(str(tm[0][0]))
            if am and am[0] and am[0][0]: author = clean_author_str(str(am[0][0]))
            if sm: extra_text += " " + " ".join(str(s[0]) for s in sm if s)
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

def index_file(filepath: Path, genre_override: str = None):
    ext = filepath.suffix.lower()
    if ext not in SUPPORTED_EXTS: return
    rel_folder = filepath.parent.relative_to(BOOKS_DIR)
    raw_folder = str(rel_folder).replace("\\", "/") if str(rel_folder) != "." else "General"
    folder_author = clean_author_str(raw_folder.split("/")[0].strip()) if is_author_folder(raw_folder) else None
    inferred = "General" if folder_author else raw_folder
    temp_cover = COVERS_DIR / f"tmp_{md5_short(str(filepath), 12)}.jpg"
    title, author, has_cover, extra_text = extract_metadata(filepath, temp_cover)
    if folder_author and folder_author != "Unknown Author" and author == "Unknown Author": author = folder_author
    genre = genre_override.strip() if (genre_override and genre_override.strip() and genre_override.strip() != "General") else guess_genre(f"{title} {extra_text}", inferred)
    norm_key = normalize_title(title, author) or normalize_title(filepath.stem)
    rel_path, fmt = filepath.relative_to(BASE_DIR).as_posix(), ext.lstrip(".").upper()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE norm_key = ?", (norm_key,)).fetchone()
        if row is None:
            cname = f"{norm_key[:35].replace(' ', '_')}_{md5_short(norm_key, 8)}.jpg"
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

def strip_html_to_paragraphs(raw_html: str):
    clean = re.sub(r"<(script|style).*?>.*?</\1>", "", raw_html, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r"</(p|div|h1|h2|h3|h4|li|br)\s*>", "\n", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<[^>]+>", " ", clean)
    text = html.unescape(clean)
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]

def parse_epub_chapters(filepath: Path):
    book = epub.read_epub(str(filepath))
    chapters = []
    spine_ids = [item[0] for item in book.spine]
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
    for start in range(0, len(doc), pages_per_ch):
        end = min(start + pages_per_ch, len(doc))
        paras = []
        for pno in range(start, end):
            blocks = doc[pno].get_text("blocks")
            for b in blocks:
                if b[6] == 0:
                    txt = re.sub(r"-\s*\n\s*", "", b[4])
                    txt = " ".join(txt.split()).strip()
                    if txt and not txt.isdigit():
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
    elif ext == ".pdf":
        chapters = parse_pdf_chapters(filepath)
        if chapters:
            return {"mode": "text", "chapters": chapters}
        return {"mode": "pdf", "url": "/" + filepath.relative_to(BASE_DIR).as_posix()}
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
    for f in request.files.getlist("files"):
        if f.filename and Path(f.filename).suffix.lower() in SUPPORTED_EXTS:
            dest = tdir / sanitize_filename(f.filename)
            f.save(dest); index_file(dest, genre_override=genre)
    return jsonify({"status": "ok"})

@app.route("/api/books/<int:bid>", methods=["POST"])
def api_update(bid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (bid,)).fetchone()
        if not row: return jsonify({"error": "Not found"}), 404
        cover_rel = row["cover"]
        cf = request.files.get("cover")
        if cf and cf.filename and Path(cf.filename).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            cname = f"custom_{bid}_{md5_short(cf.filename, 6)}{Path(cf.filename).suffix.lower()}"
            cf.save(COVERS_DIR / cname); cover_rel = f"covers/{cname}"
        conn.execute("UPDATE books SET title=?, author=?, genre=?, status=?, rating=?, notes=?, cover=? WHERE id=?",
                     (request.form.get("title") or row["title"], request.form.get("author") or "Unknown Author",
                      request.form.get("genre") or "General", request.form.get("status", "Unread"),
                      int(request.form.get("rating", 0)), request.form.get("notes", ""), cover_rel, bid))
    return jsonify({"status": "ok"})
@app.route("/api/highlights", methods=["GET", "POST"])
def api_highlights():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        bid = int(data.get("book_id", 0))
        quote_txt = str(data.get("quote", "")).strip()
        note_txt = str(data.get("note", "")).strip()
        color = str(data.get("color", "yellow")).strip()
        if not bid or not quote_txt:
            return jsonify({"error": "Missing quote"}), 400
        with get_db() as conn:
            conn.execute("INSERT INTO highlights (book_id, quote, note, color) VALUES (?, ?, ?, ?)",
                         (bid, quote_txt, note_txt, color))
        return jsonify({"status": "ok"})
    bid = request.args.get("book_id")
    with get_db() as conn:
        if bid:
            rows = conn.execute("""SELECT h.*, b.title, b.author FROM highlights h
                                   JOIN books b ON h.book_id = b.id
                                   WHERE h.book_id = ? ORDER BY h.id DESC""", (int(bid),)).fetchall()
        else:
            rows = conn.execute("""SELECT h.*, b.title, b.author FROM highlights h
                                   JOIN books b ON h.book_id = b.id
                                   ORDER BY h.id DESC""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/highlights/<int:hid>", methods=["DELETE"])
def api_delete_highlight(hid):
    with get_db() as conn:
        conn.execute("DELETE FROM highlights WHERE id = ?", (hid,))
    return jsonify({"status": "ok"})

@app.route("/api/recall")
def api_recall():
    with get_db() as conn:
        rows = conn.execute("""SELECT h.*, b.title, b.author FROM highlights h
                               JOIN books b ON h.book_id = b.id
                               ORDER BY RANDOM() LIMIT 5""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/books/<int:bid>", methods=["DELETE"])
def api_delete(bid):
    with get_db() as conn: conn.execute("DELETE FROM books WHERE id = ?", (bid,))
    return jsonify({"status": "ok"})
MIME_MAP = {
    "EPUB": "application/epub+zip",
    "PDF": "application/pdf",
    "MOBI": "application/x-mobipocket-ebook",
    "DOCX": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
}

def opds_response(xml_body: str):
    return Response(xml_body, mimetype="application/atom+xml;profile=opds-catalog;charset=utf-8")

def xml_esc(s: str) -> str:
    return html.escape(str(s or ""), quote=True)

@app.route("/opds")
def opds_root():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://w3.org" xmlns:opds="http://opds-spec.org">
  <id>urn:bookvault:root</id>
  <title>BookVault Library</title>
  <updated>2026-11-27T00:00:00Z</updated>
  <link rel="self" href="/opds" type="application/atom+xml;profile=opds-catalog;kind=navigation"/>
  <link rel="start" href="/opds" type="application/atom+xml;profile=opds-catalog;kind=navigation"/>
  <link rel="search" href="/opds/opensearch.xml" type="application/opensearchdescription+xml"/>
  <entry><title>All Books (A-Z)</title><id>urn:bookvault:all</id><link href="/opds/books" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/></entry>
  <entry><title>Currently Reading</title><id>urn:bookvault:reading</id><link href="/opds/books?status=Reading" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/></entry>
  <entry><title>Browse by Genre</title><id>urn:bookvault:genres</id><link href="/opds/genres" type="application/atom+xml;profile=opds-catalog;kind=navigation"/></entry>
  <entry><title>Browse by Author</title><id>urn:bookvault:authors</id><link href="/opds/authors" type="application/atom+xml;profile=opds-catalog;kind=navigation"/></entry>
</feed>"""
    return opds_response(xml)

@app.route("/opds/opensearch.xml")
def opds_opensearch():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<OpenSearchDescription xmlns="http://a9.com">
  <ShortName>BookVault</ShortName>
  <Url type="application/atom+xml;profile=opds-catalog;kind=acquisition" template="/opds/books?q={searchTerms}"/>
</OpenSearchDescription>"""
    return Response(xml, mimetype="application/opensearchdescription+xml")

@app.route("/opds/genres")
def opds_genres():
    with get_db() as conn:
        rows = conn.execute("SELECT genre, COUNT(*) as cnt FROM books GROUP BY genre ORDER BY genre COLLATE NOCASE ASC").fetchall()
    entries = [f'  <entry><title>{xml_esc(r["genre"] or "General")} ({r["cnt"]})</title><id>urn:bv:g:{idx}</id><link href="/opds/books?genre={quote(r["genre"] or "General")}" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/></entry>' for idx, r in enumerate(rows)]
    return opds_response(f'<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://w3.org">\n  <id>urn:bookvault:genres</id><title>Genres</title>\n  <link rel="start" href="/opds" type="application/atom+xml;profile=opds-catalog;kind=navigation"/>\n' + "\n".join(entries) + "\n</feed>")

@app.route("/opds/authors")
def opds_authors():
    with get_db() as conn:
        rows = conn.execute("SELECT author, COUNT(*) as cnt FROM books GROUP BY author ORDER BY author COLLATE NOCASE ASC").fetchall()
    entries = [f'  <entry><title>{xml_esc(r["author"] or "Unknown Author")} ({r["cnt"]})</title><id>urn:bv:a:{idx}</id><link href="/opds/books?author={quote(r["author"] or "Unknown Author")}" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/></entry>' for idx, r in enumerate(rows)]
    return opds_response(f'<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://w3.org">\n  <id>urn:bookvault:authors</id><title>Authors</title>\n  <link rel="start" href="/opds" type="application/atom+xml;profile=opds-catalog;kind=navigation"/>\n' + "\n".join(entries) + "\n</feed>")

@app.route("/opds/books")
def opds_books():
    page = max(1, int(request.args.get("page", 1)))
    per_page, offset = 30, (page - 1) * 30
    genre, author, status, q = [request.args.get(k, "").strip() for k in ("genre", "author", "status", "q")]
    where, params = [], []
    if genre: where.append("genre = ?"); params.append(genre)
    if author: where.append("author = ?"); params.append(author)
    if status: where.append("status = ?"); params.append(status)
    if q: where.append("(title LIKE ? OR author LIKE ? OR genre LIKE ?)"); params.extend([f"%{q}%"]*3)
    w_sql = ("WHERE " + " AND ".join(where)) if where else ""
    with get_db() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM books {w_sql}", params).fetchone()[0]
        rows = conn.execute(f"SELECT * FROM books {w_sql} ORDER BY title COLLATE NOCASE ASC LIMIT ? OFFSET ?", params + [per_page, offset]).fetchall()
    base_qs = "&".join(f"{k}={quote(v)}" for k, v in [("genre", genre), ("author", author), ("status", status), ("q", q)] if v)
    prefix = f"/opds/books?{base_qs}&" if base_qs else "/opds/books?"
    next_link = f'  <link rel="next" href="{prefix}page={page+1}" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>' if offset + per_page < total else ""
    entries = []
    for r in rows:
        acq = "\n".join(f'    <link rel="http://opds-spec.org" href="/{"/".join(quote(p) for p in f["path"].split("/"))}" type="{MIME_MAP.get(f["ext"], "application/octet-stream")}"/>' for f in json.loads(r["formats"]))
        cov = f'    <link rel="http://opds-spec.org" href="/{r["cover"]}" type="image/jpeg"/>\n    <link rel="http://opds-spec.org/thumbnail" href="/{r["cover"]}" type="image/jpeg"/>' if r["cover"] else ""
        entries.append(f'  <entry><title>{xml_esc(r["title"])}</title><id>urn:bv:b:{r["id"]}</id><author><name>{xml_esc(r["author"])}</name></author><summary type="text">{xml_esc(r["genre"])}</summary>\n{cov}\n{acq}\n  </entry>')
    return opds_response(f'<?xml version="1.0" encoding="UTF-8"?>\n<feed xmlns="http://w3.org">\n  <id>urn:bv:p{page}</id><title>Books (Page {page})</title>\n  <link rel="start" href="/opds" type="application/atom+xml;profile=opds-catalog;kind=navigation"/>\n{next_link}\n' + "\n".join(entries) + "\n</feed>")

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]; s.close()
        return ip
    except Exception: return "127.0.0.1"

if __name__ == "__main__":
    init_db()
    with get_db() as c: cnt = c.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    if cnt == 0:
        for r, _, fs in os.walk(BOOKS_DIR):
            for fn in sorted(fs):
                if Path(fn).suffix.lower() in SUPPORTED_EXTS: index_file(Path(r) / fn)
    local_ip = get_local_ip()
    print("\n" + "="*62)
    print("  BOOKVAULT V2 IS RUNNING!")
    print(f"  Laptop:            http://127.0.0.1:5000")
    print(f"  Phone / Tablet:    http://{local_ip}:5000")
    print(f"  PocketBook (OPDS): http://{local_ip}:5000/opds")
    print("="*62 + "\n")
    app.run(host="0.0.0.0", port=5000, debug=False)
