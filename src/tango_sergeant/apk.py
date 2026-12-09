"""The Android app (SPEC section 11, "The Android app"; package P17): an APK with the drills inside.

Two halves. The **pack** (pure Python, tested in CI) decides what goes in: the app's web files and,
under ``out/``, the same relative paths ``tango serve`` serves, narrowed to the chosen tracks,
drills and personas; a file the app would fetch and the pack lacks fails the build. The
**toolchain** (``tango apk setup``) installs a JDK, Node and the Android SDK command-line tools
portably into ``local/tools/apk/``, each archive pinned; ``tango apk`` stages the pack into the
Capacitor project in ``mobile/``, builds it with Gradle and signs it with the local key.

The APK holds commercial recordings for personal practice: it is never uploaded or shared.

The **store build** (``--store``) is the music-free preview app for Google Play, signed with its
own upload key (``store-signing.json``), never with the owner's own app key. It is built by the
``play`` workflow on GitHub from the published site (``--from-pages``), with the runner's own JDK,
Node and Android SDK (``TANGO_SYSTEM_TOOLS=1``), so Play only ever gets what the site serves.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import tracks as track_registry
from .paths import out_dir
from .serve import INDEX, app_dir, build_index

APP_ID = "app.tangosergeant"  # fixed for good: another id is another app with empty progress
APK_NAME = "tango-sergeant.apk"
# The store build (SPEC 11, "A store build for the teacher"): the music-free pack of the public
# preview and nothing else, a separate app that says "preview" in its name, as an app bundle for
# Google Play. Drills reach it as drill packs, like the page.
STORE_ID = "app.tangosergeant.preview"
STORE_LABEL = "Tango Sergeant (preview)"
AAB_NAME = "tango-sergeant-preview.aab"
WARN_BYTES = 200 * 2**20
# The browser preview's own files: not in the app (SPEC 11, "The service worker").
NOT_PACKED = {"sw.js", "manifest.webmanifest"}


class ApkError(RuntimeError):
    pass


# ---------------------------------------------------------------------------------------------
# The pack


@dataclass
class Pack:
    """What goes into the APK: asset path (as the app fetches it) -> source file, plus the
    rewritten ``out/library.json``."""

    files: dict[str, Path] = field(default_factory=dict)
    library: dict = field(default_factory=dict)
    tracks: list[str] = field(default_factory=list)
    drills: list[str] = field(default_factory=list)
    personas: list[str] = field(default_factory=list)
    figures: list[str] = field(default_factory=list)
    store: bool = False  # the music-free store build (collect_store)

    def size(self) -> int:
        return sum(p.stat().st_size for p in self.files.values()) + len(self.library_bytes())

    def library_bytes(self) -> bytes:
        return (json.dumps(self.library, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def _strings(value) -> Iterable[str]:
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def voice_clips(doc, personas: Iterable[str]) -> set[str]:
    """Every voice clip (``<persona>/<name>.opus``, under ``out/voice/``) that ``doc`` names for
    one of ``personas``."""
    wanted = tuple(f"{p}/" for p in personas)
    return {s for s in _strings(doc) if s.endswith(".opus") and s.startswith(wanted)}


def approved_tracks() -> list[str]:
    return [t.id for t in track_registry.load() if t.status == "approved"]


def collect(
    out: Path | None = None,
    app: Path | None = None,
    approved: list[str] | None = None,
    tracks: list[str] | None = None,
    drills: list[str] | None = None,
    personas: list[str] | None = None,
) -> Pack:
    """The pack. By default every approved track with built drills, every drill built for it and
    every persona built for each; ``tracks``, ``drills`` (sequence ids) and ``personas`` narrow
    it. Raises ``ApkError`` when there is nothing to pack, when a narrowing names something that
    is not built, or when a file the app would fetch is missing."""
    out = (out or out_dir()).resolve()
    app = (app or app_dir()).resolve()
    approved = approved_tracks() if approved is None else approved
    index = build_index(out)
    builds = [b for b in index["builds"] if b["track"] in approved]
    if tracks:
        unknown = set(tracks) - {b["track"] for b in builds}
        if unknown:
            raise ApkError(f"no approved track with built drills: {', '.join(sorted(unknown))}")
        builds = [b for b in builds if b["track"] in tracks]
    if drills:
        unknown = set(drills) - {b["sequence"] for b in builds}
        if unknown:
            raise ApkError(f"no built drill: {', '.join(sorted(unknown))}")
        builds = [b for b in builds if b["sequence"] in drills]
    if personas:
        unknown = set(personas) - {p for b in builds for p in b["personas"]}
        if unknown:
            raise ApkError(f"no drill is built for persona: {', '.join(sorted(unknown))}")
        builds = [
            {**b, "personas": [p for p in b["personas"] if p in personas]}
            for b in builds
            if set(b["personas"]) & set(personas)
        ]
    if not builds:
        raise ApkError("nothing to pack: no approved track has built drills (tango build)")

    pack = Pack(library={**index, "builds": builds})
    pack.tracks = sorted({b["track"] for b in builds})
    pack.drills = sorted({b["sequence"] for b in builds})
    pack.personas = sorted({p for b in builds for p in b["personas"]})
    missing: list[str] = []

    def add(asset: str, source: Path) -> None:
        if source.is_file():
            pack.files[asset] = source
        else:
            missing.append(asset)

    for path in sorted(app.rglob("*")):
        rel = path.relative_to(app).as_posix()
        if path.is_file() and rel not in NOT_PACKED:
            pack.files[rel] = path
    clips: set[str] = set()
    for b in builds:
        add(f"out/{b['timeline']}", out / b["timeline"])
        add(f"out/{b['music']}", out / b["music"])
        timeline = out / b["timeline"]
        if timeline.is_file():
            clips |= voice_clips(json.loads(timeline.read_text(encoding="utf-8")), b["personas"])
    add_figures(pack, out, add, clips)
    if missing:
        shown = ", ".join(missing[:8]) + (
            f" and {len(missing) - 8} more" if len(missing) > 8 else ""
        )
        raise ApkError(f"{len(missing)} file(s) the app would fetch are missing: {shown}")
    return pack


def add_figures(pack: Pack, out: Path, add, clips: set[str]) -> None:
    """figures.json, every figure's and sequence's motion, the 3D model, and the voice clips the
    cards name for ``pack.personas``, plus ``clips``, through ``add(asset, source)``."""
    figures_path = out / "figures.json"
    if not figures_path.is_file():
        raise ApkError("out/figures.json is missing: run `tango export`")
    add("out/figures.json", figures_path)
    figures = json.loads(figures_path.read_text(encoding="utf-8"))
    clips = clips | voice_clips(figures, pack.personas)
    for kind in ("figures", "sequences"):
        for entry in figures.get(kind, {}).values():
            for key in ("anim", "anim_steps"):
                if entry.get(key):
                    add(f"out/{entry[key]}", out / entry[key])
    if figures.get("model"):
        add(f"out/{figures['model']}", out / figures["model"])
    for clip in sorted(clips):
        add(f"out/voice/{clip}", out / "voice" / clip)
    pack.figures = sorted(figures.get("figures", {}))


def collect_store(out: Path | None = None, app: Path | None = None) -> Pack:
    """The store build's pack: the public preview's (``pages.collect``, which refuses any
    recording, timeline or drill pack), without the browser-only files."""
    from .pages import collect as site

    pack = site(out, app)
    for name in NOT_PACKED:
        pack.files.pop(name, None)
    pack.store = True
    return pack


# The cache tag the site gives every file it fetches (``pages.stage``): "anim/x.anim.json?v=<hash>".
_SITE_TAG = re.compile(r"\?v=[0-9a-f]{12}")


def untag_site(site: Path, dest: Path) -> Path:
    """The published site's content (a ``gh-pages`` checkout) as an ``out/`` folder again: its
    ``out/`` copied to ``dest`` with the site's cache tags taken off ``figures.json``, so that
    ``collect_store`` builds the store app from exactly what the site serves, and refuses what
    the site would refuse. Returns ``dest``."""
    source = site / "out"
    if not (source / "figures.json").is_file():
        raise ApkError(f"{site} is not a published preview: it has no out/figures.json")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest)
    figures = dest / "figures.json"
    figures.write_text(_SITE_TAG.sub("", figures.read_text(encoding="utf-8")), encoding="utf-8")
    return dest


def report(pack: Pack) -> str:
    size = pack.size()
    lines = [
        f"{size / 2**20:.1f} MB in {len(pack.files) + 1} files",
        f"tracks: {', '.join(pack.tracks)}",
        f"drills: {', '.join(pack.drills)}",
        f"personas: {', '.join(pack.personas)}",
        f"figures: {len(pack.figures)}",
    ]
    if size > WARN_BYTES:
        lines.append(f"WARNING: over {WARN_BYTES // 2**20} MB; narrow with --track or --persona")
    return "\n".join(lines)


def stage(pack: Pack, dest: Path) -> None:
    """Write the pack to ``dest`` (the Capacitor project's web folder), replacing it."""
    if dest.exists():
        shutil.rmtree(dest)
    for asset, source in pack.files.items():
        target = dest / asset
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    (dest / "out" / INDEX).write_bytes(pack.library_bytes())


# ---------------------------------------------------------------------------------------------
# The toolchain


@dataclass(frozen=True)
class Tool:
    url: str
    sha256: str
    name: str
    folder: str  # the folder the archive unpacks into, under local/tools/apk


NODE = Tool(
    "https://nodejs.org/dist/v26.14.0/node-v26.14.0-win-x64.zip",
    "3a86e25cddbf8d669289f91130c59ba6b0d4a0f4726a5a1d85f26ea50806920c",
    "node-v26.14.0-win-x64.zip",
    "node-v26.14.0-win-x64",
)
JDK = Tool(
    "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/"
    "OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip",
    "bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2",
    "OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip",
    "jdk-21.0.13.1+2",
)
# Google publishes a SHA-1 for this archive (repository2-3.xml: 967ec3b3...); the SHA-256 was
# taken from the download that matched it.
CMDLINE = Tool(
    "https://dl.google.com/android/repository/commandlinetools-win-17093898_latest.zip",
    "38b020bc7228564ced7ca5657410569f2528e1a64d4987d9a3eb5ca19c2fdf4a",
    "commandlinetools-win-17093898_latest.zip",
    "android-sdk/cmdline-tools/latest",
)
# adb, for `tango apk --install`; under the same licence, so unpacked only once it is accepted
# (Google's SHA-1 7fea85bc...; the SHA-256 from the download that matched it).
PLATFORM_TOOLS = Tool(
    "https://dl.google.com/android/repository/platform-tools_r37.0.3-win.zip",
    "89d108360a3bf2924d3bea837239edaccc22fd6ff5befd3787c4348a9fe4f09d",
    "platform-tools_r37.0.3-win.zip",
    "android-sdk/platform-tools",
)
# The SDK platform and build tools that mobile/android compiles with are installed by Gradle
# itself once the licence is accepted (API 37 for Capacitor 9.1, mobile/android/variables.gradle).
LICENCE = "android-sdk-license"


def apk_tools() -> Path:
    return Path(os.environ.get("TANGO_TOOLS", "local/tools")).resolve() / "apk"


def keys_dir() -> Path:
    return Path(os.environ.get("TANGO_KEYS", "local/keys")).resolve()


def mobile_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "mobile"


def sdk_root() -> Path:
    return apk_tools() / "android-sdk"


def java_home() -> Path:
    return apk_tools() / JDK.folder


def node_home() -> Path:
    return apk_tools() / NODE.folder


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(tool: Tool, log) -> Path:
    import urllib.request

    into = apk_tools()
    into.mkdir(parents=True, exist_ok=True)
    path = into / tool.name
    if path.exists() and _sha256(path) == tool.sha256:
        return path
    log(f"downloading {tool.name}")
    tmp = path.with_suffix(".part")
    request = urllib.request.Request(tool.url, headers={"User-Agent": "tango-sergeant-setup"})
    with urllib.request.urlopen(request) as r, tmp.open("wb") as f:  # noqa: S310 (pinned https)
        shutil.copyfileobj(r, f)
    got = _sha256(tmp)
    if got != tool.sha256:
        tmp.unlink()
        raise ApkError(f"{tool.name}: checksum {got} does not match the pinned {tool.sha256}")
    tmp.replace(path)
    return path


def _unpack(tool: Tool, log) -> Path:
    target = apk_tools() / tool.folder
    if target.exists():
        return target
    archive = _fetch(tool, log)
    log(f"unpacking {tool.name}")
    with zipfile.ZipFile(archive) as z:
        if tool is CMDLINE:
            # The archive's top folder is cmdline-tools/; sdkmanager wants cmdline-tools/latest.
            tmp = apk_tools() / "cmdline-unpack"
            z.extractall(tmp)
            target.parent.mkdir(parents=True, exist_ok=True)
            (tmp / "cmdline-tools").replace(target)
            shutil.rmtree(tmp)
        elif tool is PLATFORM_TOOLS:
            z.extractall(sdk_root())  # its top folder is platform-tools/
        else:
            z.extractall(apk_tools())
    if not target.exists():
        raise ApkError(f"{tool.name} did not unpack into {tool.folder}")
    return target


def system_tools() -> bool:
    """``TANGO_SYSTEM_TOOLS=1``: the machine's own JDK, Node and Android SDK, as a GitHub runner
    has them, instead of the portable ones in local/tools/apk."""
    return os.environ.get("TANGO_SYSTEM_TOOLS") == "1"


def npx() -> Path | str:
    if system_tools():
        return shutil.which("npx") or "npx"
    return node_home() / ("npx.cmd" if os.name == "nt" else "bin/npx")


def gradlew(android: Path) -> list:
    """The Gradle wrapper in ``android`` for this platform, by its full path (Windows does not
    look for a program in the folder it is started in)."""
    return [android / "gradlew.bat"] if os.name == "nt" else ["sh", android / "gradlew"]


def keytool() -> Path | str:
    if system_tools():
        return shutil.which("keytool") or "keytool"
    return java_home() / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")


def tool_env() -> dict[str, str]:
    """The environment every tool runs in: the portable JDK, Node and SDK, Gradle's cache under
    local/tools; nothing from the machine's own PATH comes first. With system tools, the
    machine's own environment as it is."""
    env = dict(os.environ)
    if system_tools():
        return env
    env["JAVA_HOME"] = str(java_home())
    env["ANDROID_HOME"] = env["ANDROID_SDK_ROOT"] = str(sdk_root())
    env["GRADLE_USER_HOME"] = str(apk_tools() / "gradle")
    # Android's own per-user files (and the new `android` tool) stay here, not in the home folder.
    env["ANDROID_USER_HOME"] = str(apk_tools() / "android-user")
    env["npm_config_cache"] = str(apk_tools() / "npm-cache")
    env["PATH"] = os.pathsep.join([str(java_home() / "bin"), str(node_home()), env.get("PATH", "")])
    return env


REPOSITORY = "https://dl.google.com/android/repository/repository2-3.xml"


def licence_text() -> str:
    """The Android SDK licence, from Google's repository index (what sdkmanager shows)."""
    import html
    import re
    import urllib.request

    request = urllib.request.Request(REPOSITORY, headers={"User-Agent": "tango-sergeant-setup"})
    xml = urllib.request.urlopen(request).read().decode("utf-8")  # noqa: S310 (Google, https)
    m = re.search(rf'<license id="{LICENCE}" type="text">(.*?)</license>', xml, re.S)
    if not m:
        raise ApkError("the Android SDK licence was not found in Google's repository index")
    return html.unescape(m.group(1))


def licence_accepted() -> bool:
    return (sdk_root() / "licenses" / LICENCE).exists()


# Our SHA-1 of the licence text -> the fingerprint sdkmanager records for that same text
# (the Android SDK licence of January 16, 2019; seen in sdkmanager's own licence file).
SDK_LICENCE_HASHES = {
    "9002c006f4b8d9a16e715a9fa4df30ddb8abf9d9": "24333f8a63b6825ea9c5514f83c2829b004d1fee",
}


def accept_licence(text: str) -> None:
    """Record the owner's acceptance as sdkmanager does (the SHA-1 of the licence text), so
    Gradle may install the SDK platform and build tools it needs."""
    folder = sdk_root() / "licenses"
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(text.strip().encode("utf-8")).hexdigest()  # noqa: S324 (sdkmanager's format)
    # Gradle checks Google's own fingerprint of the licence, which is not the SHA-1 of the text as
    # the index serves it: the one sdkmanager records for the same text is written with it.
    known = SDK_LICENCE_HASHES.get(digest)
    (folder / LICENCE).write_text(
        "\n" + "\n".join(h for h in (digest, known) if h), encoding="utf-8"
    )


def run(
    args: list,
    cwd: Path | None = None,
    log=print,
    timeout: int = 3600,
    stdin: str | None = None,
    check: bool = True,
) -> str:
    log(f"$ {' '.join(str(a) for a in args)}")
    proc = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=tool_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        input=stdin,
    )
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-40:])
        raise ApkError(f"{Path(str(args[0])).name} failed ({proc.returncode}):\n{tail}")
    return proc.stdout


