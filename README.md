This app was created with Codex under the direction of Blakkguard.

# Codex Usage Monitor

Codex Usage Monitor is a small GTK4/libadwaita desktop app that reads your local Codex CLI state from `~/.codex` and shows weekly usage, thread metadata, and reset timing.

It only reads local SQLite and session files. It does not call OpenAI or consume tokens.

## What it shows

- current model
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

Install Python 3, PyGObject, GTK 4, and libadwaita using your system’s package manager. Python must be able to import `gi` and load both the GTK 4 and libadwaita 1 introspection namespaces.

From the repository root, start the app:

```bash
./run.sh
```

Or start it directly:

```bash
python3 -m codex_usage_widget.gtk_app
```

## Notes

- The app expects Codex CLI to have already created its local state under `~/.codex`.
- Autostart and keep-above behavior can be enabled inside the app.
- The icon assets in `icons/` are preserved and referenced by the launcher metadata.
