# Validation — December 3, 2026

## Direct mouse playback

Tested against the user's actual Bazzite KDE Wayland desktop while Solaar Flatpak remained running. Automatic discovery selected Bolt USB 046d:c548 interface 2, `/dev/hidraw7`, slot 2, device name MX Master 4, and dynamically resolved feature index 0x0B for 0x19B0.

One direct sharp-state-change pulse was acknowledged in 22.4 ms. The user confirmed physically feeling it. During the subsequent two-minute live bridge test, 28 playback commands were acknowledged: minimum 13.9 ms, median 21.8 ms, maximum 33.0 ms. These are host request-to-ack timings, not measured physical-onset or total Kando-event-to-vibration latency.

The tester confirmed responsive haptics during menu use and normal behavior of existing Solaar actions.

## Kando event observation

The actual IPC file advertised API v2 and port 43605. Direct host loopback connection was refused. Inspection showed Kando's existing Flatpak did not share the host network namespace. Its bundled runtime supported Node 24.21.0 and global WebSocket.

The namespace observer connected using `flatpak enter` with no permission changes. Real observed interactions included opening/closing menus and submenus, hoverButton, hoverSubmenu, hoverParent, hoverCenter, activateMenu, and selectButton, with integer path arrays.

## Idle recovery correction

The first live run used a 350 ms ping timeout and unnecessarily rediscovered the device while idle. Focused read-only measurements found idle ping replies of 526.5, 17.9, 677.0, and 535.0 ms. The ping timeout was increased to 1.2 seconds; playback remains bounded at 350 ms and is never retried automatically.

A final 12-second live bridge check connected successfully and completed with no receiver-loss warnings. This is a short validation, not a long-duration soak test.

## Preservation

SHA-256 hashes of both existing Solaar configuration files were recorded before testing and compared afterward: unchanged. Solaar remained running during playback. No Solaar rules, intensity, button mappings, DPI, pairing, Flatpak overrides, host packages, system configuration, or system services were changed. Only discovery queries and transient waveform playback were sent to the receiver.

## Automated tests

18 tests passed after the final protocol correction. Coverage includes real local WebSocket subscription, reconnecting to a changed IPC port, schema validation, configurable effects, deduplication, selection priority, bounded queue, stale-event expiry, rate limits, receiver recovery without replaying failed pulses, dynamic feature lookup, unsupported effects, matching replies while ignoring Solaar/other-slot traffic, HID++ error handling, timeouts, connection notifications, and cancellation while HID I/O is in flight.

Restricted execution initially blocked local test sockets. The suite passed when run with normal user-level host socket access; no root was used.

## Optional service and remaining limits

The systemd template was subsequently installed and enabled at the tester’s explicit request. The service was verified active, enabled, connected to Kando and the mouse, with zero restarts at inspection. Solaar configuration hashes remained unchanged. Its paths assume the optional installation directory described in README. Validation uses an equivalent temporary copy pointing at the existing project interpreter; the uninstalled template itself correctly reports its expected interpreter as missing.

Physical receiver unplug/replug, physical mouse power cycling, a real Kando restart, login autostart, long-term battery impact, and other receiver/mouse combinations were not tested. Simulated reconnection tests passed. The normal bridge test and final idle check both stopped automatically. The user service was enabled afterward; a fresh login has not yet been tested.

The source is released under the MIT license.


# Desktop extension validation — December 3, 2026

## Before/after regression audit

Baseline `eed037b` passed all 18 existing tests before edits. The final suite retains those behavioral tests (internal queue assertions were adapted to the extended scheduler) and adds notification/configuration/pattern/D-Bus coverage. AST comparison confirms `receivers`, `HID`, `discover`, cancellation-safe `blocking`, and `singleton` are unchanged from the baseline: no alternative hardware implementation or settings writes were added.

Reviewed paths include config rejection/defaults, observer failure isolation, bounded scheduler state, expiry/preemption, software-ID response matching, capability gating, source reconnect/reset, subprocess teardown and service shutdown. A cancellation issue found while implementing D-Bus owner recovery was fixed: cancelling the library's shared disconnect future could stop recovery. Real owner-replacement tests now exercise the corrected lifecycle. The original single-receiver/mouse scope and existing HID client-coexistence limitations still apply.

