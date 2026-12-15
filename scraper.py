#!/usr/bin/env python3
"""
Načíta zastávkovú tabuľu imhd.sk (Homolova, st=85), nájde
PRVÝ riadok zhora, ktorý obsahuje slovo "Petržalka", a zapíše ho do index.html.
Voliteľne zmeny pushne do git repozitára (PUBLISH_DIR).

Použitie:
  pip install playwright && playwright install chromium
  python scraper.py                 # beží donekonečna
  RUNS=10 INTERVAL=30 python scraper.py   # 10 behov po 30 s (pre GitHub Actions)
  PUBLISH_DIR=./live python scraper.py   # + git commit/push po každom behu
"""
import html
import os
import re
import subprocess
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

URL = "https://imhd.sk/ba/online-zastavkova-tabula?st=85"
KEYWORD = "petrzalka"
INTERVAL = int(os.getenv("INTERVAL", "30"))  # pauza medzi behmi v sekundách
RUNS = int(os.getenv("RUNS", "0"))  # počet behov, 0 = nekonečne
OUT_DIR = Path(os.getenv("PUBLISH_DIR", "."))


def norm(s: str) -> str:
    """Bez diakritiky a malé písmená -> 'Petržalka' == 'petrzalka'."""
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


# riadky, ktoré sú len popisy pre čítačky obrazovky - do výstupu ich nedávame
SKIP = ("linka ", "smer ", "odchod ", "plánovaný odchod", "nástupište ")


def parse_rows(text: str):
    """Rozdelí text stránky na odchody. Každý odchod začína riadkom 'Linka <číslo>'."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    rows, cur = [], None
    for l in lines:
        if re.match(r"^Linka \d+", l):
            cur = []
            rows.append(cur)
        elif cur is not None:
            cur.append(l)
    return rows


def fetch_first_row(page) -> str:
    page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    # počkaj, kým sa objavia odchody
    try:
        page.wait_for_function(
            "() => /\\d+\\s*min|●|~\\d/.test(document.body.innerText)", timeout=20000
        )
    except Exception:
        pass
    page.wait_for_timeout(1000)
    text = page.evaluate("() => document.body.innerText")
    for row in parse_rows(text):  # poradie zhora nadol
        if KEYWORD in norm(" ".join(row)):
            parts = [l for l in row if not l.lower().startswith(SKIP)]
            # číslo linky pridáme zo začiatku, ak v čistých dieloch chýba
            return " | ".join(parts)
    return ""


# Farby odznakov liniek MHD (Bratislava). Neznáma linka dostane farbu
# z palety podľa čísla, takže každá linka je farebne odlíšená.
LINE_COLORS = {
    "83": "#0b6e4f",  # zelená
    "84": "#0057a8",  # modrá
    "93": "#7b2d8b",  # fialová
    "94": "#c21807",  # červená
    "99": "#b25f00",  # oranžová
    "20": "#00695c",
    "21": "#1565c0",
    "25": "#6a1b9a",
    "26": "#ad1457",
    "28": "#4527a0",
    "30": "#00838f",
    "32": "#558b2f",
    "37": "#ef6c00",
    "63": "#283593",
    "64": "#006064",
    "65": "#4e342e",
    "66": "#37474f",
    "68": "#880e4f",
    "70": "#1b5e20",
    "71": "#0d47a1",
    "72": "#bf360c",
    "74": "#33691e",
    "75": "#4a148c",
    "78": "#004d40",
    "80": "#311b92",
    "88": "#827717",
    "90": "#b71c1c",
    "91": "#01579b",
    "92": "#004d40",
    "95": "#e65100",
    "96": "#263238",
    "98": "#6d4c41",
    "N21": "#1a237e",
    "N34": "#212121",
    "N37": "#263238",
    "N47": "#1b2631",
    "N53": "#311b92",
    "N55": "#004d40",
    "N56": "#4a148c",
    "N61": "#0d47a1",
    "N70": "#212121",
    "N72": "#263238",
    "N74": "#311b92",
    "N80": "#1a237e",
    "N91": "#212121",
    "N93": "#263238",
    "N95": "#311b92",
    "N99": "#1b2631",
}
LINE_PALETTE = (
    "#0057a8", "#0b6e4f", "#c21807", "#7b2d8b",
    "#b25f00", "#00695c", "#ad1457", "#283593",
)

COUNTDOWN_RE = re.compile(r"^(?:●|~?\s*\d+\s*(?:min)?|\d{1,2}:\d{2})$")
LINE_RE = re.compile(r"^[A-Za-z]?\d{1,3}$")


def line_color(line: str) -> str:
    if line in LINE_COLORS:
        return LINE_COLORS[line]
    digits = re.sub(r"\D", "", line)
    return LINE_PALETTE[int(digits or 0) % len(LINE_PALETTE)]


def parse_departure(row: str):
    """Rozloží '83 | Petržalka, Kutlíkova | 2 min | A' na
    (linka, smer, odpočet, nástupište). Čo nesedí, ostane v smere."""
    parts = [p.strip() for p in row.split("|") if p.strip()]
    line = parts.pop(0) if parts and LINE_RE.match(parts[0]) else ""
    countdown = ""
    for i, part in enumerate(parts):
        if COUNTDOWN_RE.match(part):
            countdown = parts.pop(i)
            break
    platform = ""
    if parts and re.fullmatch(r"[A-Za-z]", parts[-1]):
        platform = parts.pop()
    return line, " | ".join(parts), countdown, platform


def countdown_class(countdown: str) -> str:
    """Naliehavosť odpočtu: ●/≤2 min = hneď, ≤5 min = čoskoro."""
    if countdown.startswith("●"):
        return "now"
    m = re.search(r"\d+", countdown)
    if not m or ":" in countdown:
        return ""
    minutes = int(m.group())
    if minutes <= 2:
        return "now"
    if minutes <= 5:
        return "soon"
    return ""


def write_html(row: str):
    now = datetime.now(ZoneInfo("Europe/Bratislava")).strftime("%d.%m.%Y %H:%M:%S")
    line, direction, countdown, platform = parse_departure(row)
    if row and not (line or countdown):
        direction = row  # neznámy formát: ukáž celý riadok ako doteraz
    if not row:
        direction = "Žiadny odchod smerom Petržalka"
    badge = (
        f'<span class="line" style="--line:{line_color(line)}" '
        f'aria-label="Linka {html.escape(line)}">{html.escape(line)}</span>'
        if line else ""
    )
    countdown_html = (
        f'<p class="countdown {countdown_class(countdown)}">{html.escape(countdown)}</p>'
        if countdown else ""
    )
    platform_html = (
        f'<span class="platform">nástupište {html.escape(platform)}</span>'
        if platform else ""
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "index.html").write_text(
        f"""<!doctype html>
