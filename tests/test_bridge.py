import asyncio
import contextlib
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, AsyncMock

import kando_haptics as k


def msg(interaction='hoverButton', path=None):
    return json.dumps({'type':'menu-interaction', 'interaction':interaction, 'path':[1] if path is None else path})


class Events(unittest.TestCase):
    def test_valid_and_invalid_schema(self):
        self.assertEqual(k.event(msg()), ('hoverButton',(1,)))
        for value in ['null', '[]', '{', msg(path=[True]), msg(path=[-1]), msg('unknown'), msg(path='1')]:
            self.assertIsNone(k.event(value))

    def test_error(self):
        with self.assertRaises(ValueError):
            k.event('{"type":"error","reason":"unsupported"}')

    def test_dedup_and_return_to_item(self):
        gate=k.Gate(k.config())
        self.assertEqual(gate.accept(('hoverButton',(1,))),4)
        self.assertIsNone(gate.accept(('hoverButton',(1,))))
        gate.accept(('hoverCenter',()))
        self.assertEqual(gate.accept(('hoverButton',(1,))),4)
        gate.accept(('closeMenu',()))
        self.assertEqual(gate.accept(('hoverButton',(1,))),4)

    def test_selection_priority_and_bounded_queue(self):
        bridge=k.Bridge(k.config()); bridge.ready=True
        bridge.receive(('selectButton',(1,)))
        for i in range(100): bridge.receive(('hoverButton',(i,)))
        self.assertEqual(len(bridge.scheduler.pending),1)
        self.assertEqual(bridge.scheduler.pending['kando'].rule.pulses,((0,0),))
        bridge.receive(('hoverButton',(200,)))
        bridge.receive(None)
        self.assertFalse(bridge.scheduler.pending)

    def test_no_buffering_when_disconnected(self):
        bridge=k.Bridge(k.config()); bridge.receive(('hoverButton',(1,)))
        self.assertFalse(bridge.scheduler.pending)

    def test_config_validation(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'config.toml'
            for text in ['min_interval_ms = 0','transport = "remote"','[effects]\nfake = 0','[effects]\nhoverButton = 99']:
                p.write_text(text)
                with self.assertRaises(ValueError): k.config(p)
            p.write_text('[effects]\nhoverButton = "off"\nselectButton = "sharp-state-change"')
            self.assertEqual(k.config(p)['effects'],{'selectButton':0})

    def test_ipc_rereads_port_and_rejects_version(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ipc.json'
            for port in (1001,1002):
                p.write_text(json.dumps({'port':port,'apiVersion':2}))
                self.assertTrue(k.ipc_uri(p).endswith(str(port)))
            for data in [{'port':True,'apiVersion':2},{'port':1001,'apiVersion':1}]:
                p.write_text(json.dumps(data))
                with self.assertRaises(ValueError): k.ipc_uri(p)


class Protocol(unittest.TestCase):
    def setUp(self):
        self.client,self.server=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.client.setblocking(False)
        self.h=k.HID.__new__(k.HID)
        self.h.fd=self.client.fileno(); self.h.swid=0
        self.h.slot=2; self.h.feature=11; self.h.mask=0x7fff

    def tearDown(self):
        self.client.close(); self.server.close()

    def exchange(self, responder):
        def run():
            data=self.server.recv(64)
            responder(data)
        t=threading.Thread(target=run); t.start()
        return t

    def test_twenty_byte_playback_and_foreign_reply_filter(self):
        packets=[]
        def respond(packet):
            packets.append(packet)
            self.server.send(bytes((0x11,2,11,0x4b))+bytes(16)) # Solaar
            self.server.send(bytes((0x11,3,11,packet[3]))+bytes(16)) # other slot
            self.server.send(packet)
        t=self.exchange(respond)
        self.assertGreaterEqual(self.h.play(0),0); t.join()
        self.assertEqual(packets,[bytes.fromhex('11020b41')+bytes(16)])

    def test_error_reply_and_timeout(self):
        t=self.exchange(lambda p:self.server.send(bytes((0x11,2,0xff,p[2],p[3],9))+bytes(14)))
        with self.assertRaises(k.ProtocolError): self.h.play(0)
        t.join()
        with self.assertRaises(TimeoutError): self.h.request(2,11,4,timeout=.01)

    def test_topology_invalidates_before_write(self):
        self.server.send(bytes((0x10,2,0x41,0,0,0,0)))
        with self.assertRaises(k.TopologyChanged): self.h.play(0)

    def test_unsupported_effect_is_never_written(self):
        with self.assertRaises(ValueError): self.h.play(27)

    def test_dynamic_feature_index_and_mask(self):
        def reply(slot,feature,function,params=b'',**kwargs):
            if feature==0 and function==1: return b'\4\5'+params[2:3]+bytes(13)
            if feature==0: return bytes((3 if params==b'\0\5' else 0x17,))+bytes(15)
            if feature==3 and function==0: return b'\x0b'+bytes(15)
            if feature==3: return b'MX Master 4'+bytes(5)
            return bytes(4)+(1<<4).to_bytes(4,'big')+bytes(8)
        self.h.request=reply
        self.assertTrue(self.h.bind(4,'MX Master 4'))
        self.assertEqual((self.h.slot,self.h.feature,self.h.mask),(4,0x17,16))
        self.assertFalse(self.h.bind(4,'Different mouse'))

    def test_permission_error_is_explained(self):
        with patch.object(k,'receivers',return_value=[Path('/dev/fake')]), patch.object(k,'HID',side_effect=PermissionError('denied')):
            with self.assertRaisesRegex(OSError,'denied'): k.discover('MX Master 4')


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_flatpak_multiple_instances_try_reachable_namespace(self):
        attempted=[]; callbacks=[]
        async def fake_relay(uri, callback, instance):
            attempted.append(instance)
            if instance=='111': raise OSError('No IPC listener')
            callback(('openMenu',()))
            raise asyncio.CancelledError
        with patch.object(k,'running_kando_instances',AsyncMock(return_value=['111','222'])), patch.object(k,'relay_instance',fake_relay):
            with self.assertRaises(asyncio.CancelledError): await k.relay('ws://127.0.0.1:1234',callbacks.append)
        self.assertEqual(attempted,['111','222'])
        self.assertIn(('openMenu',()),callbacks)
        self.assertEqual(callbacks[-1],None)

    async def test_flatpak_instance_list_filters_other_apps(self):
        output='Application Instance\nmenu.kando.Kando 111\nother.app 222\nmenu.kando.Kando 111\nmenu.kando.Kando invalid\nmenu.kando.Kando 333\n'
        self.assertEqual(k.kando_instances(output),['111','333'])

    async def test_flatpak_no_instances_is_recoverable(self):
        with patch.object(k,'running_kando_instances',AsyncMock(return_value=[])):
            with self.assertRaises(OSError): await k.relay('ws://127.0.0.1:1234',lambda x:None)

    async def test_actual_websocket_subscription(self):
        from websockets.asyncio.server import serve
        subscribed=[]; events=[]
        async def handler(ws):
            subscribed.append(json.loads(await ws.recv()))
            await ws.send(msg('openMenu',[])); await ws.send(msg())
            await ws.close()
        async with serve(handler,'127.0.0.1',0) as server:
            port=server.sockets[0].getsockname()[1]
            await k.direct(f'ws://127.0.0.1:{port}',events.append)
        self.assertEqual(subscribed,[{'type':'start-observing'}])
        self.assertEqual(events,[None,('openMenu',()),('hoverButton',(1,))])

    async def test_kando_restart_rereads_new_port(self):
        from websockets.asyncio.server import serve
        received=[]
        async def handler(ws):
            await ws.recv()
            await ws.send(msg('hoverButton',[ws.local_address[1]]))
            await ws.close()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'ipc.json'
            cfg=k.config(); cfg.update(ipc_info=str(path),transport='direct')
            async with serve(handler,'127.0.0.1',0) as first:
                p1=first.sockets[0].getsockname()[1]
                path.write_text(json.dumps({'port':p1,'apiVersion':2}))
                task=asyncio.create_task(k.observe(cfg,lambda item:received.append(item) if item else None))
                for _ in range(100):
                    if received: break
                    await asyncio.sleep(.01)
                self.assertTrue(received)
            async with serve(handler,'127.0.0.1',0) as second:
                p2=second.sockets[0].getsockname()[1]
                path.write_text(json.dumps({'port':p2,'apiVersion':2}))
                for _ in range(200):
                    if ('hoverButton',(p2,)) in received: break
                    await asyncio.sleep(.01)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
                self.assertIn(('hoverButton',(p2,)),received)

    async def test_cancel_waits_for_hid_io(self):
        finished=[]
        def operation(): time.sleep(.04); finished.append(True)
        task=asyncio.create_task(k.blocking(operation))
        await asyncio.sleep(.01); task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(finished,[True])

    async def test_worker_rate_limits_and_discards_stale_events(self):
        class Fake:
            name='MX Master 4'; path='/dev/fake'; slot=2; feature=11; mask=0xffff
            def __init__(self): self.times=[]; self.closed=False
            def play(self,e): self.times.append(time.monotonic()); return 1
            def close(self): self.closed=True
            def bind(self,*a): return True
        fake=Fake(); bridge=k.Bridge(k.config())
        with patch.object(k,'discover',return_value=fake):
            task=asyncio.create_task(bridge.worker())
            for _ in range(100):
                if bridge.ready: break
                await asyncio.sleep(.001)
            bridge.receive(('hoverButton',(99,)))
            bridge.scheduler.pending['kando'].created -= 10
            await asyncio.sleep(.02)
            self.assertEqual(fake.times,[])
            bridge.receive(('hoverButton',(1,)))
            await asyncio.sleep(.02)
            bridge.receive(('hoverButton',(2,)))
            await asyncio.sleep(.08)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(len(fake.times),2)
        self.assertGreaterEqual(fake.times[1]-fake.times[0],.044)
        self.assertTrue(fake.closed)

    async def test_receiver_recovery_does_not_replay_failed_pulse(self):
        class Fake:
            name='MX Master 4'; path='/dev/fake'; slot=2; feature=11; mask=0xffff
            def __init__(self,fail): self.fail=fail; self.calls=0
            def play(self,e):
                self.calls+=1
                if self.fail: raise TimeoutError('lost')
                return 1
            def close(self): pass
        first,second=Fake(True),Fake(False)
        bridge=k.Bridge(k.config())
        with patch.object(k,'discover',side_effect=[first,second]):
            task=asyncio.create_task(bridge.worker())
            for _ in range(100):
                if bridge.ready: break
                await asyncio.sleep(.001)
            bridge.receive(('selectButton',(1,)))
            await asyncio.sleep(.05)
            self.assertEqual(first.calls,1); self.assertEqual(second.calls,0)
            bridge.receive(('selectButton',(2,)))
            await asyncio.sleep(.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            self.assertEqual(second.calls,1)


if __name__=='__main__': unittest.main()