@dataclass(frozen=True)
class Key:
    props: str  # the file under local/keys/ that names the keystore, alias and password
    keystore: str
    alias: str
    name: str


# The owner's own app; and the store app's upload key, which Google Play knows the store app by.
# The store key also lives in the repository's secrets for the `play` workflow: never the app key.
APP_KEY = Key("signing.json", "tango-sergeant.jks", "tango", "CN=Tango Sergeant")
STORE_KEY = Key(
    "store-signing.json",
    "tango-sergeant-preview-upload.jks",
    "preview",
    "CN=Tango Sergeant preview",
)


def signing(key: Key = APP_KEY) -> dict[str, str]:
    props = keys_dir() / key.props
    if not props.exists():
        raise ApkError(f"no signing key ({key.props}): run `tango apk setup`")
    return json.loads(props.read_text(encoding="utf-8"))


def make_key(log=print, key: Key = APP_KEY) -> bool:
    """A signing key, once, in local/keys/ (never committed; keep a copy). Returns whether it
    was made now."""
    folder = keys_dir()
    if (folder / key.props).exists():
        return False
    folder.mkdir(parents=True, exist_ok=True)
    store = folder / key.keystore
    password = secrets.token_urlsafe(24)
    run(
        [
            keytool(),
            "-genkeypair",
            "-keystore", store,
            "-alias", key.alias,
            "-keyalg", "RSA",
            "-keysize", "4096",
            "-validity", "36500",
            "-storepass", password,
            "-keypass", password,
            "-dname", key.name,
        ],
        log=lambda line: log(line.split(" -storepass")[0] + " (passwords)"),
    )  # fmt: skip
    (folder / key.props).write_text(
        json.dumps({"store": str(store), "alias": key.alias, "password": password}, indent=1),
        encoding="utf-8",
    )
    log(f"made the signing key in {folder}: keep a copy of this folder, or updates stop installing")
    return True