<html lang="sk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="{INTERVAL}">
<meta name="color-scheme" content="light dark">
<title>Homolova → Petržalka</title>
<script>
// Tmavý režim: predvolene podľa systému, tlačidlo voľbu uloží.
try{{var t=localStorage.getItem("theme");if(t)document.documentElement.dataset.theme=t}}catch(e){{}}
</script>
<style>
:root{{--bg:#f4f6f8;--card:#fff;--text:#14181d;--muted:#5b6572;--border:#dde3ea;
--soon:#b25f00;--now:#c21807;--shadow:0 12px 40px rgba(20,24,29,.12)}}
@media (prefers-color-scheme:dark){{
:root{{--bg:#0d1117;--card:#161b22;--text:#f0f3f6;--muted:#9aa7b4;--border:#2a323d;
--soon:#ffb74d;--now:#ff6b5e;--shadow:0 12px 40px rgba(0,0,0,.45)}}}}
:root[data-theme="light"]{{--bg:#f4f6f8;--card:#fff;--text:#14181d;--muted:#5b6572;
--border:#dde3ea;--soon:#b25f00;--now:#c21807;--shadow:0 12px 40px rgba(20,24,29,.12)}}
:root[data-theme="dark"]{{--bg:#0d1117;--card:#161b22;--text:#f0f3f6;--muted:#9aa7b4;
--border:#2a323d;--soon:#ffb74d;--now:#ff6b5e;--shadow:0 12px 40px rgba(0,0,0,.45)}}
*{{box-sizing:border-box}}
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);
color:var(--text);margin:0;min-height:100dvh;display:flex;flex-direction:column;
align-items:center;justify-content:center;gap:1rem;padding:1rem}}
main{{background:var(--card);border:1px solid var(--border);border-radius:1.5rem;
box-shadow:var(--shadow);padding:clamp(1.25rem,5vw,3rem);width:min(56rem,100%);
text-align:center}}
.route{{color:var(--muted);font-size:clamp(.95rem,3vw,1.15rem);letter-spacing:.04em;
text-transform:uppercase;margin:0 0 1rem}}
.departure{{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;
gap:clamp(.75rem,4vw,2rem)}}
.line{{background:var(--line,#0057a8);color:#fff;font-weight:800;line-height:1;
font-size:clamp(2.5rem,12vw,5.5rem);padding:.18em .32em;border-radius:.28em;
font-variant-numeric:tabular-nums}}
h1{{font-size:clamp(1.6rem,7vw,3.2rem);line-height:1.15;margin:0;overflow-wrap:anywhere}}
.countdown{{font-size:clamp(4.5rem,24vw,11rem);font-weight:800;line-height:1;
margin:.35em 0 0;font-variant-numeric:tabular-nums;letter-spacing:-.02em}}
.countdown.soon{{color:var(--soon)}}
.countdown.now{{color:var(--now);animation:pulse 1s ease-in-out infinite alternate}}
@keyframes pulse{{from{{opacity:1}}to{{opacity:.55}}}}
@media (prefers-reduced-motion:reduce){{.countdown.now{{animation:none}}}}
.meta{{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;justify-content:center;
margin-top:1.4rem;color:var(--muted);font-size:.95rem}}
.platform{{border:1px solid var(--border);border-radius:999px;padding:.25em .8em;
color:var(--text);font-weight:600}}
.dot{{width:.55em;height:.55em;border-radius:50%;background:#2e9e5b;display:inline-block}}
button{{position:fixed;top:1rem;right:1rem;background:var(--card);color:var(--text);
border:1px solid var(--border);border-radius:999px;padding:.5em 1em;font:inherit;
cursor:pointer}}
@media (max-width:34rem){{
.departure{{flex-direction:column}}
.countdown{{font-size:clamp(4.5rem,30vw,8rem)}}
}}
</style></head>
<body>
<button type="button" id="theme" aria-label="Prepnúť tmavý/svetlý režim">◐ Režim</button>
<main>
<p class="route">Homolova → Petržalka</p>
<div class="departure">{badge}<h1>{html.escape(direction)}</h1></div>
{countdown_html}
<p class="meta">{platform_html}<span><span class="dot" aria-hidden="true"></span>
Aktualizované: {now}</span></p>
</main>
<script>
document.getElementById("theme").addEventListener("click",function(){{
var r=document.documentElement;
var dark=r.dataset.theme?r.dataset.theme==="dark":
matchMedia("(prefers-color-scheme: dark)").matches;
r.dataset.theme=dark?"light":"dark";
try{{localStorage.setItem("theme",r.dataset.theme)}}catch(e){{}}
}});
</script>
</body></html>
""",
        encoding="utf-8",
    )


def publish():
    if "PUBLISH_DIR" not in os.environ:
        return
    run = lambda *a: subprocess.run(a, cwd=OUT_DIR, check=False, capture_output=True)
    run("git", "add", "index.html")
    # amend + force push: história repozitára nenarastá
    if run("git", "rev-parse", "HEAD").returncode == 0:
        run("git", "commit", "--amend", "-m", "live", "--allow-empty")
    else:
        run("git", "commit", "-m", "live", "--allow-empty")
    run("git", "push", "--force", "origin", "HEAD:live")


def main():
    count = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        while True:
            t0 = time.time()
            try:
                row = fetch_first_row(page)
                write_html(row)
                publish()
                print(datetime.now().isoformat(timespec="seconds"), row or "(nič)", flush=True)
            except Exception as e:
                print("Chyba:", e, flush=True)
            count += 1
            if RUNS and count >= RUNS:
                break
            time.sleep(max(0, INTERVAL - (time.time() - t0)))
        browser.close()


if __name__ == "__main__":
    main()
