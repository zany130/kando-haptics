#!/usr/bin/env python3
"""Kando API v2 -> transient MX Master 4 haptics over Linux hidraw."""
import argparse
import asyncio
import contextlib
import fcntl
import json
import logging
import os
from pathlib import Path
import secrets
import select
import signal
import time
import tomllib

LOG = logging.getLogger('kando-haptics')
from haptics_config import INTERACTIONS, EFFECTS, DEFAULT_EFFECTS, effect_id, config
from haptics_scheduler import Scheduler


def ipc_uri(path=None):
    if path is None:
        flatpak = Path.home() / '.var/app/menu.kando.Kando/config/kando/ipc-info.json'
        native = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'kando/ipc-info.json'
        path = flatpak if flatpak.exists() else native
    info = json.loads(Path(path).expanduser().read_text())
    if not isinstance(info, dict) or type(info.get('apiVersion')) is not int or info['apiVersion'] != 2:
        raise ValueError('Kando IPC API v2 required')
    port = info.get('port')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Invalid Kando IPC port')
    return f'ws://127.0.0.1:{port}'


def event(raw):
    try:
        msg = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict):
        return None
    if msg.get('type') == 'error':
        raise ValueError(f'Kando error: {msg.get("reason")}: {msg.get("description")}')
    if msg.get('type') != 'menu-interaction' or not isinstance(msg.get('interaction'), str):
        return None
    path = msg.get('path')
    if msg['interaction'] not in INTERACTIONS or not isinstance(path, list) or len(path) > 64:
        return None
    if any(type(i) is not int or i < 0 for i in path):
        return None
    return msg['interaction'], tuple(path)


def receivers(root=Path('/sys/class/hidraw')):
    """Bolt C548 interface 2 only; never probe keyboard/multitouch endpoints."""
    for entry in sorted(root.glob('hidraw*')):
        try:
            dev = (entry / 'device').resolve()
            props = dict(line.split('=', 1) for line in (dev / 'uevent').read_text().splitlines() if '=' in line)
            if props.get('HID_ID') != '0003:0000046D:0000C548':
                continue
            interface = next((p / 'bInterfaceNumber' for p in dev.parents if (p / 'bInterfaceNumber').exists()), None)
            if interface and int(interface.read_text().strip(), 16) == 2:
                yield Path('/dev') / entry.name
        except (OSError, ValueError):
            continue


class ProtocolError(OSError):
    pass


class TopologyChanged(OSError):
    pass


