# Kando Haptics

A small Linux bridge from Kando IPC API v2 to MX Master 4 transient haptic playback over a Logitech Bolt C548 receiver. Tested on Bazzite KDE Wayland alongside Solaar Flatpak. Python 3.11+ and one isolated dependency (`websockets`) are required.

## Optional desktop feedback

The same daemon can observe KDE notifications and desktop interactions: window/app switching, pointer monitor crossings, virtual desktops, tiling, and maximization/restoration. All new integrations default off. Configurable waveforms and bounded multi-pulse patterns share the original HID++ backend, with Kando feedback prioritized by default.

See [setup, configuration, privacy, removal and limitations](docs/DESKTOP.md), the fully commented [example configuration](config.example.toml), and the [source research and attribution](docs/RESEARCH.md). Notification delivery does not guarantee a visible popup; DND suppression is conservative. No new mouse manager or independent hardware backend is introduced.

## Quick start

Clone the repository and create its isolated environment:

```sh
git clone https://github.com/zany130/kando-haptics.git
cd kando-haptics
./setup.sh
.venv/bin/python kando_haptics.py probe
.venv/bin/python kando_haptics.py play --effect sharp-state-change
.venv/bin/python kando_haptics.py --seconds 30 observe
.venv/bin/python kando_haptics.py run
```

Stop with Ctrl+C. Start Kando and wake the mouse first. `probe` only reads device information; `play` produces one pulse. `observe` prints events without opening the mouse. `run` reconnects to both applications/devices and drops events while the mouse is unavailable. A successful playback message means a HID++ acknowledgment, not a measurement of physical vibration onset.

No root, host packages, new udev rules, or Flatpak permission changes are needed on the tested desktop. If access fails, the bridge reports the problem and does not alter permissions. It does not invoke Solaar's CLI.

## Flatpak networking

The tested Kando Flatpak has `shared=ipc` but not `shared=network`. Its WebSocket port is therefore in a private network namespace; the host cannot connect even though `ipc-info.json` is readable.

In default `transport = "auto"`, the bridge first tries host loopback. If unavailable, it launches a read-only observer with:

```
flatpak enter <running-instance-id> /usr/bin/env ELECTRON_RUN_AS_NODE=1 /app/bin/kando -e <bundled observer source> <loopback URL>
```

This uses Kando's existing Node/WebSocket runtime and network namespace. It grants no permissions and changes no app configuration. The observer only sends `start-observing` and forwards bounded JSON events through stdout. Kando must already be running. The bridge enumerates its running Flatpak instances and tries their namespaces, so a second instance without an IPC listener does not prevent connection. The tested runtime is Node 24.21.0; builds that disable Electron's Node mode or lack global WebSocket are unsupported by this fallback. Use `transport = "direct"` for native Kando, or `"flatpak"` to skip the initial host connection attempt.

Both transports reread the IPC file when reconnecting and require API version 2. They never open a menu or execute a menu action. The observer subprocess is terminated on shutdown.

## Configuration

```sh
cp -n config.example.toml config.toml
.venv/bin/python kando_haptics.py --config config.toml run
```

Configuration is read at startup; restart to apply edits. `[effects]` replaces the default mapping. Omitted interactions and `"off"` produce no pulse. Recognized interactions are `openMenu`, `openSubmenu`, `closeMenu`, `closeSubmenu`, `hoverParent`, `hoverCenter`, `hoverButton`, `hoverSubmenu`, `selectButton`, and `activateMenu`.

Use an effect name or numeric ID reported by `probe`. The bridge reads the device's supported-waveform mask and refuses unsupported effects. It never enables haptics or changes intensity: existing mouse settings remain authoritative. If haptics are disabled in Solaar, playback may be acknowledged without a felt pulse.

The default 45 ms minimum interval applies after each acknowledged pulse. The scheduler keeps one pending item per source plus one active pattern, gives selection priority over hover by default, and expires Kando events after 180 ms. Consecutive identical interactions are deduplicated; returning to an item after moving elsewhere can pulse again. There is no retry of a timed-out playback because the mouse may already have played it.

## Device discovery and coexistence

Only USB 046d:c548 interface 2 is opened, found through sysfs rather than a fixed hidraw number. Slots 1–6 are probed using HID++ ping and the device-name feature. The exact name defaults to `MX Master 4`. More than one matching receiver/device is rejected rather than picking arbitrarily. Multiple matching mice on the same receiver are not supported: the first matching slot is used.

