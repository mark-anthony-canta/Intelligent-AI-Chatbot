@echo off
if not exist .venv (
    echo Creating Python virtual environment...
    py -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
