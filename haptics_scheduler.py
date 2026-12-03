"""Small bounded scheduler: one active pattern and at most one pending per source."""
import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import time


@dataclass
class Job:
    source: str
    event: str
    rule: object
    created: float
    index: int = 0
    due: float = 0

    def expired(self, now):
        return now - self.created >= self.rule.max_age_ms / 1000


class Scheduler:
    def __init__(self, interval_ms, clock=time.monotonic):
        self.clock = clock
        self.interval = interval_ms / 1000
        self.pending = {}
        self.active = None
        self.last_finished = float('-inf')
        self.cooldowns = OrderedDict()
        self.changed = asyncio.Event()

    def clear(self, source=None):
        if source is None:
            self.pending.clear()
        else:
            self.pending.pop(source, None)
        if self.active and (source is None or self.active.source == source):
            self.active = None
        self.changed.set()

    def submit(self, source, event, rule, app=''):
        if source not in ('kando', 'notifications', 'kde'):
            raise ValueError('Unknown event source')
        now = self.clock()
        if not rule.enabled or app.casefold() in rule.exclude_apps:
            return False
        key = source, event, app.casefold()
        if now - self.cooldowns.get(key, float('-inf')) < rule.cooldown_ms / 1000:
            return False
        job = Job(source, event, rule, now, due=now)
        old = self.pending.get(source)
        if old and not old.expired(now) and old.rule.priority > rule.priority:
            return False
        # Preemption discards the rest of an old pattern; it never resumes later.
        if self.active and (self.active.rule.priority < rule.priority or
                            (self.active.source == source and self.active.rule.priority <= rule.priority)):
            self.active = None
        self.pending[source] = job
        self.cooldowns[key] = now
        self.cooldowns.move_to_end(key)
        while len(self.cooldowns) > 256:
            self.cooldowns.popitem(last=False)
        self.changed.set()
        return True

    def next(self):
        now = self.clock()
        self.pending = {key: job for key, job in self.pending.items() if not job.expired(now)}
        if self.active and self.active.expired(now):
            self.active = None
        if self.active is None and self.pending:
            # Highest priority first; newest wins ties, then stable source order.
            self.active = max(self.pending.values(), key=lambda j: (j.rule.priority, j.created, j.source))
            del self.pending[self.active.source]
        job = self.active
        if not job:
            return None, None
        wait = max(job.due, self.last_finished + self.interval) - now
        return job, max(0, min(wait, job.created + job.rule.max_age_ms/1000 - now))

    def finish(self, job):
        self.last_finished = self.clock()
        if self.active is job:
            job.index += 1
            if job.index == len(job.rule.pulses):
                self.active = None
            else:
                job.due = self.last_finished + job.rule.pulses[job.index][1] / 1000
        self.changed.set()
