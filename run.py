"""Point d'entrée : python run.py"""
from __future__ import annotations

import webbrowser

import uvicorn

if __name__ == "__main__":
    url = "http://127.0.0.1:8010"
    print(f"DROPMASTER démarre sur {url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    uvicorn.run("app.main:app", host="127.0.0.1", port=8010, log_level="info")
