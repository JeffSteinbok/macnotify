#!/usr/bin/env python3
"""macnotify - profile-based macOS notifications with per-profile icons.

Thin wrapper around growlrrr (https://github.com/moltenbits/growlrrr). Profiles
live locally in ~/.config/macnotify/profiles/<name>.toml|json. On each send the
profile + icon are hashed; if they changed (or the growlrrr app is missing) the
per-profile app bundle is rebuilt automatically. If growlrrr is unavailable or
fails, falls back to osascript (generic icon, no click action).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

__version__ = "0.1.0"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
PROFILE_EXTS = (".toml", ".json")
KNOWN_FIELDS = {
    "display_name",
    "icon",
    "title",
    "subtitle",
    "sound",
    "open_url",
    "break_through_dnd",
}
APP_PREFIX = "macnotify-"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


class ProfileError(Exception):
    pass


def config_dir() -> Path:
    return Path(os.environ.get("MACNOTIFY_CONFIG_DIR", "~/.config/macnotify")).expanduser()


def profiles_dir() -> Path:
    return config_dir() / "profiles"


def state_dir() -> Path:
    default = "~/Library/Application Support/macnotify"
    return Path(os.environ.get("MACNOTIFY_STATE_DIR", default)).expanduser() / "state"


def grrr_bin() -> str | None:
    override = os.environ.get("MACNOTIFY_GRRR")
    if override:
        return override if Path(override).exists() or shutil.which(override) else None
    return shutil.which("grrr") or shutil.which("growlrrr")


@dataclass
class Profile:
    name: str
    path: Path
    display_name: str = ""
    icon: Path | None = None
    title: str = ""
    subtitle: str = ""
    sound: str = "default"
    open_url: str = ""
    break_through_dnd: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def app_id(self) -> str:
        return APP_PREFIX + self.name


def validate_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise ProfileError(
            f"invalid profile name {name!r}: use lowercase letters, digits, '-' or '_'"
        )


def find_profile_file(name: str) -> Path:
    validate_name(name)
    for ext in PROFILE_EXTS:
        candidate = profiles_dir() / f"{name}{ext}"
        if candidate.exists():
            return candidate
    raise ProfileError(f"profile {name!r} not found in {profiles_dir()}")


def parse_profile(path: Path) -> Profile:
    """Parse and validate a profile file (TOML or JSON)."""
    path = Path(path)
    name = path.stem
    validate_name(name)
    try:
        if path.suffix == ".toml":
            if tomllib is None:
                raise ProfileError("TOML profiles need Python 3.11+; use JSON instead")
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        elif path.suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            raise ProfileError(f"unsupported profile type: {path.suffix}")
    except (ValueError, OSError) as exc:
        if isinstance(exc, ProfileError):
            raise
        raise ProfileError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"{path}: top level must be a table/object")

    profile = Profile(name=name, path=path)
    for key in sorted(set(data) - KNOWN_FIELDS):
        profile.warnings.append(f"unknown field {key!r} ignored")

    for key in ("display_name", "title", "subtitle", "sound", "open_url"):
        if key in data:
            value = data[key]
            if not isinstance(value, str):
                raise ProfileError(f"{path}: {key} must be a string")
            setattr(profile, key, value)
    if "break_through_dnd" in data:
        if not isinstance(data["break_through_dnd"], bool):
            raise ProfileError(f"{path}: break_through_dnd must be true or false")
        profile.break_through_dnd = data["break_through_dnd"]
    if "icon" in data and data["icon"]:
        if not isinstance(data["icon"], str):
            raise ProfileError(f"{path}: icon must be a string path")
        icon = Path(data["icon"]).expanduser()
        if not icon.is_absolute():
            icon = (path.parent / icon).resolve()
        if icon.suffix.lower() not in (".png", ".icns"):
            raise ProfileError(f"{path}: icon must be a .png or .icns file")
        profile.icon = icon

    profile.display_name = profile.display_name or name
    profile.title = profile.title or profile.display_name
    if profile.open_url and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", profile.open_url):
        raise ProfileError(f"{path}: open_url must be a URL with a scheme (e.g. https://)")
    return profile


def load_profile(name: str) -> Profile:
    return parse_profile(find_profile_file(name))


def list_profiles() -> list[Path]:
    d = profiles_dir()
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir() if p.suffix in PROFILE_EXTS and p.is_file())


# --- rebuild-on-change -----------------------------------------------------


def profile_hash(profile: Profile) -> str:
    """Hash of the profile file plus the icon bytes. Changes trigger a rebuild."""
    h = hashlib.sha256()
    h.update(profile.path.read_bytes())
    h.update(b"\0")
    if profile.icon and profile.icon.exists():
        h.update(profile.icon.read_bytes())
    return h.hexdigest()


def state_file(profile: Profile) -> Path:
    return state_dir() / f"{profile.name}.json"


def read_state(profile: Profile) -> dict:
    try:
        return json.loads(state_file(profile).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(profile: Profile, digest: str, app_path: str) -> None:
    sf = state_file(profile)
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text(json.dumps({"hash": digest, "app_path": app_path}, indent=2), encoding="utf-8")


def needs_rebuild(profile: Profile, installed_apps: dict[str, dict]) -> bool:
    if profile.app_id not in installed_apps:
        return True
    return read_state(profile).get("hash") != profile_hash(profile)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def grrr_apps(grrr: str) -> dict[str, dict]:
    res = run([grrr, "apps", "list", "--json"])
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "grrr apps list failed")
    try:
        return {a["name"]: a for a in json.loads(res.stdout or "[]")}
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"unexpected 'grrr apps list' output: {exc}") from exc


def _icon_png(profile: Profile, workdir: Path) -> Path | None:
    if profile.icon is None:
        return None
    if not profile.icon.exists():
        raise ProfileError(f"icon not found: {profile.icon}")
    if profile.icon.suffix.lower() == ".png":
        return profile.icon
    out = workdir / "icon.png"
    res = run(["sips", "-s", "format", "png", str(profile.icon), "--out", str(out)])
    if res.returncode != 0:
        raise RuntimeError(f"could not convert icon: {res.stderr.strip()}")
    return out


def _set_display_name(app_path: str, display_name: str) -> str | None:
    """Show the profile's display name as the notification sender. Best effort."""
    plist = Path(app_path) / "Contents" / "Info.plist"
    for key in ("CFBundleDisplayName", "CFBundleName"):
        res = run(["plutil", "-replace", key, "-string", display_name, str(plist)])
        if res.returncode != 0:
            return f"could not set {key}: {res.stderr.strip()}"
    res = run(["codesign", "--force", "--deep", "-s", "-", app_path])
    if res.returncode != 0:
        return f"codesign failed: {res.stderr.strip()}"
    return None


