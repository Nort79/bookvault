#!/bin/bash
# BookVault - pornire 1-click pe macOS (dublu-click în Finder)
cd "$(dirname "$0")" || exit 1
export BOOKVAULT_PORT="${BOOKVAULT_PORT:-5050}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 nu este instalat. Descarca-l de la https://www.python.org/downloads/ si ruleaza din nou."
  read -r -p "Apasa Enter pentru a inchide..." _
  exit 1
fi

if [ ! -d "venv" ]; then
  echo "Creez mediul virtual (venv)..."
  python3 -m venv venv || { echo "Nu am putut crea venv."; read -r -p "Enter..." _; exit 1; }
fi
# shellcheck disable=SC1091
source venv/bin/activate

if [ ! -f "venv/.deps_installed" ] || [ requirements.txt -nt "venv/.deps_installed" ]; then
  echo "Instalez dependentele (prima pornire dureaza cateva minute)..."
  python -m pip install --upgrade pip >/dev/null 2>&1
  if pip install -r requirements.txt; then
    touch venv/.deps_installed
  else
    echo "Instalarea dependentelor a esuat. Vezi GHID_UTILIZARE.md (sectiunea depanare cu AI)."
    read -r -p "Enter..." _; exit 1
  fi
fi

# Deschide browserul dupa ce serverul porneste
( sleep 3; open "http://127.0.0.1:${BOOKVAULT_PORT}" ) &

echo "BookVault porneste pe http://127.0.0.1:${BOOKVAULT_PORT}  (inchide aceasta fereastra pentru a opri)"
python app.py
