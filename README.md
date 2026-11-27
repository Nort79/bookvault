# 📚 BookVault — Personal Virtual eBook Library

**BookVault** is a clean, self-hosted personal eBook manager built with **Python (Flask)** and **SQLite**. Drop your `.pdf`, `.epub`, `.mobi`, and `.docx` files into the web interface, and BookVault automatically extracts metadata, generates covers, deduplicates multiple formats of the same title, and organizes your collection by **Authors**, **Genres**, and **Reading Status**.

![BookVault Preview](screenshot.png)

## ✨ Features

- **Drag & Drop Upload:** Upload single or multiple eBooks directly from your browser.
- **Multi-Format Support:** Works seamlessly with `.pdf`, `.epub`, `.mobi`, and `.docx` files.
- **Smart Deduplication:** Automatically groups different formats of the same book (e.g., `EPUB` + `PDF`) into a single library card.
- **Automatic Cover Extraction:** Extracts embedded covers from EPUB/MOBI, renders the first page of PDFs, or generates clean typographic covers for DOCX files.
- **Organization & Filtering:** Instant search and sidebar filtering by **Reading Status**, **Genres**, **Authors**, and **File Formats**.
- **Metadata & Notes Editor:** Edit book details, upload custom covers, rate books (1–5 stars), and save personal notes or favorite quotes.
- **Dark & Light Mode:** Built-in theme switcher with persistent preferences.

## 🚀 Quick Start

### 1. Clone the repository
```bash
git clone https://github.com/Nort79/bookvault.git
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

Open your browser and go to **`http://127.0.0.1:5000`**.

> **Tip:** You can also place existing eBooks directly inside the `books/` folder (organized in subfolders by genre) before starting the app, and BookVault will index them automatically.

## 🛠️ Tech Stack

- **Backend:** Python 3, Flask, SQLite
- **Document Parsing:** PyMuPDF (`fitz`), `ebooklib`, `mobi`, `python-docx`, `Pillow`
- **Frontend:** Vanilla HTML5, CSS3 (CSS Variables), JavaScript

## 📄 License

This project is open-source and available under the [MIT License](LICENSE).