class HID:
    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        self.swid = 0
        self.slot = None
        self.feature = None
        self.mask = 0
        self.name = None

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def read(self):
        data = os.read(self.fd, 64)
        if not data:
            raise OSError('Receiver disconnected')
        # Invalidate cached slot/feature on receiver connection changes.
        if len(data) >= 4 and data[0] == 0x10 and data[2] in (0x40, 0x41):
            raise TopologyChanged('Receiver device topology changed')
        return data

    def drain(self):
        # Each open hidraw descriptor has its own queue; Solaar is not drained.
        for _ in range(256):
            try:
                self.read()
            except BlockingIOError:
                return
        raise OSError('Receiver input queue is too busy')

    def request(self, slot, feature, function, params=b'', timeout=0.35):
        if not 0 <= feature <= 255 or not 0 <= function <= 15 or len(params) > 16:
            raise ValueError('Invalid HID++ request')
        self.drain()
        # Solaar uses 0xB. Rotate 1..7 to reject late replies after timeouts.
        self.swid = self.swid % 7 + 1
        fn = function << 4 | self.swid
        packet = bytes((0x11, slot, feature, fn)) + params.ljust(16, b'\0')
        started = time.monotonic()
        if os.write(self.fd, packet) != 20:
            raise OSError('Incomplete HID++ write')
        deadline = started + timeout
        while time.monotonic() < deadline:
            if not select.select([self.fd], [], [], max(0, deadline-time.monotonic()))[0]:
                break
            reply = self.read()
            if len(reply) < 7 or reply[0] not in (0x10, 0x11) or reply[1] != slot:
                continue
            if reply[2] in (0x8f, 0xff) and reply[3:5] == bytes((feature, fn)):
                raise ProtocolError(f'HID++ error 0x{reply[5]:02x} for slot {slot}')
            if reply[2:4] == bytes((feature, fn)):
                return reply[4:]
        raise TimeoutError(f'HID++ timeout on slot {slot}, feature 0x{feature:02x}, function {function}')

    def lookup(self, slot, feature):
        return self.request(slot, 0, 0, feature.to_bytes(2, 'big'))[0]

    def identify(self, slot):
        challenge = secrets.token_bytes(1)
        ping = self.request(slot, 0, 1, b'\0\0' + challenge, timeout=1.2)
        if ping[0] < 2 or ping[2:3] != challenge:
            raise ProtocolError('Not a matching HID++ 2.x ping')
        name_index = self.lookup(slot, 0x0005)
        if not name_index:
            raise ProtocolError('Device name feature absent')
        length = self.request(slot, name_index, 0)[0]
        if not 1 <= length <= 128:
            raise ProtocolError('Invalid device name length')
        name = bytearray()
        while len(name) < length:
            name.extend(self.request(slot, name_index, 1, bytes((len(name),))))
        return name[:length].decode('utf-8', errors='replace')

    def bind(self, slot, wanted):
        name = self.identify(slot)
        if name != wanted:
            return False
        feature = self.lookup(slot, 0x19b0)
        if not feature:
            return False
        caps = self.request(slot, feature, 0)
        if len(caps) < 8:
            raise ProtocolError('Truncated haptic capabilities')
        self.slot, self.feature, self.name = slot, feature, name
        self.mask = int.from_bytes(caps[4:8], 'big')
        return True

    def play(self, effect):
        if self.feature is None or self.slot is None:
            raise ProtocolError('No verified haptic device')
        if not self.mask & (1 << effect):
            raise ValueError(f'Device does not support effect {effect}')
        started = time.monotonic()
        self.request(self.slot, self.feature, 4, bytes((effect,)))
        return (time.monotonic() - started) * 1000


def discover(wanted):
    found = []
    errors = []
    try:
        for path in receivers():
            try:
                hid = HID(path)
            except OSError as exc:
                errors.append(f'{path}: {exc}')
                continue
            try:
                for slot in range(1, 7):
                    try:
                        if hid.bind(slot, wanted):
                            found.append(hid)
                            break
                    except TopologyChanged:
                        raise
                    except (OSError, UnicodeError) as exc:
                        LOG.debug('Discovery slot %s: %s', slot, exc)
                        continue
            finally:
                if hid not in found:
                    hid.close()
        if len(found) != 1:
            raise OSError(f'Expected one awake {wanted}; found {len(found)}. ' + '; '.join(errors))
        return found.pop()
    finally:
        for hid in found:
            hid.close()


