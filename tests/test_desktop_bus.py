"""Integration tests run against a disposable D-Bus, never the desktop bus."""
import asyncio
import contextlib
from dataclasses import replace
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

try:
    from dbus_fast.aio import MessageBus
    from dbus_fast import Message, MessageType, Variant
    HAVE_DBUS = True
except ImportError:
    HAVE_DBUS = False

from haptics_config import config, Rule
from desktop_bus import watch_notifications, watch_kde, call, close_bus, supervise


async def eventually(predicate):
    for _ in range(200):
        if predicate(): return
        await asyncio.sleep(.01)
    raise AssertionError('Timed out waiting for D-Bus event')


@unittest.skipUnless(HAVE_DBUS and shutil.which('dbus-daemon'), 'optional dbus-fast and dbus-daemon required')
class BusTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.process=await asyncio.create_subprocess_exec('dbus-daemon','--session','--nofork','--print-address=1',
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        address=(await self.process.stdout.readline()).decode().strip()
        self.directory=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,DBUS_SESSION_BUS_ADDRESS=address,XDG_RUNTIME_DIR=self.directory.name)
        self.env.start()
        self.server=await MessageBus().connect()
        self.tasks=[]; self.extra=[]; self.events=[]; self.cleared=[]
        self.watcher=None; self.unregistered=False; self.inhibited=False
        await self.server.request_name('org.freedesktop.Notifications')
        self.server.add_message_handler(self.notification_server)

    def notification_server(self,message):
        if message.message_type != MessageType.METHOD_CALL: return None
        if message.interface=='org.freedesktop.DBus.Properties' and message.member=='Get':
            return Message.new_method_return(message,'v',[Variant('b',self.inhibited)])
        if message.interface=='org.kde.NotificationManager':
            if message.member=='RegisterWatcher': self.watcher=message.sender
            if message.member=='UnRegisterWatcher': self.unregistered=True
            return Message.new_method_return(message)
        return None

    async def asyncTearDown(self):
        for task in self.tasks: task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)
        for bus in self.extra: await close_bus(bus)
        await close_bus(self.server)
        self.process.terminate(); await self.process.wait()
        self.env.stop(); self.directory.cleanup()

    def submit(self,*args): self.events.append(args); return True

    async def start_notifications(self, supervised=False):
        cfg=config()['notifications']; cfg['enabled']=True; cfg['burst_cooldown_ms']=0
        cfg['default']=replace(cfg['default'],cooldown_ms=0)
        coro=supervise('notifications',watch_notifications,cfg,self.submit,self.cleared.append) if supervised else watch_notifications(cfg,self.submit,self.cleared.append)
        task=asyncio.create_task(coro); self.tasks.append(task)
        await eventually(lambda:self.watcher is not None)
        return task

    async def send_notification(self,identity=1,level=1,replaces=0,from_bus=None):
        bus=from_bus or self.server
        return await bus.call(Message(destination=self.watcher,path='/NotificationWatcher',interface='org.kde.NotificationWatcher',member='Notify',
            signature='ususssasa{sv}i',body=[identity,'Fallback App',replaces,'','PRIVATE TITLE','PRIVATE BODY',[],
            {'urgency':Variant('y',level),'desktop-entry':Variant('s','mail')},-1]))

    async def test_typed_notification_and_sender_validation(self):
        task=await self.start_notifications()
        await self.send_notification()
        self.assertEqual(self.events[0][3],'mail')
        self.assertNotIn('PRIVATE',repr(self.events))
        attacker=await MessageBus().connect(); self.extra.append(attacker)
        await self.send_notification(2,from_bus=attacker)
        self.assertEqual(len(self.events),1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertTrue(self.unregistered)
        self.assertIn('notifications',self.cleared)

    async def test_real_property_signal_clears_and_blocks_notifications(self):
        await self.start_notifications()
        await self.send_notification()
        await self.server.send(Message.new_signal('/org/freedesktop/Notifications','org.freedesktop.DBus.Properties','PropertiesChanged',
            'sa{sv}as',['org.freedesktop.Notifications',{'Inhibited':Variant('b',True)},[]]))
        await eventually(lambda:bool(self.cleared))
        await self.send_notification(2)
        self.assertEqual(len(self.events),1)
        await self.server.send(Message.new_signal('/org/freedesktop/Notifications','org.freedesktop.DBus.Properties','PropertiesChanged',
            'sa{sv}as',['org.freedesktop.Notifications',{'Inhibited':Variant('b',False)},[]]))
        await asyncio.sleep(.02)
        await self.send_notification(3)
        self.assertEqual(len(self.events),2)

    async def test_owner_replacement_reconnects(self):
        await self.start_notifications(supervised=True)
        old=self.watcher
        await self.server.release_name('org.freedesktop.Notifications')
        await asyncio.sleep(.05)
        self.watcher=None
        await self.server.request_name('org.freedesktop.Notifications')
        await eventually(lambda:self.watcher is not None and self.watcher!=old)
        await self.send_notification()
        self.assertEqual(len(self.events),1)

    async def test_kwin_script_lifecycle_and_no_state_mutations(self):
        await self.server.request_name('org.kde.KWin')
        calls=[]; loaded_path=[]; observer=[]
        def kwin(message):
            if message.message_type!=MessageType.METHOD_CALL: return None
            if message.interface=='org.kde.kwin.Scripting':
                calls.append(message.member)
                if message.member=='loadScript':
                    loaded_path.append(message.body[0]); observer.append(message.sender)
                    return Message.new_method_return(message,'i',[7])
                if message.member=='unloadScript': return Message.new_method_return(message,'b',[True])
            if message.interface=='org.kde.kwin.Script' and message.member=='run':
                calls.append('run')
                self.server.send(Message(destination=message.sender,path='/org/kde/KandoHaptics',interface='org.kde.KandoHaptics',member='Ready',signature='s',body=['["window_focus", "application_switch"]']))
                return Message.new_method_return(message)
            return None
        self.server.add_message_handler(kwin)
        cfg=config()['kde']; cfg['enabled']=True; cfg['events']['application_switch']=Rule()
        task=asyncio.create_task(watch_kde(cfg,self.submit,self.cleared.append)); self.tasks.append(task)
        await eventually(lambda:'run' in calls)
        for kind,window,app in [('baseline','one','mail'),('focus','two','browser')]:
            await call(self.server,observer[0],'/org/kde/KandoHaptics','org.kde.KandoHaptics','Event','ssss',[kind,window,app,''])
        self.assertEqual(len(self.events),1)
        self.assertEqual(self.events[0][1],'application_switch')
        self.assertTrue(Path(loaded_path[0]).exists())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(calls,['unloadScript','loadScript','run','unloadScript'])
        self.assertFalse(Path(loaded_path[0]).exists())

if __name__=='__main__': unittest.main()
