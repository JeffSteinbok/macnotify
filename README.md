# macnotify

Configurable macOS notifier with per-profile icons.

```sh
macnotify send --profile build-bot --message "Deploy finished" --open https://example.com/run/42
```

## Why use it

Scripts, cron jobs, CI watchers and AI agents often need to get your attention. A plain
`osascript` notification works, but every alert looks the same: a generic Script Editor
icon, no way to tell sources apart at a glance, and nothing happens when you click it.

macnotify gives each source its own identity:

- **Recognizable at a glance.** Each profile has its own icon and name in Notification
  Center, so "Build Bot" and "Slack scanner" don't look identical.
- **Clickable.** A notification can open a URL (the failing build, the Slack thread, the
  dashboard) when clicked.
- **Per-source control in System Settings.** Each profile is a separate app to macOS, so
  you can mute one, make another persistent, or let one through a Focus mode, without
  affecting the rest.
- **One-line calls from any script.** Defaults (title, sound, URL) live in the profile, so
  callers only pass what changes.
- **Nothing personal in your repos.** Profiles and icons live in `~/.config/macnotify`,
  not in the scripts that send notifications.

## How it works

macOS always shows the *sending app's* icon on a notification, so a custom icon needs a
separate app bundle. macnotify builds on
[**growlrrr**](https://github.com/moltenbits/growlrrr), a modern Swift notifier
(`UNUserNotificationCenter`, MIT) that can generate those per-app bundles. macnotify adds:

- **Local profiles** with defaults (`~/.config/macnotify/profiles/<name>.toml|json`).
- **Automatic rebuilds.** Every `send` hashes the profile file plus its icon. When either
  changes, or the profile's app is missing, macnotify rebuilds the app with growlrrr,
  sets the display name, and ad-hoc re-signs it.
- **Quarantine cleanup.** growlrrr copies its own program into each app, both when the
  app is created and whenever `grrr apps update` runs after a growlrrr upgrade. With a
  Homebrew install, each copy inherits macOS's quarantine flag, and Gatekeeper then
  refuses to open the ad-hoc-signed app ("cannot be opened"). Before every send,
  macnotify removes that flag from the profile's app, and only that app.
- **`.icns` icons**, converted with `sips`.
- **`doctor`**, a quick health check.
- **Fallback:** if growlrrr is missing or fails, it falls back to `osascript display notification`.

## Install

Requires macOS, [Homebrew](https://brew.sh) (for growlrrr), and Python 3.11+ (TOML
profiles; JSON profiles work on older Python).

```sh
git clone https://github.com/JeffSteinbok/macnotify.git
cd macnotify
./install.sh     # installs growlrrr with Homebrew if needed, copies macnotify to ~/.local/bin
macnotify doctor
```

Or step by step:

```sh
brew install moltenbits/tap/growlrrr   # provides the `grrr` command (also: make deps)
make install                           # PREFIX=/usr/local to change location
```

Make sure `~/.local/bin` is on your `PATH`. Without growlrrr, macnotify still works but
uses the plain osascript fallback (generic icon, no click URL).

## Profiles

```sh
# Optional: make an icon from an emoji
swift scripts/emoji-icon.swift "🔔" ~/.config/macnotify/icons/build-bot.png "#2C2C2E"

macnotify profile add build-bot --display-name "Build Bot" \
  --icon ~/.config/macnotify/icons/build-bot.png --sound Glass \
  --open-url https://example.com/builds
macnotify profile list
macnotify profile sync build-bot   # rebuild now instead of on next send (--force to always)
macnotify profile remove build-bot # also removes its app bundle
```

Profile format (see [`examples/profiles/example.toml`](examples/profiles/example.toml)):

| Field | Type | Default | |
|---|---|---|---|
| `display_name` | string | file name | Sender name shown on the notification |
| `icon` | path | growlrrr icon | `.png` or `.icns`; relative to the profile file |
| `title` | string | `display_name` | |
| `subtitle` | string | – | |
| `sound` | string | `default` | `default`, `none`, or a `/System/Library/Sounds` name |
| `open_url` | string | – | Opened when the notification is clicked |
| `break_through_dnd` | bool | `false` | Best effort, see below |

JSON profiles use the same keys.

## Sending

```sh
macnotify send --profile NAME [--title T] [--subtitle S] [--message M] [--sound S] [--open URL]
               [--no-fallback] [--dry-run]
```

Command-line flags override the profile's defaults. Pass an empty string (`--subtitle ""`)
to clear a default.

Exit codes: `0` delivered (through growlrrr or the osascript fallback), `1` delivery failed,
`2` profile or usage error.

### Fallback behavior

If `grrr` is missing, its app can't be built, or `grrr send` fails, macnotify prints a
`macnotify: warning: … falling back to osascript` line on stderr and sends the notification
with `osascript`. The fallback keeps title, subtitle, message and sound, **but uses a
generic icon and clicking it does nothing** (the click URL is lost). Use `--no-fallback`
to make it fail with exit code 1 instead.

## First-run permission (once per profile)

Each profile is its own app (`~/.growlrrr/apps/macnotify-<name>.app`, bundle id
`com.moltenbits.growlrrr.macnotify-<name>`). macOS asks permission per app, so the first
notification from a new profile shows an **"Allow notifications?"** prompt. Click **Allow**.
If you missed it, open **System Settings → Notifications**, find the profile's display name,
and turn on *Allow notifications*. For notifications that stay on screen until dismissed, set
the style to **Persistent**.

Changing a profile's icon rebuilds and re-signs its app. macOS usually keeps the permission,
but if notifications stop, check that settings page again.

## Do Not Disturb / Focus

macOS doesn't let ad-hoc-signed tools send time-sensitive notifications (that needs an
Apple entitlement), so `break_through_dnd` can't force a notification through. Instead,
allow the profile's app in **System Settings → Focus → (each Focus) → Allowed Apps**.
`macnotify doctor` reminds you for every profile with `break_through_dnd = true`.

## Development

```sh
make test      # unittest, no network or notifications
```

For isolated testing, `MACNOTIFY_CONFIG_DIR`, `MACNOTIFY_STATE_DIR` and `MACNOTIFY_GRRR`
override the config directory, the state directory and the growlrrr binary.

## License

MIT
