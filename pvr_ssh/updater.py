"""Автообновление с GitHub Releases: узнать последнюю версию, скачать установщик, запустить его тихо.
Список серверов и настройки (%APPDATA%\\PVR-SSH) установщик не трогает."""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.request

REPO = "raskapv-wq/pvr-ssh"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}"
UA = "PVR-SSH-updater"


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def _open(url: str, timeout: float = 15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context())


def latest() -> dict:
    """-> {'version','notes','url','size','page'}; url — установщик .exe (может быть пустым)."""
    with _open(API) as r:
        d = json.load(r)
    asset = next((a for a in d.get("assets", []) if a["name"].lower().endswith(".exe") and "setup" in a["name"].lower()), None)
    return {"version": d.get("tag_name", "").lstrip("v"), "notes": d.get("body") or "",
            "url": asset["browser_download_url"] if asset else "", "size": asset["size"] if asset else 0,
            "page": d.get("html_url") or PAGE}


def newer(remote: str, local: str) -> bool:
    return vtuple(remote) > vtuple(local)


def download(url: str, progress=None) -> str:
    dest = os.path.join(tempfile.gettempdir(), os.path.basename(url.split("?")[0]) or "PVR-SSH-Setup.exe")
    with _open(url, timeout=60) as r, open(dest + ".part", "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    os.replace(dest + ".part", dest)
    return dest


def run_installer(path: str):
    """Тихая установка поверх; установщик сам закроет программу и запустит новую версию."""
    flags = 0x00000008 if sys.platform == "win32" else 0   # DETACHED_PROCESS
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                     close_fds=True, creationflags=flags)
