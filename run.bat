@echo off
rem First run: creates .venv, installs requirements, downloads assets. Then just starts the overlay.
rem If a previous install was interrupted, it is repeated: .venv\installed.ok is written only after success.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    rem 3.12/3.11 first: the RapidOCR fallback has no wheels for Python 3.13+
    py -3.12 -m venv .venv 2>NUL || py -3.11 -m venv .venv 2>NUL || python -m venv .venv
)
if not exist .venv\Scripts\python.exe (
    echo Could not create .venv: install Python 3.12 from python.org and run again.
    pause
    exit /b 1
)
.venv\Scripts\python -c "import PySide6, cv2, numpy, httpx, rapidfuzz, watchdog, onnxruntime" 2>NUL
if errorlevel 1 del .venv\installed.ok 2>NUL
if not exist .venv\installed.ok (
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Installing requirements failed. Check the messages above and run again.
        pause
        exit /b 1
    )
    .venv\Scripts\python -m tools.fetch_assets
    echo ok> .venv\installed.ok
)
rem pythonw = no console window; -X utf8 = UTF-8 for Client.txt and clipboard
start "" .venv\Scripts\pythonw.exe -X utf8 main.py %*
