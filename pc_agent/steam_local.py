"""Steam et perfs du PC, lus **localement** (agent, sans clé ni internet).

- Jeu en cours : registre `HKCU\\Software\\Valve\\Steam` → `RunningAppID` (0 = aucun) ;
  nom dans `steamapps/appmanifest_<id>.acf` (bibliothèques de `libraryfolders.vdf`).
- Compte : `ActiveProcess\\ActiveUser` (id de compte) → SteamID64 (le Pi s'en sert
  pour l'API Web Steam).
- Captures F12 : `userdata/<compte>/760/remote/<appid>/screenshots/*.jpg`.
- Perfs : psutil (CPU, RAM, disque C:) + `nvidia-smi` (GPU NVIDIA ; absent = pas de GPU).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import psutil

try:
    import winreg
except ImportError:          # hors Windows (tests) : pas de Steam local
    winreg = None

STEAM_KEY = r"Software\Valve\Steam"
STEAMID64_BASE = 76561197960265728
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # agent caché : pas de console qui clignote
GPU_QUERY = "name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw"


def _reg(path: str, name: str):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def steam_path() -> Path | None:
    raw = _reg(STEAM_KEY, "SteamPath")
    return Path(raw) if raw else None


def running_appid() -> int:
    return int(_reg(STEAM_KEY, "RunningAppID") or 0)


def account_id() -> int:
    return int(_reg(STEAM_KEY + r"\ActiveProcess", "ActiveUser") or 0)


def steam_id64() -> str:
    account = account_id()
    return str(STEAMID64_BASE + account) if account else ""


def library_paths(root: Path) -> list[Path]:
    """Bibliothèques Steam (dossier principal + celles de `libraryfolders.vdf`)."""
    paths = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = vdf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return paths
    for raw in re.findall(r'"path"\s+"([^"]+)"', text):
        p = Path(raw.replace("\\\\", "\\"))
        if p not in paths:
            paths.append(p)
    return paths


def parse_manifest_name(text: str) -> str:
    m = re.search(r'"name"\s+"([^"]*)"', text)
    return m.group(1) if m else ""


def game_name(appid: int) -> str:
    root = steam_path()
    if root is None or not appid:
        return ""
    for lib in library_paths(root):
        try:
            text = (lib / "steamapps" / f"appmanifest_{appid}.acf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        return parse_manifest_name(text)
    return ""


def screenshots_dir(appid: int) -> Path | None:
    root, account = steam_path(), account_id()
    if root is None or not account or not appid:
        return None
    return root / "userdata" / str(account) / "760" / "remote" / str(appid) / "screenshots"


def list_screenshots(appid: int, since: float, limit: int = 8) -> list[dict]:
    """Captures prises depuis `since` (epoch), de la plus récente à la plus ancienne."""
    folder = screenshots_dir(appid)
    if folder is None or not folder.is_dir():
        return []
    shots = []
    for f in folder.glob("*.jpg"):
        try:
            at = f.stat().st_mtime
        except OSError:
            continue
        if at >= since - 5:
            shots.append({"name": f.name, "at": round(at)})
    shots.sort(key=lambda s: -s["at"])
    return shots[:limit]


def parse_nvidia_smi(line: str) -> dict | None:
    """« NVIDIA GeForce RTX 3070 Ti, 61, 68, 1712, 8192, 145.2 » -> dict (champs absents = None)."""
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 6:
        return None

    def num(v):
        try:
            return float(v)
        except ValueError:          # « [N/A] »
            return None
    util, temp, used, total, power = (num(v) for v in parts[1:6])
    gpu = {"name": parts[0], "util": util, "temp": temp, "power": power}
    if used is not None and total:
        gpu["vram"] = [round(used / 1024, 1), round(total / 1024, 1)]
    return gpu


def gpu_stats() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_nvidia_smi(out.stdout.splitlines()[0]) if out.returncode == 0 and out.stdout else None


def perf() -> dict:
    mem = psutil.virtual_memory()
    data = {"cpu": round(psutil.cpu_percent(None)),
            "ram": [round((mem.total - mem.available) / 2 ** 30, 1), round(mem.total / 2 ** 30, 1)],
            "gpu": gpu_stats()}
    try:
        data["disk"] = round(psutil.disk_usage("C:\\" if sys.platform == "win32" else "/").free / 2 ** 30)
    except OSError:
        data["disk"] = None
    return data
