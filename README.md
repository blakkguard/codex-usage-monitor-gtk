# Codex Usage Monitor

Codex Usage Monitor is a small GTK4/libadwaita desktop app that reads your local Codex CLI state from `~/.codex` and shows the current usage windows, thread metadata, and reset timing.

It only reads local SQLite and session files. It does not call OpenAI or consume tokens.

## What it shows

- current model
- 5 hour usage window
- weekly usage window
- reset countdowns
- last updated time
- local thread details in an expandable panel

## Behavior

- Native GTK4/libadwaita desktop window
- Dark, light, and system theme support
- Autostart via a desktop file in `~/.config/autostart`
- Optional keep-above behavior for the usage window
- Horizontal or stacked usage layout
- Refresh reads local state only

## Run

```bash
./run.sh
```

Or start it directly:

```bash
python3 -m codex_usage_widget.gtk_app
```

## Dependencies


Ubuntu:

- `python3`
- `python3-gi`
- `gir1.2-gtk-4.0`
- `gir1.2-adw-1`

Fedora Workstation:

- `python3`
- `python3-gobject`
- `gtk4`
- `libadwaita`

## Notes

- The app expects Codex CLI to have already created its local state under `~/.codex`.
- Autostart and keep-above behavior can be enabled inside the app.
- The icon assets in `icons/` are preserved and referenced by the launcher metadata.
