# 📚 BookVault V2 — Personal Virtual eBook Library, Web Reader, Daily Recall & OPDS Server

**BookVault** is a clean, self-hosted personal eBook manager, touch-friendly **Progressive Web App (PWA)** reader, **Readwise-style highlight manager**, and **OPDS server** built with **Python (Flask)** and **SQLite**. Drop your `.pdf`, `.epub`, `.mobi`, and `.docx` files into the web interface, and BookVault automatically extracts metadata, generates covers, deduplicates multiple formats of the same title, syncs your reading progress, and surfaces your saved quotes daily across laptop, phone, tablet, and **PocketBook E-Ink**.

![BookVault Preview](screenshot.png)

## ✨ Features

- **Multi-Format Library & Web Reader:** Native support for **EPUB, PDF, MOBI, DOCX, TXT, and MD** files with built-in browser reading (Light, Sepia, Dark themes, Bionic Reading mode, adjustable font size & line spacing).
- **Windows "Open With" Universal Reader (`Open_with_BookVault.bat`):** Open any external document directly from Windows Explorer into the Web Reader in temporary mode without cluttering your main library database.
- **Clean Print & PDF Export:** Built-in `🖨️ Print` mode (`@media print`) that strips away UI controls to print or export clean, book-formatted pages.
- **Smart Author & Genre Separation:** Automatic folder scanning that distinguishes author directories from literary genres, extracts embedded covers, and prevents duplicate entries.
- **Daily Recall & Highlights:** Save favorite quotes and reading notes while reading, review them via Daily Recall, and copy formatted Markdown snippets with one click.
- **OPDS Catalog Server (`/opds`):** Wirelessly browse and download books directly onto E-Ink readers like PocketBook or KOReader over your local network.
- **Self-Hosted & Lightweight:** Built with Python 3, Flask, SQLite, and Vanilla HTML/CSS/JS — zero cloud dependencies, 100% local privacy.

## 🚀 Quick Start

### 1. Clone the repository
```bash
git clone https://github.com
cd bookvault
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Run the application
```bash
python app.py
```

The terminal displays your local network URLs:
- **Laptop:** `http://127.0.0.1:5000`
- **Phone / Tablet (Wi-Fi):** `http://<YOUR-LOCAL-IP>:5000`
- **PocketBook E-Ink (OPDS):** `http://<YOUR-LOCAL-IP>:5000/opds`

> **Tip:** You can also place existing eBooks directly inside the `books/` folder (organized in subfolders by genre) before starting the app, and BookVault will index them automatically.

## 🛠️ Tech Stack

- **Backend:** Python 3, Flask, SQLite, Atom/OPDS XML Generator
- **Document Parsing:** PyMuPDF (`fitz`), `ebooklib`, `mobi`, `python-docx`, `Pillow`
- **Frontend:** Vanilla HTML5, CSS3 (Responsive Grid & Reader Themes), JavaScript (PWA)

## 📄 License

This project is open-source and available under the [MIT License](LICENSE).