Feature 0x19B0 is resolved through the root feature; neither slot nor feature index is hardcoded. Supported effects are read using function 0. Playback uses function 4 with one effect byte in a 20-byte long report. Discovery and periodic checks read information only. The bridge sends no button diversion, force-sensing, intensity, DPI, pairing, persistent setting, or notification-enablement writes.

Solaar uses software ID 0xB in the verified version. The bridge rotates IDs 1–7, checks reply device/feature/function/software ID, handles both HID++ error layouts, and serializes its requests. Each open Linux hidraw descriptor receives its own input queue, so reading here does not consume Solaar's replies. A per-user advisory lock prevents two copies of this bridge from playing concurrently. The lock does not coordinate unrelated HID clients: another tool using IDs 1–7 could collide. Do not run other direct-HID haptic tools simultaneously.

Connection/disconnection notifications invalidate the cached device, and periodic identity/feature checks detect loss or replacement. Recovery rediscovers the receiver and slot. Sleep or busy-device timeouts can briefly delay recovery; queued effects are discarded, not replayed in a burst. Physical unplug/replug and Kando restart were not exercised during the initial live test; recovery paths have automated coverage.

## Optional user service

This is opt-in. The service is not installed or enabled by `setup.sh`; enable it explicitly using the instructions below.

The supplied template expects this project at `~/.local/share/kando-haptics`. Copy it to that location only if it does not already exist, or adjust the template to your chosen permanent location. From this source directory:

```sh
python3 - <<'PY'
from pathlib import Path
import shutil
source = Path.cwd()
target = Path.home() / '.local/share/kando-haptics'
# copytree fails rather than overwriting any existing installation.
shutil.copytree(source, target, ignore=shutil.ignore_patterns('.venv', '__pycache__', '*.pyc', '.git'))
print(target)
PY
cd ~/.local/share/kando-haptics
./setup.sh
cp -n config.example.toml config.toml
mkdir -p ~/.config/systemd/user
cp -n systemd/kando-haptics.service ~/.config/systemd/user/kando-haptics.service
systemctl --user daemon-reload
systemctl --user enable --now kando-haptics.service
```

Inspect an existing service before choosing to replace it; the copy above deliberately does not overwrite one. This creates a user service only. Existing Kando/Solaar autostart remains separate.

```sh
systemctl --user status kando-haptics.service
journalctl --user -u kando-haptics.service -f
systemctl --user disable --now kando-haptics.service
```

No system-wide installation or administrator access is part of this workflow. The service intentionally retains access to the existing desktop session and devices.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests use simulated HID report exchanges, a real local WebSocket server and optional disposable D-Bus services, without sending hardware commands. Local socket access is necessary. See `VALIDATION.md` for live evidence and limitations.

## Verified protocol sources

- [Kando official WebSocket API v2](https://kando.menu/ipc-interface/): `start-observing`, `menu-interaction`, interaction names, path arrays, and session-specific port discovery.
- [Solaar playback implementation](https://github.com/pwr-Solaar/Solaar/blob/master/lib/logitech_receiver/settings_templates.py): `PlayHapticWaveForm`, function 0x40, nonpersistent playback and capability mask.
- [Solaar effect definitions](https://github.com/pwr-Solaar/Solaar/blob/master/lib/logitech_receiver/hidpp20_constants.py): `HapticWaveForms`.
- [Solaar transport](https://github.com/pwr-Solaar/Solaar/blob/master/lib/logitech_receiver/base.py): ping, error layouts, reply matching and software ID 0xB.
- [Solaar receiver definitions](https://github.com/pwr-Solaar/Solaar/blob/master/lib/logitech_receiver/base_usb.py): Bolt interface 2 and six slots.
- [Linux hidraw implementation](https://github.com/torvalds/linux/blob/master/drivers/hid/hidraw.c): per-open input queues in `hidraw_report_event`.

This project is an independent implementation, not a bundled copy of Solaar. Licensed under the [MIT license](LICENSE). Current support is deliberately limited to the tested Bolt model, not Bluetooth or all Logitech receivers.

## Development transparency

This personal utility was developed and extended with assistance from OpenAI Codex. Source review, automated testing, desktop API observations and user-confirmed hardware tests are recorded separately in the validation notes; AI assistance is not a substitute for those checks. It remains intentionally small: no remapping, profiles, GUI or plugin system. The goal is to retire it when standardized kernel/desktop haptic support makes it unnecessary.