class Gate:
    """Deduplicate consecutive interactions, with reset for each menu session."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.last = None

    def accept(self, item):
        interaction, path = item
        if interaction == 'openMenu':
            self.last = None
        duplicate = item == self.last
        self.last = item
        if interaction == 'closeMenu':
            self.last = None
        if duplicate:
            return None
        return self.cfg['effects'].get(interaction)


async def relay_instance(uri, callback, instance):
    script = Path(__file__).with_name('flatpak_observer.js').read_text()
    process = await asyncio.create_subprocess_exec(
        'flatpak', 'enter', instance, '/usr/bin/env',
        'ELECTRON_RUN_AS_NODE=1', '/app/bin/kando', '-e', script, uri,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=32768)
    ready = False
    try:
        while True:
            line = await asyncio.wait_for(process.stdout.readline(), 25)
            if not line:
                raise OSError(f'Kando Flatpak observer exited ({await process.wait()})')
            msg = json.loads(line)
            if isinstance(msg, dict) and msg.get('type') == 'bridge-ready':
                ready = True
                LOG.info('Observing Kando API v2 inside existing Flatpak namespace')
                callback(None)
            elif ready:
                item = event(line)
                if item:
                    callback(item)
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 2)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()


def kando_instances(output):
    result = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == 'menu.kando.Kando' and fields[1].isdigit():
            if fields[1] not in result:
                result.append(fields[1])
    return result


async def running_kando_instances():
    process = await asyncio.create_subprocess_exec(
        'flatpak', 'ps', '--columns=application,instance',
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 3)
        if process.returncode:
            raise OSError('Cannot enumerate Kando Flatpak instances')
        return kando_instances(output.decode('utf-8', errors='replace'))
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def relay(uri, callback):
    instances = await running_kando_instances()
    if not instances:
        raise OSError('Kando Flatpak is not running')
    for instance in instances:
        try:
            await relay_instance(uri, callback, instance)
        except (OSError, ValueError):
            # The app ID is ambiguous if another Kando instance has no IPC server.
            # Probe each namespace; relay_instance cleans up its subprocess.
            continue
        finally:
            callback(None)
    raise OSError('No running Kando Flatpak instance accepted the IPC connection')


async def direct(uri, callback):
    from websockets.asyncio.client import connect
    async with connect(uri, proxy=None, open_timeout=3, close_timeout=1,
                       max_size=16384, max_queue=16, ping_interval=15, ping_timeout=5) as ws:
        await ws.send(json.dumps({'type': 'start-observing'}))
        LOG.info('Observing Kando API v2 at %s', uri)
        callback(None)
        async for raw in ws:
            item = event(raw)
            if item:
                callback(item)


async def observe(cfg, callback):
    from websockets.exceptions import WebSocketException
    delay = 1
    while True:
        try:
            uri = ipc_uri(cfg.get('ipc_info'))
            if cfg['transport'] == 'flatpak':
                await relay(uri, callback)
            else:
                try:
                    await direct(uri, callback)
                except OSError:
                    if cfg['transport'] != 'auto':
                        raise
                    LOG.info('Direct IPC unavailable; trying existing Kando Flatpak namespace')
                    await relay(uri, callback)
            delay = 1
        except (OSError, ValueError, WebSocketException) as exc:
            LOG.warning('Kando unavailable: %s; retry in %ss', exc, delay)
        finally:
            callback(None)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 10)


async def blocking(function, *args):
    """Finish bounded HID I/O before cancellation can close its descriptor."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Discovery may return an open handle while cancellation is pending.
        try:
            result = await task
            if function is discover:
                result.close()
        except OSError:
            pass
        raise


