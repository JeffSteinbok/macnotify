# macnotify

Configurable macOS notifier with per-profile icons.

```sh
macnotify send --profile build-bot --message "Deploy finished" --open https://example.com/run/42
```

Each **profile** is a small local file with a name, icon, default title/subtitle/sound,
and an optional click URL. Each profile gets its own tiny app bundle, so its notifications
show **its own icon and name** in Notification Center. Clicking a notification opens the URL.

## Why this exists (and what it builds on)

macOS always shows the *sending app's* icon on a notification. You can't set an icon per
notification, so a custom icon needs a separate app bundle. Existing tools checked
(December 2026):

| Tool | Per-sender icon | Click → URL | Notes |
|---|---|---|---|
| [terminal-notifier](https://github.com/julienXX/terminal-notifier) | ✗ (`-appIcon`/`-sender` broken on modern macOS) | ✓ | Uses deprecated `NSUserNotification` |
| [alerter](https://github.com/vjeantet/alerter) | ✗ (same issue) | actions | terminal-notifier fork |
| [yo](https://github.com/sheagcraig/yo) | only by rebuilding in Xcode | ✓ | Inactive since 2024 |
| [herald](https://github.com/mdsakalu/herald) | ✗ single app icon | ✓ | Modern `UNUserNotificationCenter` |
| [growlrrr](https://github.com/moltenbits/growlrrr) | ✓ `grrr apps add --appIcon` | ✓ `--open` | Modern, MIT, maintained |

**growlrrr** already does the hard part: a Swift `UNUserNotificationCenter` app that
generates per-app bundles. macnotify is a thin layer on top of it and adds:

- **Local profiles** with defaults (`~/.config/macnotify/profiles/<name>.toml|json`). They
  stay on your machine and are never part of this repo.
- **Automatic rebuilds.** Every `send` hashes the profile file plus its icon. When either
  changes, or the profile's app is missing, macnotify re-runs `grrr apps add`, removes the
  Homebrew quarantine flag the app inherits (otherwise Gatekeeper blocks it with a
  "cannot be opened" prompt), sets the app's display name, and ad-hoc re-signs it
  (`codesign --force --deep -s -`).
- **`.icns` icons**, converted with `sips`.
- **`doctor`**, a quick health check.
- **Fallback:** if growlrrr is missing or fails, it falls back to `osascript display notification`.

## Install

Requires macOS and Python 3.11+ (TOML profiles; JSON profiles work on older Python).

```sh
git clone https://github.com/JeffSteinbok/macnotify.git
cd macnotify
./install.sh            # brew installs growlrrr if needed, copies macnotify to ~/.local/bin
# or: make deps && make install   (PREFIX=/usr/local to change location)
macnotify doctor
```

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
