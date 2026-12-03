import asyncio
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from haptics_config import config, Rule
from haptics_scheduler import Scheduler
from desktop_events import NotificationPolicy, DesktopPolicy
from desktop_bus import supervise
import kando_haptics as k


class Clock:
    def __init__(self): self.now=100.
    def __call__(self): return self.now
    def advance(self, n): self.now+=n


class ConfigTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'config.toml'; p.write_text(text)
            return config(p)

    def test_legacy_defaults_and_optional_off(self):
        cfg=config()
        self.assertFalse(cfg['notifications']['enabled']); self.assertFalse(cfg['kde']['enabled'])
        self.assertTrue(cfg['kando_enabled'])
        cfg=self.load('[effects]\nselectButton = 0\nopenMenu = "off"')
        self.assertTrue(cfg['kando_rules']['selectButton'].enabled)
        self.assertFalse(cfg['kando_rules']['openMenu'].enabled)
        self.assertFalse(cfg['kando_rules']['hoverButton'].enabled)

    def test_new_example_is_valid(self):
        cfg=config(Path(__file__).parents[1]/'config.example.toml')
        self.assertFalse(cfg['kde']['enabled'])
        self.assertEqual(len(cfg['notifications']['urgency']['critical'].pulses),2)

    def test_rejects_invalid_options_and_types(self):
        invalid=['[kde]\nenabled="yes"','[notifications]\nallow_apps="mail"',
          '[notifications]\nrespect_dnd=1', '[kde.events.invalid]\nenabled=true',
          '[hardware]\ndevice_name=5', '[playback]\nmin_interval_ms=true',
          'transport="invalid"','[kando]\nipc_info=42',
          'device_name="a"\n[hardware]\ndevice_name="b"',
          '[kde.events.window_focus]\npriority=101',
          '[notifications.default]\npattern=[]',
          '[notifications.default]\npattern=[{waveform=0, delay_ms=1}]',
          '[notifications.default]\nwaveform=0\npattern=[{waveform=0}]',
          '[notifications.default]\npattern=[{waveform=0},{waveform=0,delay_ms=1500}]',
          '[notifications.default]\nwaveform=256',
          '[notifications.apps.Mail]\nwaveform=0\n[notifications.apps.mail]\nwaveform=1']
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(ValueError): self.load(text)

    def test_app_rule_overrides_inherit_default(self):
        cfg=self.load('[notifications.default]\ncooldown_ms=250\n[notifications.apps.mail]\nwaveform="knock"')
        self.assertEqual(cfg['notifications']['apps']['mail'].pulses,((12,0),))
        self.assertEqual(cfg['notifications']['apps']['mail'].cooldown_ms,250)