def setup(accept: bool = False, log=print) -> None:
    """Install the toolchain into local/tools/apk/. The SDK licence is the owner's to accept:
    without ``accept`` it is printed and setup stops before the SDK packages."""
    for tool in (JDK, NODE, CMDLINE):
        _unpack(tool, log)
    if not licence_accepted():
        text = licence_text()
        if not accept:
            log(text)
            raise ApkError(
                "the Android SDK licence above is yours to accept: read it, then run "
                "`uv run tango apk setup --accept-licence`"
            )
        accept_licence(text)
        log("Android SDK licence accepted")
    _unpack(PLATFORM_TOOLS, log)
    make_key(log)
    make_key(log, STORE_KEY)
    mobile = mobile_dir()
    if (mobile / "package-lock.json").exists():
        run([node_home() / "npm.cmd", "ci", "--no-audit", "--no-fund"], cwd=mobile, log=log)


def version_code(now: float | None = None) -> int:
    """From the build time, so every build installs over the one before: minutes since 2026."""
    return int(((now if now is not None else time.time()) - 1767225600) // 60)


def build(pack: Pack, install: bool = False, log=print) -> Path:
    """Stage the pack, sync the Capacitor project, build and sign the APK; returns its path. A
    store pack (``collect_store``) builds the separate preview app as an app bundle (.aab)."""
    store = pack.store
    if store and (pack.library.get("builds") or not pack.library.get("preview")):
        raise ApkError("a store build holds the music-free preview only")
    if store and install:
        raise ApkError("the store build goes to Google Play, not over USB")
    mobile = mobile_dir()
    if not (mobile / "node_modules").exists():
        raise ApkError("the app's build tools are not installed: run `tango apk setup`")
    stage(pack, mobile / "www")
    run([npx(), "cap", "sync", "android"], cwd=mobile, log=log)
    key = signing(STORE_KEY if store else APP_KEY)
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    name = time.strftime("%Y-%m-%d") + (f"-{commit}" if commit else "")
    android = mobile / "android"
    run(
        [
            *gradlew(android),
            "--no-daemon",
            "bundleRelease" if store else "assembleRelease",
            f"-PtangoVersionCode={version_code()}",
            f"-PtangoVersionName={name}",
            *(["-PtangoStore=true"] if store else []),
            f"-Pandroid.injected.signing.store.file={key['store']}",
            f"-Pandroid.injected.signing.store.password={key['password']}",
            f"-Pandroid.injected.signing.key.alias={key['alias']}",
            f"-Pandroid.injected.signing.key.password={key['password']}",
        ],
        cwd=android,
        log=lambda line: log(line.split(" -Pandroid.injected")[0] + " (signing options)"),
    )
    outputs = android / "app" / "build" / "outputs"
    built = (
        outputs / "bundle" / "release" / "app-release.aab"
        if store
        else outputs / "apk" / "release" / "app-release.apk"
    )
    if not built.exists():
        raise ApkError(f"gradle finished but there is no {built}")
    target = out_dir().resolve() / "apk" / (AAB_NAME if store else APK_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, target)
    if install:
        adb = apk_tools() / PLATFORM_TOOLS.folder / "adb.exe"
        devices = [
            line
            for line in run([adb, "devices"], log=log).splitlines()[1:]
            if line.endswith("\tdevice")
        ]
        if not devices:
            raise ApkError(
                f"built {target}, but no phone is connected: plug it in by USB with USB "
                "debugging on (and allow this computer on the phone), or copy the APK to it"
            )
        run([adb, "install", "-r", target], log=log)
    return target
