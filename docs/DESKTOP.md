# Optional desktop haptics

Kando behavior stays unchanged unless configured otherwise. Notifications and KDE integration default off, and each KDE event defaults off. The existing daemon, user service and HID++ connection handle every source. No new daemon, GUI, remapping, host packages, Flatpak permissions, or udev rules are needed.

## Setup

Use a checkout of the version containing these modules. Create isolated dependencies:

```sh
./setup.sh --desktop
```

This adds the optional MIT-licensed `dbus-fast` library, built in pure-Python mode, to `.venv`. It does not install or change a running service. Python 3.11+ is required. Retain your existing configuration, or copy the fully commented `config.example.toml` to a new file. Do not overwrite an existing file without reviewing it.

A minimal addition to a legacy configuration enables notification haptics and application switching:

```toml
[notifications]
enabled = true

[kde]
enabled = true

[kde.events.application_switch]
enabled = true
waveform = "sharp-state-change"
```

Check and try it without touching hardware:

```sh
.venv/bin/python kando_haptics.py --config config.toml check-config
.venv/bin/python kando_haptics.py --config config.toml --dry-run --seconds 60 run
```

Dry-run still temporarily registers desktop observers, but never opens hidraw or takes the playback lock. Only one KDE observer can own the project's bus name at a time. Stop an already-enabled desktop observer before starting another.

For an installed user service, update its source/dependencies only when you intend to deploy the new version, then restart it. Keep one playback instance at a time; the original per-user lock remains enforced. `setup.sh` alone does not activate any feature.

## Configuration rules

See `config.example.toml` for every available option. Sections are `[hardware]`, `[playback]`, `[kando]`, `[notifications]`, and `[kde]`. Original top-level options and `[effects]` remain supported. Mixing the same option in old and new forms is rejected rather than silently overriding it.

Each event rule supports `enabled`, `waveform` OR `pattern`, `cooldown_ms`, `priority`, `max_age_ms`, and `exclude_apps`. A pattern contains 1–8 pulses. The first delay is zero; subsequent delays follow the preceding pulse's acknowledgment. The entire sequence expires relative to the original event time. Configured delays plus actual playback time may exhaust that lifetime; remaining pulses then disappear. No artificial duration or strength is written to the mouse.

Unknown names, invalid types/ranges, conflicting options and malformed patterns fail configuration validation with the relevant key. Waveforms known by name but unsupported by the actual mouse are checked at playback; the whole pattern is skipped with a rate-bounded warning. `check-config` does not open the mouse and therefore cannot verify its capability mask.

Higher priorities win. Defaults are selection 80, other Kando events 70, KDE 40 and notifications 20. One pending job per source prevents bursts becoming long queues. Incoming higher-priority feedback discards the tail of a lower-priority active pattern. An in-flight hardware command or already-started firmware waveform cannot be cancelled. Global pulse spacing is always enforced, including preemption.

## Notifications and privacy

The KDE server must expose `org.kde.NotificationManager.RegisterWatcher`; the observer registers itself and unregisters on shutdown. No system notification name is claimed and no session-bus monitoring/eavesdropping policy is added. Failure disables/retries only this observer.

App identity is the notification's `desktop-entry` hint if present, otherwise its app name. Matching is exact and case-insensitive. These identifiers come from applications; they are not security identities. A nonempty allowlist permits only listed apps; blocklist wins. Selection precedence is app rule, then urgency rule, then default. A disabled or excluded rule never falls back to another one. App overrides inherit the notification default, not urgency overrides.

Urgency is low, normal or critical. A malformed/missing hint defaults to normal. Replacements are silent by default. Global burst cooldown and per-app/event cooldown suppress repetitive traffic; this intentionally can coalesce different notifications from the same application. No body/title matching, retention, hashing or logging is performed. The D-Bus library necessarily decodes the incoming message in memory; only metadata is retained by the bridge.

`respect_dnd=true` reads KDE's `Inhibited` property, follows its change signals, clears scheduled notifications when inhibited, and suppresses notification haptics if the value is unknown. It suppresses critical notifications too; it does not copy KDE's optional critical-notification DND bypass. DND changes do not suppress Kando or KDE focus feedback. Disabling respect_dnd explicitly allows notification haptics even when the DND state is unavailable.

