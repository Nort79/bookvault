# 📚 BookVault — Ghid de utilizare

BookVault este biblioteca ta personală de cărți electronice, care rulează **local, pe calculatorul tău** (nimic nu pleacă pe internet).

## 1. Pornire

### Windows
1. Instalează **Python 3.10+** de la https://www.python.org/downloads/ (bifează *Add Python to PATH*).
2. Deschide PowerShell în folderul BookVault și rulează, o singură dată:
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Pornește: `venv\Scripts\activate` apoi `python app.py`.
4. Deschide în browser: **http://127.0.0.1:5050**

### macOS
1. Instalează **Python 3** de la https://www.python.org/downloads/ (dacă nu îl ai).
2. Prima dată: click dreapta pe `Start_BookVault.command` → **Open** → **Open** (sau în Terminal: `chmod +x Start_BookVault.command`).
3. Dublu-click pe `Start_BookVault.command`. Scriptul creează mediul `venv`, instalează dependențele, pornește serverul și deschide automat browserul la **http://127.0.0.1:5050**.
4. Pentru a opri aplicația, închide fereastra Terminal.

> Portul implicit este **5050** (nu 5000, ocupat de AirPlay pe Mac). Îl poți schimba cu variabila `BOOKVAULT_PORT` (ex. `set BOOKVAULT_PORT=8080` pe Windows, `export BOOKVAULT_PORT=8080` pe Mac).

## 2. Adăugarea cărților
- Buton **+ Upload** (PDF, EPUB, MOBI, DOCX) sau copiezi fișierele în folderul `books/` și repornești aplicația.
- Click pe o carte → **Edit** pentru titlu, autor, status, rafturi, **✨ Auto-Fill Metadata** și **📖 Read Now**.

## 3. Citește pe telefon / tabletă (același Wi-Fi)
La pornire, consola afișează `Phone/Tablet: http://192.168.x.x:5050`. Adresa apare și în **⚙️ Settings**. Deschide-o în browserul telefonului. Dacă nu merge, permite Python în Firewall (Windows) la prima întrebare.

## 4. ✉️ Trimite pe Kindle / Email
1. **⚙️ Settings** → completează SMTP (ex. Gmail: `smtp.gmail.com`, port `587`, utilizator = adresa ta, parolă = **parolă de aplicație**) și adresa ta `@kindle.com`.
2. În Amazon (Content & Devices → Preferences → Personal Document Settings) adaugă adresa expeditorului la *Approved E-mail List*.
3. Deschide cartea → **✉️ Send to Kindle** (se preferă EPUB, apoi PDF; limită 25 MB).

## 5. 📦 Backup și mutare pe alt calculator
- **⚙️ Settings → 📦 Export Backup (.zip)** salvează `library.db` + coperțile (inclusiv citate, notițe, rafturi, progres).
- **📥 Import Backup** restaurează arhiva; baza veche este păstrată ca `library.db.bak_DATA`.
- Fișierele cărților (folderul `books/`) se copiază separat.

## 6. Depanare cu AI
Dacă ceva nu merge, copiază mesajul de eroare din terminal și lipește-l într-un asistent AI (Claude, ChatGPT) împreună cu acest prompt:

```
Folosesc BookVault, o aplicație Flask (Python) locală pentru biblioteca de ebook-uri.
Sistemul meu: [Windows 10/11 sau macOS + versiune]. Versiunea Python: [rulează python --version].
Am pornit-o cu [python app.py / Start_BookVault.command] și primesc eroarea de mai jos.
Explică-mi în română, pas cu pas și pentru un începător, ce înseamnă și cum o repar.
Nu-mi cere să modific codul dacă se rezolvă din terminal.

EROAREA:
[lipește aici textul complet din terminal]
```
