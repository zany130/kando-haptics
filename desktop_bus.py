"""Optional KDE observers using one pure-Python asyncio D-Bus dependency.

Separate connections keep notification and compositor failures independent.
No session-wide bus monitoring, replacement notification server, or raw-HID I/O.
"""
import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path
import tempfile

from desktop_events import NotificationPolicy, DesktopPolicy

LOG = logging.getLogger('kando-haptics')
NOTIFY = 'org.freedesktop.Notifications'
NPATH = '/org/freedesktop/Notifications'
KW_NAME = 'org.kde.KandoHaptics'
KW_PATH = '/org/kde/KandoHaptics'
SCRIPT_NAME = 'kando-haptics-desktop'


async def call(bus, destination, path, interface, member, signature='', body=None):
    from dbus_fast import Message, MessageType
    response = await asyncio.wait_for(bus.call(Message(destination=destination, path=path,
        interface=interface, member=member, signature=signature, body=body or [])), 3)
    if response is None or response.message_type == MessageType.ERROR:
        # Never log response bodies: an external service can include private data.
        raise OSError(f'D-Bus {interface}.{member} unavailable')
    return response.body


async def owner(bus, name):
    return (await call(bus, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                       'org.freedesktop.DBus', 'GetNameOwner', 's', [name]))[0]


async def match(bus, rule):
    await call(bus, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
               'org.freedesktop.DBus', 'AddMatch', 's', [rule])


async def close_bus(bus):
    if bus:
        bus.disconnect()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(bus.wait_for_disconnect(), 1)


async def until_lost(bus, lost):
    disconnect = asyncio.create_task(bus.wait_for_disconnect())
    changed = asyncio.create_task(lost.wait())
    try:
        await asyncio.wait((disconnect, changed), return_when=asyncio.FIRST_COMPLETED)
        raise OSError('Desktop service disconnected or changed owner')
    finally:
        changed.cancel()
        await asyncio.gather(changed, return_exceptions=True)
        # Do not cancel wait_for_disconnect: that cancels the library's shared
        # disconnect future and would turn a recoverable owner change into a
        # CancelledError. The observer's finally closes the connection shortly.
        disconnect.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)


def is_owner_change(message, name):
    return (message.sender == 'org.freedesktop.DBus' and
            message.interface == 'org.freedesktop.DBus' and
            message.member == 'NameOwnerChanged' and message.signature == 'sss' and
            message.body[0] == name)


async def watch_notifications(cfg, submit, clear):
    from dbus_fast.aio import MessageBus
    from dbus_fast import Message, MessageType
    bus = None
    policy = NotificationPolicy(cfg, submit)
    lost = asyncio.Event()
    registered = False
    revision = 0
    try:
        bus = MessageBus()
        await asyncio.wait_for(bus.connect(), 3)
        await match(bus, "type='signal',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.freedesktop.Notifications'")
        service = await owner(bus, NOTIFY)
        def handle(message):
            nonlocal revision
            if is_owner_change(message, NOTIFY):
                policy.inhibited = None
                clear('notifications')
                lost.set()
            if message.sender != service:
                return None
            if (message.message_type == MessageType.SIGNAL and message.path == NPATH and
                message.interface == 'org.freedesktop.DBus.Properties' and
                message.member == 'PropertiesChanged' and message.signature == 'sa{sv}as' and
                message.body[0] == NOTIFY):
                changed, invalidated = message.body[1:]
                if 'Inhibited' in changed or 'Inhibited' in invalidated:
                    revision += 1
                    variant = changed.get('Inhibited')
                    policy.inhibited = variant.value if variant and variant.signature == 'b' else None
                    if cfg['respect_dnd'] and policy.inhibited is not False:
                        clear('notifications')
                    if policy.inhibited is None:
                        lost.set()  # reconnect and refresh; no polling
            if message.message_type != MessageType.METHOD_CALL or message.path != '/NotificationWatcher' or message.interface != 'org.kde.NotificationWatcher':
                return None
            if message.member == 'Notify' and message.signature == 'ususssasa{sv}i':
                args = message.body
                hints = args[7]
                desktop = hints.get('desktop-entry')
                app = desktop.value if desktop and desktop.signature == 's' and desktop.value else args[1]
                urgency = hints.get('urgency')
                level = urgency.value if urgency and urgency.signature == 'y' else 1
                # All other arguments are deliberately neither retained nor logged.
                policy.notify(args[0], app, args[2], level)
                return Message.new_method_return(message)
            if message.member == 'CloseNotification' and message.signature == 'u':
                return Message.new_method_return(message)
            return None
        bus.add_message_handler(handle)
        await match(bus, "type='signal',sender='org.freedesktop.Notifications',path='/org/freedesktop/Notifications',interface='org.freedesktop.DBus.Properties',member='PropertiesChanged'")
        version = revision
        try:
            result = await call(bus, service, NPATH, 'org.freedesktop.DBus.Properties', 'Get', 'ss', [NOTIFY, 'Inhibited'])
            if version == revision:
                policy.inhibited = result[0].value if result[0].signature == 'b' else None
        except OSError:
            LOG.warning('Notification DND state unavailable; respect_dnd=true suppresses notification haptics')
        await call(bus, service, NPATH, 'org.kde.NotificationManager', 'RegisterWatcher')
        registered = True
        LOG.info('KDE notification observer connected; DND state %s', policy.inhibited)
        await until_lost(bus, lost)
    finally:
        clear('notifications')
        if bus and registered:
            with contextlib.suppress(Exception):
                await call(bus, service, NPATH, 'org.kde.NotificationManager', 'UnRegisterWatcher')
        await close_bus(bus)