Watcher delivery is **not proof of a visible popup**. KDE forwards server-processed freedesktop notifications regardless of several presentation filters. Per-app popup restrictions, lock-screen rules, low-priority suppression and presentation timing are not completely available through this interface. Portal, job and internal notifications may use paths that are not forwarded. There is no polling or private Plasma configuration parsing to guess presentation state.

## KDE event semantics

- `window_focus`: different normal/dialog window, using opaque KWin window ID. Same window callbacks are ignored.
- `application_switch`: app identifier changes. When enabled, takes precedence over `window_focus` for that activation, including when its rule is excluded or cooling down. No double pulse for the two meanings of one activation.
- `monitor_switch`: pointer crosses an output boundary. Does not mean moving a window or keyboard focus to another monitor.
- `desktop_switch`: active virtual desktop changes. No desktop names are collected.
- `tile` / `untile`: association with a KWin quick/custom tile changes. Does not cover every resize, edge alignment, or third-party tiler operation.
- `maximize` / `restore`: maximization mode changes, including horizontal/vertical/full; restore means back to unmaximized, not unminimized.

Kando's application identifiers are excluded by default to avoid feedback for temporary menu-overlay focus. Exclusions preserve the last real application, preventing an extra pulse when returning from an excluded overlay. KWin scripts use `desktopFileName`, falling back to resourceClass, never window titles. If two windows report the same app ID, they are considered the same app; a changed/inaccurate ID from an application can affect classification.

Startup establishes a baseline without a pulse. Unsupported optional signals are reported and not emulated with geometry guesses. Tile/maximize capability detection needs a normal window to inspect; a session starting with no windows may initially report them unavailable, but newly added windows are still attached when the API exists. Independent state changes during one desktop action can each be eligible (for example untile plus maximize); disable unwanted categories or increase cooldowns if that feels excessive.

## KWin setup, cleanup and removal

No package installation or persistent KWin configuration change is required. With `[kde].enabled=true`, the daemon writes a private temporary script beneath `$XDG_RUNTIME_DIR`, loads it under `kando-haptics-desktop`, and runs only that script ID. Its callbacks are accepted only from the current unique owner of `org.kde.KWin`. The interface accepts bounded event strings, not arbitrary effects or commands. KWin owner changes trigger observer reconnection.

Normal shutdown unloads the named script, drops the bus name, and removes the temporary directory. A hard kill/power loss can leave a loaded script until the next daemon start or KWin session exit; a restart first unloads only our stale script. Runtime files are normally cleared at logout. No unrelated KWin scripts are touched.

To disable KDE integration, set `enabled=false` in `[kde]` and restart the service. To stop everything:

```sh
systemctl --user disable --now kando-haptics.service
```

If the process was forcibly killed and the script remains loaded, explicitly unload only it:

```sh
busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting unloadScript s kando-haptics-desktop
```

Notification watchers are also automatically removed by KDE when their bus connection disappears. Disabling `[notifications]` and restarting the service removes that observer. The original Kando-only installation requires no optional dependency.

## Troubleshooting and validation

`journalctl --user -u kando-haptics.service -f` reports connections, event categories, waveform IDs, and acknowledgment timings; it never prints notification contents or app/window titles. Missing D-Bus dependency, unsupported KDE API, unknown DND state, or duplicate observer ownership is isolated from Kando playback. Retry loops use bounded backoff, not event polling.

Run Python tests with `python -m unittest discover -s tests -v`. Optional D-Bus integration tests require `dbus-fast` and an existing `dbus-daemon`, and start a private disposable bus rather than touching the session bus. `node tests/test_kwin_script.js kwin_observer.js` checks the actual script against KWin API fixtures; Node is test-only, not a desktop observer runtime dependency.

See [research and attribution](RESEARCH.md) and [validation results](../VALIDATION.md). Automated acknowledgments never establish physical feel, and mocked compositor tests are distinguished from live desktop observations.
