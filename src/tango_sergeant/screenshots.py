"""Screenshots of the app for the README: headless Chrome on the app's deep links (#card=...)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from . import serve as serve_mod
from .paths import out_dir


@dataclass(frozen=True)
class Shot:
    name: str
    link: str  # the part after '#'
    caption: str


SHOTS = (
    Shot(
        "card-behind", "card=walk_in&view=behind&role=leader&at=1.0", "Walk, seen from behind you"
    ),
    Shot("card-couple", "card=cruzada&view=couple&role=both&at=2.6", "The cruzada, from the side"),
    Shot("card-feet", "card=cruzada&view=feet&role=follower&at=2.5", "Her feet in the cross"),
    Shot(
        "card-floor", "card=salida&view=floor&role=both&at=4.0", "The salida from above, footprints"
    ),
)

CHROME_PLACES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
CHROME_NAMES = ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge")


def find_chrome() -> str:
    """Chrome or Edge: $TANGO_CHROME, then the usual places, then the PATH."""
    if os.environ.get("TANGO_CHROME"):
        return os.environ["TANGO_CHROME"]
    for place in CHROME_PLACES:
        if Path(place).exists():
            return place
    for name in CHROME_NAMES:
        if found := shutil.which(name):
            return found
    raise FileNotFoundError("no Chrome or Edge found; set TANGO_CHROME to its path")


# Headless Chrome takes its screenshot after a fixed (virtual) time, not when the model has
# loaded. A card whose picture is still empty is one dark block and compresses to well under
# this; a loaded one is three times larger. Such a shot is taken again with more time.
MIN_BYTES = 120_000
TRIES = 3


def _chrome(chrome: str, target: Path, url: str, width: int, height: int, wait_ms: int) -> None:
    with tempfile.TemporaryDirectory() as profile:  # fresh: no saved progress, no cache
        subprocess.run(
            [
                chrome,
                "--headless=new",
                f"--user-data-dir={profile}",
                "--use-angle=swiftshader",
                "--enable-unsafe-swiftshader",
                "--hide-scrollbars",
                "--force-device-scale-factor=2",
                f"--window-size={width},{height}",
                f"--virtual-time-budget={wait_ms}",
                f"--screenshot={target}",
                url,
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )


def capture(dest: Path, width: int = 540, height: int = 600, wait_ms: int = 20000) -> list[Path]:
    """Serve the app on a spare local port and save one PNG per shot into ``dest``."""
    chrome = find_chrome()
    serve_mod.write_index()
    server = serve_mod.make_server("127.0.0.1", 0, serve_mod.app_dir(), out_dir())
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    dest.mkdir(parents=True, exist_ok=True)
    written = []
    try:
        for shot in SHOTS:
            target = (dest / f"{shot.name}.png").resolve()  # Chrome runs in its own directory
            for attempt in range(TRIES):
                target.unlink(missing_ok=True)
                _chrome(
                    chrome,
                    target,
                    f"http://127.0.0.1:{port}/#{shot.link}",
                    width,
                    height,
                    wait_ms * (attempt + 1),
                )
                if target.exists() and target.stat().st_size >= MIN_BYTES:
                    break
            else:
                raise RuntimeError(f"{shot.name}: the 3D picture did not load in {TRIES} tries")
            written.append(target)
    finally:
        server.shutdown()
        server.server_close()
    return written