## Automated validation

The final Python suite passes 47 tests: original Kando/protocol tests plus config compatibility and invalid input, individual event toggles, waveform/pattern policy, urgency/app precedence, allow/block lists, DND unknown/active state, replacements, duplicate/burst limits, focus versus app transitions, overlay exclusions, simultaneous sources, bounded queue/cooldown memory, pattern preemption/expiry, no replay after failures, unsupported-pattern rejection, and dry-run hardware isolation.

Four integration tests start a disposable D-Bus and use actual typed messages. They verify notification app metadata and trusted sender checks, live Inhibited property signals clearing/suppressing notifications, notification-owner replacement/re-registration, and KWin load/run/unload plus temporary-file cleanup. These tests do not use the desktop's bus or devices.

The actual KWin JavaScript passes Node-based event/capability fixtures for focus, output crossings, desktop changes, tile/untile, maximize/restore and reduced APIs. Node is test-only. Python compilation, shell syntax, configuration checking and diff whitespace checks also pass.

## Actual desktop observers

KWin on the Bazzite KDE Wayland host reported all eight supported event categories. Real dry-run observations included application and pointer-monitor changes and a deliberately generated notification. The notification service was briefly unavailable during one test; notification observation recovered while the KWin observer continued. The live Inhibited property was read as false. Active DND changes were exercised on the disposable bus, not by changing the user's desktop DND settings.

## Physical combined-service test

With permission to continue the temporary test, the installed service was stopped, the development build ran for three minutes using the original HID backend, and the installed service was automatically restarted. No installed source or config was replaced.

The hardware acknowledged 62 commands: monitor crossing 25; app switching 19; Kando openMenu 3, hoverSubmenu 7, hoverButton 3, selectButton 1, openSubmenu 1; notification 1; tiling 1; maximization 1. Acknowledgment times were 12.9–74.8 ms, median 22.4 ms. These are transport acknowledgment times, not measured physical vibration latency.

The user confirmed that everything felt good and worked in response to a checklist covering Kando, desktop events, Solaar button remaps/gestures, sliding DPI and sniper mode. They found focus-change haptics annoying as a preference. Focus and app switching remain separately configurable and default off; nothing was enabled in the installed config.

This broad user confirmation is distinct from the captured event categories: the physical log did not separately demonstrate same-app window focus, virtual desktop switching, restore or untile. Those paths have scripted tests and runtime capability detection, but not individually verified live playback in this test. Multi-pulse preemption and active-DND suppression were automated tests, not separate physical experiments.

## Preservation and cleanup

After the physical test, the original user service was active/running and enabled. SHA-256 checks showed zero changes to both Solaar config files and to the eight previously installed bridge source/configuration files checked. KWin reported `kando-haptics-desktop` no longer loaded. Temporary observers/files were cleaned up. Development dependencies exist only in the workspace virtual environment; the installed environment and service remain the original version.

## Remaining limitations and publication status

No fresh-login test, forced compositor restart, physical receiver unplug/replug, long-duration soak, or cross-desktop testing was performed for this extension. Notification watcher delivery cannot guarantee popup visibility; portal/internal/job paths may not be forwarded. Same-user application identifiers are metadata, not an authentication guarantee. Actual KWin sender identity is checked; no general-purpose effect-trigger D-Bus API is exposed.

The desktop extension was developed and reviewed on `feature/desktop-haptics`; publication was authorized after the physical test. New desktop integrations remain off by default in the shared example configuration. The project remains MIT; no third-party source was copied. See `docs/RESEARCH.md` for the seven inspected projects, source/history evidence, licensing and rejected approaches. OpenAI Codex assistance is disclosed in README.

## Deployment follow-up: multiple Kando Flatpak instances

During the authorized installation, two Kando Flatpak instances existed but only one owned the advertised IPC listener. Entering the app ID selected the wrong namespace. The observer now enumerates instance IDs and tries each namespace, cleaning up unsuccessful observer subprocesses. A live read-only connection then succeeded without closing either Kando instance. Three regression tests cover candidate filtering, fallback to a reachable instance, cancellation, and no-instance failure. The complete suite now passes 50 tests.
