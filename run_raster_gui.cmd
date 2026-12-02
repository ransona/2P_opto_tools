@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run uv venv --python 3.11 .venv then uv pip install --python .venv\Scripts\python.exe -e .
    exit /b 1
)
".venv\Scripts\python.exe" run_pattern_builder_gui.py
