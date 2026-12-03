"""Privacy-preserving policies; no notification body/title or window caption retained."""
from collections import OrderedDict
import time


def app_id(value):
    return value.casefold() if isinstance(value, str) and len(value) <= 256 else ''


class NotificationPolicy:
    def __init__(self, cfg, submit, clock=time.monotonic):
        self.cfg, self.submit, self.clock = cfg, submit, clock
        self.inhibited = None
        self.last = float('-inf')
        self.seen = OrderedDict()

    def notify(self, identity, app, replaces, urgency):
        app = app_id(app)
        if not self.cfg['enabled'] or not app:
            return False
        if self.cfg['respect_dnd'] and self.inhibited is not False:
            return False
        if self.cfg['ignore_replacements'] and replaces:
            return False
        if app in self.cfg['block_apps'] or (self.cfg['allow_apps'] and app not in self.cfg['allow_apps']):
            return False
        level = ('low', 'normal', 'critical')[urgency if type(urgency) is int and 0 <= urgency <= 2 else 1]
        rule = self.cfg['apps'].get(app, self.cfg['urgency'].get(level, self.cfg['default']))
        now = self.clock()
        if identity in self.seen and now - self.seen[identity] < rule.cooldown_ms / 1000:
            return False
        self.seen[identity] = now
        self.seen.move_to_end(identity)
        while len(self.seen) > 256:
            self.seen.popitem(last=False)
        if now - self.last < self.cfg['burst_cooldown_ms']/1000:
            return False
        if self.submit('notifications', 'notify', rule, app):
            self.last = now
            return True
        return False


class DesktopPolicy:
    def __init__(self, cfg, submit):
        self.cfg, self.submit = cfg, submit
        self.window = self.app = None

    def receive(self, kind, window, app, value):
        if not all(isinstance(x, str) and len(x) <= 256 for x in (kind, window, app, value)):
            return False
        app = app_id(app)
        if not self.cfg['enabled']:
            return False
        if kind == 'baseline':
            self.window, self.app = (window or None, app or None) if app not in self.cfg['exclude_apps'] else (None, None)
            return False
        if kind == 'focus':
            if not window or not app or app in self.cfg['exclude_apps']:
                return False
            previous_window, previous_app = self.window, self.app
            self.window, self.app = window, app
            if previous_window is None or previous_window == window:
                return False
            # Exactly one event per activation. An app rule wins when enabled;
            # if excluded/cooling down it is not replaced with a focus pulse.
            kind = 'application_switch' if previous_app != app and self.cfg['events']['application_switch'].enabled else 'window_focus'
        if kind not in self.cfg['events'] or app in self.cfg['exclude_apps']:
            return False
        return self.submit('kde', kind, self.cfg['events'][kind], app)
