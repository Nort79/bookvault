# 📚 BookVault V3 — Self-Hosted E-Book Library, Reader, TTS & OCR Server

**BookVault V3** is a lightweight, fast, self-hosted personal digital library and web reader built with **Python (Flask)** and **SQLite**. Manage thousands of e-books, read across desktop and mobile with reflow & Bionic Reading, listen with neural Text-to-Speech, run offline OCR on scanned PDFs, search full-text across your entire collection, and send books straight to your Kindle.

![BookVault Screenshot](screenshot.png)

---

## ✨ What's New in V3

- **📚 Custom Collections & Reading Statistics:**
  - Create custom shelves in the sidebar with live book counters and multi-shelf assignment.
  - Track daily/weekly reading time, **Reading Streak** (consecutive days), and configurable yearly reading goals.
- **🔖 Multi-Color Highlighter, Bookmarks & Instant Dictionary:**
  - Highlight passages in **Yellow, Green, or Pink** with exportable notes (*Daily Recall*).
  - Save multiple labeled bookmarks per book and jump directly to saved positions.
  - Select any word in the reader for instant **Dictionary definitions** (Free Dictionary / Wikipedia) or **Translation** (MyMemory RO/EN/FR).
- **✨ 1-Click Auto-Fill Metadata & HD Covers:**
  - Fetch book synopsis, publisher, publication year, series info, and high-resolution covers automatically via **OpenLibrary** & **Google Books API**.
- **🎧 Universal Neural TTS (`edge-tts`) & Scanned PDF OCR (`rapidocr`):**
  - Server-side neural voices (`edge-tts`) with paragraph-level pre-fetching for zero-latency playback across Chrome, Firefox, Safari, and mobile (with automatic Web Speech fallback).
  - Asynchronous **OCR for scanned/image-only PDFs** (`rapidocr-onnxruntime`), converting scanned pages into reflowable, searchable, and listenable text.
- **🔍 Instant Full-Text Search (`SQLite FTS5`):**
  - Background indexer with diacritic-insensitive search (`unicode61 remove_diacritics 2`), relevance ranking, highlighted snippets, and 1-click jump to matching chapters.
- **✉️ 1-Click Send to Kindle / Email:**
  - Built-in SMTP configuration (`SSL` / `STARTTLS`) to wirelessly send EPUB/PDF/MOBI/DOCX files directly to your Kindle or e-mail.
- **📦 Full Backup Portability, LAN Access & 1-Click macOS Launcher:**
  - Export and restore your entire database and covers as a single `.zip` archive.
  - Automatic LAN IP detection (`host='0.0.0.0'`, configurable `BOOKVAULT_PORT`, default `5050`) for reading on phones/tablets over Wi-Fi.
  - Includes `Start_BookVault.command` for 1-click setup & launch on macOS and `GHID_UTILIZARE.md`.

---

## 🚀 Quick Start

### Windows
1. Install **Python 3.10+**.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the server (or double-click `Start_BookVault.bat`):
   ```bash
   python app.py
   ```
4. Open `http://127.0.0.1:5050` in your browser (or use `Open_with_BookVault.bat` from Windows Explorer).

### macOS (1-Click)
1. Right-click **`Start_BookVault.command`** -> **Open** (on first launch).
2. It automatically creates a `venv`, installs `requirements.txt`, starts BookVault on port `5050` (avoiding macOS AirPlay conflict on port `5000`), and opens your browser.

---

## 🛠️ Tech Stack
- **Backend:** Python 3, Flask, SQLite3 (with FTS5 full-text search)
- **Frontend:** Vanilla HTML5, CSS3, JavaScript (PWA-ready responsive Web Reader)
- **Readers & Parsers:** `ebooklib`, `PyMuPDF` (`fitz`), `python-docx`, `mobi`, `beautifulsoup4`
- **Audio & OCR (Optional):** `edge-tts`, `rapidocr-onnxruntime`
- **E-Reader Sync:** Built-in `/opds` catalog feed (PocketBook / KOReader) + SMTP Send-to-Kindle