def clear_quarantine(app_path: str) -> None:
    # grrr copies its own binary into each app bundle, on `apps add` and again on
    # `apps update` (run after growlrrr upgrades). If growlrrr came from a Homebrew cask,
    # each copy inherits com.apple.quarantine, and Gatekeeper refuses to open the
    # ad-hoc-signed bundle ("cannot be opened"). Clear it on every send, not just rebuilds.
    if app_path:
        run(["xattr", "-dr", "com.apple.quarantine", app_path])


def sync_app(profile: Profile, grrr: str, force: bool = False) -> bool:
    """Ensure the growlrrr app for this profile matches. Returns True if rebuilt."""
    apps = grrr_apps(grrr)
    if not force and not needs_rebuild(profile, apps):
        clear_quarantine(apps.get(profile.app_id, {}).get("path", ""))
        return False
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [grrr, "apps", "add", "--appId", profile.app_id]
        icon = _icon_png(profile, Path(tmp))
        if icon:
            cmd += ["--appIcon", str(icon)]
        res = run(cmd)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "grrr apps add failed")
    app_path = grrr_apps(grrr).get(profile.app_id, {}).get("path", "")
    clear_quarantine(app_path)
    if app_path and profile.display_name != profile.app_id:
        warning = _set_display_name(app_path, profile.display_name)
        if warning:
            print(f"macnotify: warning: {warning}", file=sys.stderr)
    write_state(profile, profile_hash(profile), app_path)
    return True


# --- sending ---------------------------------------------------------------


@dataclass
class Message:
    title: str
    subtitle: str
    message: str
    sound: str
    open_url: str


def build_message(profile: Profile, args: argparse.Namespace) -> Message:
    def pick(cli, default):
        return default if cli is None else cli

    return Message(
        title=pick(args.title, profile.title),
        subtitle=pick(args.subtitle, profile.subtitle),
        message=pick(args.message, ""),
        sound=pick(args.sound, profile.sound),
        open_url=pick(args.open, profile.open_url),
    )


def grrr_send_cmd(grrr: str, profile: Profile, msg: Message) -> list[str]:
    cmd = [grrr, "send", "--appId", profile.app_id]
    if msg.title:
        cmd += ["--title", msg.title]
    if msg.subtitle:
        cmd += ["--subtitle", msg.subtitle]
    if msg.sound:
        cmd += ["--sound", msg.sound]
    if msg.open_url:
        cmd += ["--open", msg.open_url]
    cmd += ["--", msg.message or " "]
    return cmd


