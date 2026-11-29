@echo off
cd /d "%~dp0"
if "%~1"=="" (
    echo Trage un fisier peste acest script sau foloseste Open With din Windows.
    pause
    exit /b
)
powershell -NoProfile -Command "try { $null = Invoke-WebRequest -Uri ('http://' + 'localhost' + ':5000/') -TimeoutSec 1 -UseBasicParsing } catch { Start-Process -FilePath 'python' -ArgumentList 'app.py' -WindowStyle Minimized; Start-Sleep -Seconds 5 }"
python -c "import sys, urllib.parse, webbrowser; webbrowser.open('http://' + 'localhost' + ':5000/open-external?file=' + urllib.parse.quote(sys.argv[1]))" "%~1"