class Bridge:
    def __init__(self, cfg, dry_run=False):
        self.cfg = cfg
        self.gate = Gate(cfg)
        self.scheduler = Scheduler(cfg['min_interval_ms'])
        self.ready = dry_run
        self.dry_run = dry_run

    def submit(self, source, name, rule, app=''):
        if not self.ready:
            return False
        return self.scheduler.submit(source, name, rule, app)

    def receive(self, item):
        if item is None:
            self.gate.last = None
            self.scheduler.clear('kando')
            return
        # Gate duplicate interactions independently of whether their rule is enabled.
        previous = self.gate.last
        self.gate.accept(item)
        if previous == item and item[0] != 'openMenu':
            return
        self.submit('kando', item[0], self.cfg['kando_rules'][item[0]])

    async def worker(self):
        hid = None
        last_check = 0
        warned = set()
        try:
            while True:
                if hid is None and not self.dry_run:
                    self.ready = False
                    try:
                        hid = await blocking(discover, self.cfg['device_name'])
                        LOG.info('Found %s at %s slot %s feature 0x%02x', hid.name, hid.path, hid.slot, hid.feature)
                        self.ready = True
                        last_check = time.monotonic()
                        warned.clear()
                    except OSError as exc:
                        LOG.warning('%s; retry in 3s', exc)
                        await asyncio.sleep(3)
                        continue
                try:
                    # Do not hold a selected pattern across a sleep or HID identity query.
                    # Re-select afterward so newer high-priority input can preempt it.
                    self.scheduler.changed.clear()
                    job, delay = self.scheduler.next()
                    if job is None or delay > 0:
                        timeout = min(delay, 2) if job else 2
                        try:
                            await asyncio.wait_for(self.scheduler.changed.wait(), timeout)
                        except asyncio.TimeoutError:
                            pass
                        if hid and time.monotonic() - last_check >= 2:
                            if not await blocking(hid.bind, hid.slot, self.cfg['device_name']):
                                raise OSError('Device identity changed')
                            last_check = time.monotonic()
                        continue
                    if hid:
                        unsupported = tuple(effect for effect, _ in job.rule.pulses if not hid.mask & (1 << effect))
                        if unsupported:
                            key = job.source, job.event, unsupported
                            if key not in warned:
                                LOG.warning('Skipping %s.%s: unsupported waveform IDs %s', *key)
                                warned.add(key)
                            self.scheduler.active = None
                            continue
                    effect = job.rule.pulses[job.index][0]
                    if self.dry_run:
                        LOG.info('Dry run: %s.%s waveform %s', job.source, job.event, effect)
                    else:
                        latency = await blocking(hid.play, effect)
                        LOG.info('%s.%s waveform %s acknowledged in %.1f ms', job.source, job.event, effect, latency)
                    self.scheduler.finish(job)
                except OSError as exc:
                    LOG.warning('Receiver lost: %s; rediscovering (no playback retry)', exc)
                    self.ready = False
                    hid.close()
                    hid = None
                    self.scheduler.clear()
                    self.gate.last = None
        finally:
            self.ready = False
            self.scheduler.clear()
            if hid:
                hid.close()

    async def run(self):
        from desktop_bus import supervise, watch_kde, watch_notifications
        async with asyncio.TaskGroup() as tasks:
            if self.cfg['kando_enabled']:
                tasks.create_task(supervise('kando',
                    lambda cfg, submit, clear: observe(cfg, self.receive),
                    self.cfg, self.submit, self.scheduler.clear))
            if self.cfg['notifications']['enabled']:
                tasks.create_task(supervise('notifications', watch_notifications,
                    self.cfg['notifications'], self.submit, self.scheduler.clear))
            if self.cfg['kde']['enabled']:
                tasks.create_task(supervise('kde', watch_kde, self.cfg['kde'],
                    self.submit, self.scheduler.clear))
            tasks.create_task(self.worker())


@contextlib.contextmanager
def singleton():
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if not runtime:
        raise OSError('XDG_RUNTIME_DIR is required for the single-instance lock')
    path = Path(runtime) / 'kando-haptics.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise OSError('Another kando-haptics playback process is running') from exc
        yield
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--seconds', type=float, help='Stop run/observe after this many seconds')
    parser.add_argument('--dry-run', action='store_true', help='Observe and schedule without opening HID devices')
    parser.add_argument('command', choices=['run', 'observe', 'probe', 'play', 'check-config'])
    parser.add_argument('--effect', default='sharp-state-change')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        cfg = config(args.config)
        if args.command == 'check-config':
            print('Configuration valid')
            return 0
        if args.dry_run and args.command != 'run':
            raise ValueError('--dry-run is only supported with run')
        if args.command in ('probe', 'play'):
            with singleton():
                hid = discover(cfg['device_name'])
                try:
                    print(json.dumps({'device': hid.name, 'path': str(hid.path), 'slot': hid.slot,
                                      'feature': hid.feature, 'effects': [v for k,v in EFFECTS.items() if hid.mask & (1 << k)]}))
                    if args.command == 'play':
                        print(f'Playback acknowledged in {hid.play(effect_id(args.effect)):.1f} ms')
                finally:
                    hid.close()
        else:
            async def execute():
                task = asyncio.current_task()
                loop = asyncio.get_running_loop()
                loop.add_signal_handler(signal.SIGTERM, task.cancel)
                coro = Bridge(cfg, dry_run=args.dry_run).run() if args.command == 'run' else observe(cfg, lambda item: print(json.dumps(item), flush=True) if item else None)
                try:
                    if args.seconds:
                        await asyncio.wait_for(coro, args.seconds)
                    else:
                        await coro
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    pass
            with singleton() if args.command == 'run' and not args.dry_run else contextlib.nullcontext():
                asyncio.run(execute())
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as exc:
        LOG.error('%s', exc)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