class SchedulerTests(unittest.TestCase):
    def setUp(self): self.clock=Clock(); self.s=Scheduler(45,self.clock)
    def rule(self, **kw): return replace(Rule(max_age_ms=1000),**kw)

    def test_pattern_spacing_and_global_interval(self):
        self.s.submit('notifications','notify',self.rule(pulses=((5,0),(0,120))))
        job,delay=self.s.next(); self.assertEqual(delay,0)
        self.s.finish(job)
        self.assertAlmostEqual(self.s.next()[1],.12)
        self.clock.advance(.12)
        self.assertEqual(self.s.next()[1],0)
        self.s.finish(job); self.assertIsNone(self.s.next()[0])

    def test_kando_interrupts_pattern_and_never_resumes(self):
        self.s.submit('notifications','notify',self.rule(priority=20,pulses=((5,0),(5,100))))
        old,_=self.s.next(); self.s.finish(old)
        self.s.submit('kando','selectButton',self.rule(priority=80))
        new,_=self.s.next(); self.assertEqual(new.source,'kando')
        self.s.finish(new); self.assertIsNone(self.s.next()[0])

    def test_preemption_during_hid_write_keeps_rate_limit(self):
        self.s.submit('notifications','notify',self.rule(priority=20))
        old,_=self.s.next()
        self.s.submit('kando','selectButton',self.rule(priority=80))
        self.s.finish(old) # hardware already in flight, but must not finish new job
        new,delay=self.s.next(); self.assertEqual(new.index,0); self.assertAlmostEqual(delay,.045)

    def test_simultaneous_sources_and_newest_tie(self):
        for source,priority in [('notifications',20),('kde',40),('kando',70)]:
            self.s.submit(source,'event',self.rule(priority=priority))
        order=[]
        for _ in range(3):
            job,_=self.s.next(); order.append(job.source); self.s.finish(job); self.clock.advance(.05)
        self.assertEqual(order,['kando','kde','notifications'])

    def test_expire_entire_pattern(self):
        self.s.submit('notifications','notify',self.rule(max_age_ms=200,pulses=((5,0),(5,100))))
        job,_=self.s.next(); self.s.finish(job); self.clock.advance(.3)
        self.assertEqual(self.s.next(),(None,None))

    def test_queue_and_cooldown_memory_bounded(self):
        for i in range(1000): self.s.submit('notifications','notify',self.rule(),str(i))
        self.assertEqual(len(self.s.pending),1); self.assertLessEqual(len(self.s.cooldowns),256)

    def test_source_failure_does_not_clear_other_sources(self):
        self.s.submit('notifications','notify',self.rule())
        self.s.submit('kando','openMenu',self.rule())
        self.s.clear('notifications'); self.assertEqual(set(self.s.pending),{'kando'})

    def test_rule_cooldown_and_exclusion(self):
        r=self.rule(cooldown_ms=200,exclude_apps=('skip',))
        self.assertFalse(self.s.submit('kde','focus',r,'SKIP'))
        self.assertTrue(self.s.submit('kde','focus',r,'mail'))
        self.assertFalse(self.s.submit('kde','focus',r,'MAIL'))
        self.clock.advance(.21); self.assertTrue(self.s.submit('kde','focus',r,'mail'))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock(); self.sent=[]
        self.cfg=config()
        self.cfg['notifications']['enabled']=True; self.cfg['kde']['enabled']=True
    def submit(self,*args): self.sent.append(args); return args[2].enabled and args[3] not in args[2].exclude_apps
    def notify(self):
        n=NotificationPolicy(self.cfg['notifications'],self.submit,self.clock); n.inhibited=False; return n

    def test_dnd_unknown_and_active_silent(self):
        n=self.notify()
        for state in (None,True):
            n.inhibited=state; self.assertFalse(n.notify(1,'mail',0,1))
        self.assertFalse(self.sent)
        n.inhibited=False; self.assertTrue(n.notify(1,'mail',0,1))

    def test_allow_block_replacement(self):
        cfg=self.cfg['notifications']; cfg['allow_apps']=('mail','blocked'); cfg['block_apps']=('blocked',)
        n=self.notify()
        for app,replaces in [('other',0),('blocked',0),('mail',5)]: self.assertFalse(n.notify(1,app,replaces,1))
        self.assertTrue(n.notify(1,'MAIL',0,1))

    def test_replacements_can_be_enabled_after_cooldown(self):
        self.cfg['notifications']['ignore_replacements']=False
        n=self.notify()
        self.assertTrue(n.notify(1,'mail',0,1))
        self.clock.advance(1.1)
        self.assertTrue(n.notify(1,'mail',1,1))

    def test_each_desktop_event_can_be_disabled_independently(self):
        cfg=self.cfg['kde']
        for name in cfg['events']:
            scheduler=Scheduler(45,self.clock)
            rules={key:replace(value,enabled=True) for key,value in cfg['events'].items()}
            rules[name]=replace(rules[name],enabled=False)
            policy=DesktopPolicy(dict(cfg,events=rules),scheduler.submit)
            policy.receive(name,'window','app','')
            self.assertFalse(scheduler.pending, name)
            other='maximize' if name!='maximize' else 'restore'
            policy.receive(other,'window','app','')
            self.assertIn('kde',scheduler.pending, other)

    def test_urgency_and_app_precedence(self):
        cfg=self.cfg['notifications']; cfg['urgency']['critical']=Rule(pulses=((6,0),))
        cfg['apps']['mail']=Rule(pulses=((12,0),))
        n=self.notify(); n.notify(1,'mail',0,2)
        self.assertEqual(self.sent[-1][2].pulses,((12,0),))
        self.clock.advance(1); n.notify(2,'other',0,2)
        self.assertEqual(self.sent[-1][2].pulses,((6,0),))

    def test_duplicates_and_cross_app_bursts(self):
        n=self.notify(); self.assertTrue(n.notify(1,'mail',0,1))
        self.assertFalse(n.notify(1,'mail',0,1)); self.assertFalse(n.notify(2,'chat',0,1))
        self.clock.advance(1); self.assertTrue(n.notify(3,'chat',0,1))
        self.assertEqual(len(self.sent),2)

    def test_window_versus_app_no_double_pulse(self):
        cfg=self.cfg['kde']
        for name in ('window_focus','application_switch'): cfg['events'][name]=Rule()
        p=DesktopPolicy(cfg,self.submit)
        p.receive('baseline','window1','mail','')
        p.receive('focus','window2','mail','')
        p.receive('focus','window3','browser','')
        p.receive('focus','window3','browser','')
        self.assertEqual([x[1] for x in self.sent],['window_focus','application_switch'])

    def test_overlay_focus_is_ignored(self):
        cfg=self.cfg['kde']; cfg['events']['application_switch']=Rule()
        p=DesktopPolicy(cfg,self.submit); p.receive('baseline','w1','mail','')
        p.receive('focus','overlay','kando',''); p.receive('focus','w1','mail','')
        self.assertFalse(self.sent)

    def test_window_fallback_when_app_event_disabled(self):
        cfg=self.cfg['kde']; cfg['events']['window_focus']=Rule()
        p=DesktopPolicy(cfg,self.submit); p.receive('baseline','w1','mail','')
        p.receive('focus','w2','browser','')
        self.assertEqual(self.sent[-1][1],'window_focus')

    def test_no_sensitive_fields_retained(self):
        n=self.notify(); n.notify(1,'mail',0,1)
        self.assertEqual(set(n.__dict__),{'cfg','submit','clock','inhibited','last','seen'})
        p=DesktopPolicy(self.cfg['kde'],self.submit)
        self.assertFalse(p.receive('caption','window','app','private title'))
        self.assertNotIn('private title',repr(p.__dict__))


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_observer_failure_retries_independently(self):
        calls=[]; clear=[]
        async def fail(*args): calls.append(1); raise OSError('PRIVATE-NOTIFICATION-BODY')
        with self.assertLogs('kando-haptics',level='WARNING') as logs:
            task=asyncio.create_task(supervise('notifications',fail,{},None,clear.append))
            await asyncio.sleep(1.05); task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(len(calls),2); self.assertIn('notifications',clear)
        self.assertNotIn('PRIVATE-NOTIFICATION-BODY',str(logs.output))

    async def test_dry_run_never_opens_hardware(self):
        b=k.Bridge(config(),dry_run=True)
        with patch.object(k,'discover',side_effect=AssertionError('hardware opened')):
            task=asyncio.create_task(b.worker())
            b.receive(('openMenu',()))
            await asyncio.sleep(.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertIsNone(b.scheduler.active); self.assertFalse(b.scheduler.pending)

    async def test_unsupported_pattern_is_skipped_whole(self):
        class Fake:
            name='test';path='/dev/fake';slot=2;feature=11;mask=1
            def close(self): pass
            def play(self,*args): raise AssertionError('unsupported pattern played')
        cfg=config(); cfg['kando_rules']['openMenu']=Rule(pulses=((0,0),(5,50)))
        b=k.Bridge(cfg)
        with patch.object(k,'discover',return_value=Fake()):
            task=asyncio.create_task(b.worker())
            for _ in range(100):
                if b.ready: break
                await asyncio.sleep(.001)
            with self.assertLogs('kando-haptics',level='WARNING'):
                b.receive(('openMenu',())); await asyncio.sleep(.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task

if __name__=='__main__': unittest.main()
