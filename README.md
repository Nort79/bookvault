# 📚 BookVault V2 — Personal Virtual eBook Library, Web Reader, Daily Recall & OPDS Server

**BookVault** is a clean, self-hosted personal eBook manager, touch-friendly **Progressive Web App (PWA)** reader, **Readwise-style highlight manager**, and **OPDS server** built with **Python (Flask)** and **SQLite**. Drop your `.pdf`, `.epub`, `.mobi`, and `.docx` files into the web interface, and BookVault automatically extracts metadata, generates covers, deduplicates multiple formats of the same title, syncs your reading progress, and surfaces your saved quotes daily across laptop, phone, tablet, and **PocketBook E-Ink**.

![BookVault Preview](screenshot.png)

## ✨ Features

- **Integrated Touch Web Reader (EPUB, MOBI, DOCX, PDF):** Read directly in your browser with Light, Sepia, and Night themes, adjustable font size, line spacing, chapter navigation, and **Bionic Reading** mode.
- **Highlights & Daily Recall (Readwise-Style):** Select any passage while reading to save quotes with personal notes, review random highlights on your dashboard daily, and export them as Markdown.
- **Automatic Progress Sync:** Remembers your exact reading position and percentage across all devices in your local Wi-Fi network.
- **Native PocketBook E-Ink Support (OPDS Server):** Built-in `/opds` catalog feed to browse by Title, Genre, Author, or Search and download books wirelessly directly onto **PocketBook** devices.
- **Mobile & Tablet Ready (PWA):** Responsive drawer navigation and installable on iOS/Android home screens as a standalone app.
- **Smart Library Management:** Drag & drop multi-file upload, automatic cover extraction, multi-format deduplication (`EPUB` + `PDF` + `MOBI` + `DOCX` grouped on a single card), ratings, and Dark/Light UI modes.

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
