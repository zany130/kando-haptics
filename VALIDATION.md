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
