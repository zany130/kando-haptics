# Desktop haptics research and design decisions

Inspected December 3, 2026, before implementation. This is source inspection, not an execution or comprehensive security audit of the upstream programs. Repositories were cloned with commit history; implementation paths, dependency manifests, license statements, and relevant historical changes were read. No upstream project was installed or run on the desktop.

## Selected approach

Keep our original HID++ transport, add strict rule parsing and a small central scheduler, and feed it from independent observers. Do not import any other mouse manager or hardware backend.

For notifications, use KDE's existing `org.kde.NotificationManager.RegisterWatcher` interface. The current desktop exposes this API, and the official server implementation forwards structured notifications to `/NotificationWatcher`. It is narrower than eavesdropping on incoming session-bus method calls. All notification fields arrive as part of the protocol, but only the application identity, urgency, replacement ID, and notification ID enter policy processing. Titles, bodies, actions, and icon data are never retained or logged. This remains KDE-specific; there is deliberately no text-parsing or bus-monitor fallback.

For desktop events, use KWin's scripting API, a temporary named script, and authenticated-by-bus-owner D-Bus callbacks. Send only event names, opaque window IDs and application identifiers. No caption fallback, no polling, no XWayland focus assumptions. Python distinguishes same-app window focus from application switching and schedules at most one of those events per activation.

## lukasfri/mx4notifications