def _applescript_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def osascript_cmd(msg: Message) -> list[str]:
    script = f"display notification {_applescript_str(msg.message or ' ')}"
    script += f" with title {_applescript_str(msg.title or 'macnotify')}"
    if msg.subtitle:
        script += f" subtitle {_applescript_str(msg.subtitle)}"
    if msg.sound and msg.sound not in ("none", "default"):
        script += f" sound name {_applescript_str(msg.sound)}"
    return ["osascript", "-e", script]


def send(profile: Profile, msg: Message, allow_fallback: bool = True) -> int:
    grrr = grrr_bin()
    error = "growlrrr (grrr) not found; install with: brew install moltenbits/tap/growlrrr"
    if grrr:
        try:
            sync_app(profile, grrr)
            res = run(grrr_send_cmd(grrr, profile, msg), timeout=30)
            if res.returncode == 0:
                return EXIT_OK
            error = res.stderr.strip() or res.stdout.strip() or f"grrr exited {res.returncode}"
        except (RuntimeError, ProfileError, OSError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
    if not allow_fallback:
        print(f"macnotify: error: {error}", file=sys.stderr)
        return EXIT_FAILED
    print(
        f"macnotify: warning: {error}; falling back to osascript "
        "(generic icon, no click action)",
        file=sys.stderr,
    )
    res = run(osascript_cmd(msg), timeout=30)
    if res.returncode != 0:
        print(f"macnotify: error: osascript fallback failed: {res.stderr.strip()}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


# --- commands --------------------------------------------------------------


def cmd_send(args) -> int:
    profile = load_profile(args.profile)
    for w in profile.warnings:
        print(f"macnotify: warning: {profile.path.name}: {w}", file=sys.stderr)
    msg = build_message(profile, args)
    if args.dry_run:
        grrr = grrr_bin() or "grrr"
        print(json.dumps({"profile": asdict(profile) | {"path": str(profile.path), "icon": str(profile.icon)},
                          "message": asdict(msg), "grrr": grrr_send_cmd(grrr, profile, msg)},
                         indent=2, default=str, ensure_ascii=False))
        return EXIT_OK
    return send(profile, msg, allow_fallback=not args.no_fallback)


def render_toml(fields: dict) -> str:
    lines = []
    for key, value in fields.items():
        if isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        else:
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def cmd_profile_add(args) -> int:
    validate_name(args.name)
    profiles_dir().mkdir(parents=True, exist_ok=True)
    existing = [profiles_dir() / f"{args.name}{e}" for e in PROFILE_EXTS]
    if any(p.exists() for p in existing) and not args.force:
        raise ProfileError(f"profile {args.name!r} already exists (use --force to overwrite)")
    fields = {"display_name": args.display_name or args.name}
    if args.icon:
        icon = Path(args.icon).expanduser().resolve()
        if not icon.exists():
            raise ProfileError(f"icon not found: {icon}")
        fields["icon"] = str(icon)
    for key in ("title", "subtitle", "sound", "open_url"):
        value = getattr(args, key)
        if value:
            fields[key] = value
    if args.break_through_dnd:
        fields["break_through_dnd"] = True
    for p in existing:
        p.unlink(missing_ok=True)
    path = profiles_dir() / f"{args.name}.toml"
    path.write_text(render_toml(fields), encoding="utf-8")
    parse_profile(path)
    print(f"Created {path}")
    return EXIT_OK


def cmd_profile_list(args) -> int:
    rows = []
    for path in list_profiles():
        try:
            p = parse_profile(path)
            rows.append({"name": p.name, "display_name": p.display_name,
                         "icon": str(p.icon or ""), "sound": p.sound,
                         "open_url": p.open_url, "path": str(path)})
        except ProfileError as exc:
            rows.append({"name": path.stem, "error": str(exc), "path": str(path)})
    if args.json:
        print(json.dumps(rows, indent=2))
    elif not rows:
        print(f"No profiles in {profiles_dir()}")
    else:
        for r in rows:
            detail = f"ERROR: {r['error']}" if "error" in r else f"{r['display_name']}  ({r['path']})"
            print(f"{r['name']:<20} {detail}")
    return EXIT_OK


def cmd_profile_remove(args) -> int:
    path = find_profile_file(args.name)
    profile = Profile(name=args.name, path=path)
    path.unlink()
    state_file(profile).unlink(missing_ok=True)
    grrr = grrr_bin()
    if grrr:
        run([grrr, "apps", "remove", profile.app_id, "--force"])
    print(f"Removed profile {args.name!r}")
    return EXIT_OK


def cmd_profile_sync(args) -> int:
    grrr = grrr_bin()
    if not grrr:
        raise ProfileError("growlrrr (grrr) not found")
    rebuilt = sync_app(load_profile(args.name), grrr, force=args.force)
    print("rebuilt" if rebuilt else "up to date")
    return EXIT_OK


def cmd_doctor(args) -> int:
    ok = True

    def report(good: bool, text: str, hint: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"{'✓' if good else '✗'} {text}" + (f"\n    → {hint}" if hint and not good else ""))

    report(sys.platform == "darwin", f"macOS ({sys.platform})")
    report(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}",
           "TOML profiles need Python 3.11+; JSON profiles still work")
    grrr = grrr_bin()
    report(bool(grrr), f"growlrrr: {grrr or 'not found'}",
           "brew install moltenbits/tap/growlrrr (sends will fall back to osascript)")
    apps = {}
    if grrr:
        ver = run([grrr, "--version"]).stdout.strip()
        print(f"    version {ver}")
        try:
            apps = grrr_apps(grrr)
        except RuntimeError as exc:
            report(False, f"grrr apps list: {exc}")
    report(shutil.which("osascript") is not None, "osascript fallback available")
    paths = list_profiles()
    report(bool(paths), f"profiles dir: {profiles_dir()} ({len(paths)} profile(s))",
           "create one with: macnotify profile add <name> --icon <png>")
    for path in paths:
        try:
            p = parse_profile(path)
        except ProfileError as exc:
            report(False, f"profile {path.name}: {exc}")
            continue
        for w in p.warnings:
            print(f"    ! {path.name}: {w}")
        if p.icon and not p.icon.exists():
            report(False, f"profile {p.name}: icon missing: {p.icon}")
            continue
        if grrr:
            synced = not needs_rebuild(p, apps)
            print(f"  • {p.name}: app {p.app_id} "
                  f"{'in sync' if synced else 'will be rebuilt on next send'}")
            app_path = apps.get(p.app_id, {}).get("path")
            if app_path:
                q = run(["xattr", "-r", "-p", "com.apple.quarantine", app_path])
                report(not q.stdout.strip(), f"{p.name}: app not quarantined",
                       f"run: macnotify profile sync {p.name} (or just send; it clears this)")
        if p.break_through_dnd:
            print(f"    ! {p.name}: break_through_dnd is best effort. Add the app "
                  f"'{p.display_name}' to System Settings → Focus → (each Focus) → Allowed Apps.")
    return EXIT_OK if ok else EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="macnotify", description=__doc__.splitlines()[0])
    ap.add_argument("--version", action="version", version=f"macnotify {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    s = sub.add_parser("send", help="send a notification using a profile")
    s.add_argument("--profile", "-p", required=True)
    s.add_argument("--title", "-t")
    s.add_argument("--subtitle", "-s")
    s.add_argument("--message", "-m")
    s.add_argument("--sound")
    s.add_argument("--open", metavar="URL", help="URL to open when clicked")
    s.add_argument("--no-fallback", action="store_true", help="fail instead of using osascript")
    s.add_argument("--dry-run", action="store_true", help="print what would be sent")
    s.set_defaults(func=cmd_send)

    p = sub.add_parser("profile", help="manage local profiles")
    psub = p.add_subparsers(dest="profile_command", required=True)
    pa = psub.add_parser("add", help="create a profile")
    pa.add_argument("name")
    pa.add_argument("--display-name")
    pa.add_argument("--icon", help="PNG or ICNS icon path")
    pa.add_argument("--title")
    pa.add_argument("--subtitle")
    pa.add_argument("--sound")
    pa.add_argument("--open-url")
    pa.add_argument("--break-through-dnd", action="store_true")
    pa.add_argument("--force", action="store_true")
    pa.set_defaults(func=cmd_profile_add)
    pl = psub.add_parser("list", help="list profiles")
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_profile_list)
    pr = psub.add_parser("remove", help="remove a profile and its app")
    pr.add_argument("name")
    pr.set_defaults(func=cmd_profile_remove)
    ps = psub.add_parser("sync", help="rebuild the profile's app if it changed")
    ps.add_argument("name")
    ps.add_argument("--force", action="store_true")
    ps.set_defaults(func=cmd_profile_sync)

    d = sub.add_parser("doctor", help="check setup")
    d.set_defaults(func=cmd_doctor)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ProfileError as exc:
        print(f"macnotify: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except RuntimeError as exc:
        print(f"macnotify: error: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