async def watch_kde(cfg, submit, clear):
    from dbus_fast.aio import MessageBus
    from dbus_fast import Message, MessageType, NameFlag, RequestNameReply
    bus = None
    temporary = None
    owns_name = False
    script_loaded = False
    policy = DesktopPolicy(cfg, submit)
    lost, ready = asyncio.Event(), asyncio.Event()
    try:
        bus = MessageBus()
        await asyncio.wait_for(bus.connect(), 3)
        result = await asyncio.wait_for(bus.request_name(KW_NAME, NameFlag.DO_NOT_QUEUE), 3)
        if result != RequestNameReply.PRIMARY_OWNER:
            raise OSError('Kando haptics KDE observer already running')
        owns_name = True
        await match(bus, "type='signal',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.kde.KWin'")
        service = await owner(bus, 'org.kde.KWin')
        def handle(message):
            if is_owner_change(message, 'org.kde.KWin'):
                clear('kde')
                lost.set()
            if (message.sender != service or message.message_type != MessageType.METHOD_CALL or
                message.path != KW_PATH or message.interface != KW_NAME):
                return None
            if message.member == 'Event' and message.signature == 'ssss':
                policy.receive(*message.body)
                return Message.new_method_return(message)
            if message.member == 'Ready' and message.signature == 's':
                try:
                    capabilities = json.loads(message.body[0])
                    if not isinstance(capabilities, list) or any(x not in cfg['events'] for x in capabilities):
                        raise ValueError
                    missing = sorted(name for name, rule in cfg['events'].items() if rule.enabled and name not in capabilities)
                    if missing:
                        LOG.warning('KWin does not expose supported signals for: %s', ', '.join(missing))
                    LOG.info('KWin event observer connected (%s)', ', '.join(sorted(capabilities)))
                    ready.set()
                except (ValueError, TypeError):
                    pass
                return Message.new_method_return(message)
            return None
        bus.add_message_handler(handle)
        runtime = os.environ.get('XDG_RUNTIME_DIR')
        if not runtime:
            raise OSError('XDG_RUNTIME_DIR required for temporary KWin script')
        temporary = tempfile.TemporaryDirectory(prefix='kando-haptics-', dir=runtime)
        path = Path(temporary.name) / 'observer.js'
        enabled = {name: rule.enabled for name, rule in cfg['events'].items()}
        source = Path(__file__).with_name('kwin_observer.js').read_text()
        path.write_text('var HAPTICS_EVENTS = ' + json.dumps(enabled) + ';\n' + source)
        # Fixed private name: replace only a stale copy of our own script.
        await call(bus, service, '/Scripting', 'org.kde.kwin.Scripting', 'unloadScript', 's', [SCRIPT_NAME])
        script_id = (await call(bus, service, '/Scripting', 'org.kde.kwin.Scripting', 'loadScript', 'ss', [str(path), SCRIPT_NAME]))[0]
        if type(script_id) is not int or script_id < 0:
            raise OSError('KWin refused haptics observer script')
        script_loaded = True
        await call(bus, service, f'/Scripting/Script{script_id}', 'org.kde.kwin.Script', 'run')
        await asyncio.wait_for(ready.wait(), 5)
        await until_lost(bus, lost)
    finally:
        clear('kde')
        if bus and owns_name and script_loaded:
            with contextlib.suppress(Exception):
                await call(bus, service, '/Scripting', 'org.kde.kwin.Scripting', 'unloadScript', 's', [SCRIPT_NAME])
        await close_bus(bus)
        if temporary:
            temporary.cleanup()


async def supervise(name, observer, cfg, submit, clear):
    """A failing optional observer never cancels other observers or playback."""
    delay = 1
    while True:
        try:
            await observer(cfg, submit, clear)
        except asyncio.CancelledError:
            raise
        except ImportError:
            LOG.warning('%s unavailable: install requirements-desktop.txt in the virtual environment', name)
            return
        except Exception as exc:
            # Exception type only: third-party exception strings may contain messages.
            LOG.warning('%s observer unavailable (%s); retry in %ss', name, type(exc).__name__, delay)
        finally:
            clear(name)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)