Inspected [694928e5c6952acf61541d5bec2142e40be9c1e0](https://github.com/lukasfri/mx4notifications/tree/694928e5c6952acf61541d5bec2142e40be9c1e0), specifically `src/watch.py`, `src/mx_master_4.py`, `pyproject.toml`, and `LICENSE`. History includes the notification implementation in `092f635` and inherited Hyprland origins.

MIT license, retaining Myrik's 2025 copyright. Python dependencies include `hid`, dbus-python and PyGObject, though the notification loop itself uses the `dbus-monitor` executable. It triggers on the textual Notify header and performs synchronous HID playback. The hardware helper fixes the haptic index and treats USB interface number as device index.

There is no app filtering, urgency-aware decision, DND integration, replacement handling, event scheduling, or compositor integration in this watcher. Debug logging prints all monitored lines, including potential private notification content. No robust receiver/observer reconnection is present. Useful as a minimal demonstration of the event source, unsuitable as our implementation.

## ncr/mx-master-4-haptic

Inspected [6f51353b836ac4ba03af9bd1862b97cf460bbb21](https://github.com/ncr/mx-master-4-haptic/tree/6f51353b836ac4ba03af9bd1862b97cf460bbb21): the complete `mx4haptic.py`, README license declaration, initial implementation `7337d69`, and the final error-handling change `6f51353`.

The README declares MIT, but this snapshot does not contain a standalone license text. No code was copied. Uses Python `hid`, optional `dbus-monitor`, and the standard-library HTTP server. It discovers the haptic feature and waveform mask, but opens the first matching vendor interface, uses interface number as receiver slot, assigns software ID zero, and accepts responses based only on device number. The `play` command now returns success for HID/OSError failures, which can conceal a failed test.

Notifications are header-triggered with one fixed waveform; no app/urgency/DND policy or multi-source scheduler. Its HTTP interface and intensity writes are outside our scope. Preserve our stricter hardware discovery and response validation instead.

## Physics-of-Data/mx4-haptic-linux

Inspected [e4dd1285deb4cd0e0c4c91f9c13f28f98ceacfd8](https://github.com/Physics-of-Data/mx4-haptic-linux/tree/e4dd1285deb4cd0e0c4c91f9c13f28f98ceacfd8): `src/watch.py`, `src/demo.py`, `pyproject.toml`, autostart and Makefile. Read the app-blocklist change `ce8298e`, app-pattern addition `f7aa777`, and autostart-fix history.

No explicit license grant was found in this snapshot; no code was copied. No Python package dependencies are declared, but runtime depends on `dbus-monitor` and Solaar CLI. App-specific maps, muted-app sets, and urgency maps are useful configuration ideas.

Confirmed implementation weakness: playback happens on the first string argument (app name) and sets `in_notify_call` false before the urgency hints arrive. Thus the apparent urgency support does not select urgency correctly in normal Notify messages. Each synchronous Solaar invocation also blocks reading subsequent notifications and can accumulate stale work. There is no DND, replacement or burst handling. Reject text parsing and CLI playback; retain the concept of explicit app/urgency precedence with typed input.

## UsiDiamond/mx-master-4-linux-desktop

Inspected [faa80a5e44bc18fa77bb1c4de543ff8506219a1c](https://github.com/UsiDiamond/mx-master-4-linux-desktop/tree/faa80a5e44bc18fa77bb1c4de543ff8506219a1c): `daemon/mx4d/sources/notifications.py`, `sources/focus.py`, `sources/sounds.py`, `haptics.py`, `config.py`, `daemon.py`, KWin `main.js`, daemon dependency documentation, tests inventory, and license. Reviewed initial implementation `d295d57` and documentation correction `faa80a5`.

MIT, copyright UsiDiamond 2026. Larger daemon/UI project with Python dbus/GLib, optional Xlib, raw HID, Qt/C++ overlay and configuration UI. Typed notification monitoring uses a private D-Bus connection, correctly recognizing that BecomeMonitor must not be applied to the daemon's service connection. The fallback parser waits for the next method-call header to flush the previous notification, delaying a lone notification, and loses the app identity in its emitted event. Its stop path documents libdbus teardown fragility.

KWin forwards a resource class, with a caption fallback that we reject for privacy and unstable identity. X11 focus cannot cover all native Wayland windows. Haptics have lock-based debounce and waveform gating, but can substitute a different waveform; we explicitly reject unsupported configured patterns instead. Quiet hours are a local setting, not proof of synchronized KDE DND. Its broad D-Bus hardware-control/remapping scope is unnecessary here. Use the small KWin event-forwarding architecture, independently implemented against KDE APIs, without copying its code.

## JuhLabs/juhradial-mx

Inspected [35abe9a793d67d1c8336f2df4ae57b3bbd0523e0](https://github.com/JuhLabs/juhradial-mx/tree/35abe9a793d67d1c8336f2df4ae57b3bbd0523e0): `daemon/src/window_tracker.rs`, `cursor.rs`, `config.rs`, `dbus/interface.rs`, `hidpp/manager.rs`, `daemon/Cargo.toml`, overlay haptic dispatch and related tests. Read the monitor correction `660c8c2` and nearby tracking/haptics history, including the later response-isolation work `b1a01bd`.

GPL-3.0: no source was copied or translated into this MIT project. Its Rust daemon uses Tokio/zbus/evdev and its overlay/settings stack uses Qt/Python. KWin activation events update app context; cursor-position signals detect output changes locally before sending a D-Bus callback. The monitor fix explains why XWayland cursor polling is unreliable when native Wayland clients are focused. Stable script names avoid duplicate scripts after restart.

The haptic dispatcher drops events if its manager is busy, which is preferable to replaying stale feedback. It has general/slice/reentry debounce, per-event mappings and gaming/app muting. Additional events include gesture thresholds, DPI changes, macro start/end, battery and host arrival; these would require taking over mouse/application management and are intentionally excluded. Configuration validation for pattern names is a no-op in the inspected `HapticEventConfig::validate`. Do not copy its broader daemon, device-setting writes, or global scripting-start fallback. Our script runs only its returned script ID and unloads only its own name.

## Rfluid/detent

Inspected [d906685aafa354230cdf65e9fa1e96878907365d](https://github.com/Rfluid/detent/tree/d906685aafa354230cdf65e9fa1e96878907365d): KDE `dbus.rs`, `actions.rs`, `main.rs`, plugin manifest, engine/config structure and haptic feature source. Reviewed KDE implementation history (`4ab0698`) and current release history.

MIT, copyright Ruy Vieira 2026. A Rust plugin ecosystem with zbus, IPC, configuration compiler, engine and UI; intentionally much broader than our utility. Its KWin context script forwards active app and virtual desktop information; namespaced runtime script loading and explicit unload are useful. It receives window captions but does not publish them; our script does not request them at all. It ignores its radial overlay for app context, a useful model for excluding Kando.

Continuous action traffic is coalesced at 16 ms and capped per flush. Those are action-dispatch mechanisms, not a turnkey notification/DND or haptic-pattern scheduler. The KDE plugin's maximize functionality invokes shortcuts; it is not observation of maximize/restore events. No need to import plugins, remapping, or the engine.

## MyrikLD/mx4hyprland

Inspected [834a2cc009a1c2c19ca539a9951a88094695fc55](https://github.com/MyrikLD/mx4hyprland/tree/834a2cc009a1c2c19ca539a9951a88094695fc55): `watch.py`, `mx_master_4.py`, manifest, license, and initial implementation history `25735bd`.

MIT, copyright Myrik 2025. Python plus `hid`, listening to Hyprland's Unix event stream. It deduplicates `activewindowv2` IDs but does not distinguish app changes, apply cooldowns, reconnect, or handle KDE. The reader assumes each recv contains complete newline-delimited messages; fragmented reads and EOF are not handled robustly. Its synchronous recursive HID response reader and fixed feature index are unsuitable for our backend. The useful idea is stable window identity rather than captions; no code reused.

## Cross-project event coverage and rejected approaches

Notification implementations above observe incoming Notify requests, not actual popup presentation. Parsing the complete typed message is necessary for urgency, but still does not establish visibility. None of the inspected notification paths provides a complete KDE presentation/DND policy. The chosen KDE watcher receives server-processed freedesktop notifications, but KDE explicitly forwards all such notifications, before/independently of popup filtering. Application popup settings, lock screen, low-priority suppression, and critical DND exceptions are not mirrored. Portal/job/internal notification paths can bypass that forwarding path and are not promised. Replacements default to silent; repeated/bursty notifications are conservatively coalesced even if distinct messages from the same app.

KWin provides reliable focus, virtual-desktop and pointer-output signals. Window focus and app switching must be distinguished in policy; app change wins when enabled, otherwise window focus can cover both. Current KWin also exposes `tileChanged` and `maximizedChanged`/`maximizeMode`: use those properties and feature detection rather than geometry heuristics or issuing window actions. Tiling means association with a KWin tile, not every geometry change, magnetic-edge snap, or third-party tiling layout. Restore means unmaximizing, not unminimizing. Monitor switch means pointer crossing, not changing focus to a window on another output.

Multi-pulse patterns are our small extension, not an imported framework. At most one active pattern and one pending event per source are kept; cooldown memory is bounded. Higher priority interrupts an old pattern between commands; stale jobs and interrupted tails are discarded. An already-issued firmware waveform cannot be recalled. Unknown or unsupported waveforms are never silently replaced. DND changes clear pending notification work. Observers reconnect independently and do not perform hardware I/O.

## Official API sources and dependency choice

- [KWin scripting API](https://develop.kde.org/docs/plasma/kwin/api/) and KDE source `src/window.h`, `src/scripting/workspace_wrapper.h`: signals, IDs, application identifiers, tiles, maximization and outputs.
- [KDE notification server implementation](https://github.com/KDE/plasma-workspace/blob/master/libnotificationmanager/server_p.cpp): `RegisterWatcher`, forwarded `Notify`, `UnRegisterWatcher`, `Inhibited` property changes. Also introspected on the test desktop.
- [Freedesktop notification specification](https://specifications.freedesktop.org/notification/latest-single/): urgency, replacement semantics, app/desktop-entry hints.
- [dbus-fast](https://github.com/Bluetooth-Devices/dbus-fast), MIT, version 5.2.0, no runtime dependencies; installed with `SKIP_CYTHON=1` and `--no-binary dbus-fast` for pure Python. The initial dbus-next 0.2.3 candidate failed to import on the host's Python 3.15 (removed typing decorator) and was rejected rather than monkey-patched.

No third-party project source is vendored or copied. Existing MIT licensing remains intact. Dependencies carry their own licenses when installed. Attribution identifies inspected projects and design influences without suggesting their authors endorse this project.
