"""Strict TOML configuration; legacy top-level Kando options remain supported."""
from dataclasses import dataclass
from pathlib import Path
import tomllib

INTERACTIONS = {'openMenu', 'openSubmenu', 'closeMenu', 'closeSubmenu',
                'hoverParent', 'hoverCenter', 'hoverButton', 'hoverSubmenu',
                'selectButton', 'activateMenu'}
DESKTOP_EVENTS = {'window_focus', 'application_switch', 'monitor_switch',
                  'desktop_switch', 'tile', 'untile', 'maximize', 'restore'}
EFFECTS = dict(enumerate(('sharp-state-change', 'damp-state-change', 'sharp-collision',
    'damp-collision', 'subtle-collision', 'happy-alert', 'angry-alert', 'completed',
    'square', 'wave', 'firework', 'mad', 'knock', 'jingle', 'ringing')))
EFFECTS[27] = 'whisper-collision'
DEFAULT_EFFECTS = {'openMenu': 4, 'hoverButton': 4, 'hoverSubmenu': 4,
                   'openSubmenu': 0, 'selectButton': 0}


def effect_id(value):
    if type(value) is int and value in EFFECTS:
        return value
    if isinstance(value, str):
        key = value.lower().replace('_', '-').replace(' ', '-')
        for number, name in EFFECTS.items():
            if key == name:
                return number
    raise ValueError(f'Unknown waveform: {value!r}')


def table(value, allowed, where):
    if not isinstance(value, dict):
        raise ValueError(f'{where}: expected a TOML table')
    extra = set(value) - set(allowed)
    if extra:
        raise ValueError(f'{where}: unknown option(s): {", ".join(sorted(extra))}')
    return value


def integer(value, low, high, where):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{where}: expected integer {low}..{high}')
    return value


def boolean(value, where):
    if type(value) is not bool:
        raise ValueError(f'{where}: expected true or false')
    return value


def names(value, where):
    if not isinstance(value, list) or len(value) > 128 or any(not isinstance(x, str) or not x or len(x) > 256 for x in value):
        raise ValueError(f'{where}: expected up to 128 nonempty app names')
    return tuple(x.casefold() for x in value)


@dataclass(frozen=True)
class Rule:
    enabled: bool = True
    # Each delay is a minimum pause after the preceding pulse's acknowledgment.
    pulses: tuple = ((4, 0),)
    cooldown_ms: int = 0
    priority: int = 50
    max_age_ms: int = 180
    exclude_apps: tuple = ()


def rule(data, base, where):
    table(data, ('enabled', 'waveform', 'pattern', 'cooldown_ms', 'priority', 'max_age_ms', 'exclude_apps'), where)
    if 'waveform' in data and 'pattern' in data:
        raise ValueError(f'{where}: choose waveform or pattern, not both')
    pulses = base.pulses
    if 'waveform' in data:
        pulses = ((effect_id(data['waveform']), 0),)
    if 'pattern' in data:
        pattern = data['pattern']
        if not isinstance(pattern, list) or not 1 <= len(pattern) <= 8:
            raise ValueError(f'{where}.pattern: expected 1..8 pulses')
        result = []
        for i, pulse in enumerate(pattern):
            table(pulse, ('waveform', 'delay_ms'), f'{where}.pattern[{i}]')
            if 'waveform' not in pulse:
                raise ValueError(f'{where}.pattern[{i}]: waveform required')
            delay = integer(pulse.get('delay_ms', 0), 0, 2000, f'{where}.pattern[{i}].delay_ms')
            if i == 0 and delay:
                raise ValueError(f'{where}: first pulse delay_ms must be zero')
            result.append((effect_id(pulse['waveform']), delay))
        pulses = tuple(result)
    age = integer(data.get('max_age_ms', base.max_age_ms), 20, 10000, f'{where}.max_age_ms')
    if sum(delay for _, delay in pulses) >= age:
        raise ValueError(f'{where}: pulse delays must fit inside max_age_ms')
    return Rule(boolean(data.get('enabled', base.enabled), f'{where}.enabled'), pulses,
                integer(data.get('cooldown_ms', base.cooldown_ms), 0, 60000, f'{where}.cooldown_ms'),
                integer(data.get('priority', base.priority), 0, 100, f'{where}.priority'), age,
                names(data.get('exclude_apps', list(base.exclude_apps)), f'{where}.exclude_apps'))


def config(path=None):
    data = tomllib.loads(Path(path).read_text()) if path else {}
    table(data, ('device_name', 'min_interval_ms', 'max_age_ms', 'transport', 'effects', 'ipc_info',
                 'hardware', 'playback', 'kando', 'notifications', 'kde'), 'config')
    hardware = table(data.get('hardware', {}), ('device_name',), 'hardware')
    playback = table(data.get('playback', {}), ('min_interval_ms', 'max_age_ms'), 'playback')
    kando = table(data.get('kando', {}), ('enabled', 'transport', 'ipc_info', 'events'), 'kando')
    for section, keys in [(hardware, ('device_name',)), (playback, ('min_interval_ms', 'max_age_ms')),
                          (kando, ('transport', 'ipc_info'))]:
        if any(k in data and k in section for k in keys):
            raise ValueError('Do not specify the same option in legacy and section form')
    cfg = {'device_name': hardware.get('device_name', data.get('device_name', 'MX Master 4')),
           'min_interval_ms': playback.get('min_interval_ms', data.get('min_interval_ms', 45)),
           'max_age_ms': playback.get('max_age_ms', data.get('max_age_ms', 180)),
           'transport': kando.get('transport', data.get('transport', 'auto')),
           'kando_enabled': boolean(kando.get('enabled', True), 'kando.enabled')}
    if not isinstance(cfg['device_name'], str) or not 1 <= len(cfg['device_name']) <= 128:
        raise ValueError('hardware.device_name: expected a nonempty name')
    integer(cfg['min_interval_ms'], 20, 1000, 'playback.min_interval_ms')
    integer(cfg['max_age_ms'], 20, 2000, 'playback.max_age_ms')
    if cfg['transport'] not in ('auto', 'direct', 'flatpak'):
        raise ValueError('kando.transport: expected auto, direct, or flatpak')
    if 'ipc_info' in kando or 'ipc_info' in data:
        cfg['ipc_info'] = kando.get('ipc_info', data.get('ipc_info'))
        if not isinstance(cfg['ipc_info'], str) or not cfg['ipc_info']:
            raise ValueError('kando.ipc_info: expected a file path')
    legacy = table(data.get('effects', DEFAULT_EFFECTS.copy()), INTERACTIONS, 'effects')
    cfg['effects'] = {key: effect_id(value) for key, value in legacy.items() if value != 'off'}
    overrides = table(kando.get('events', {}), INTERACTIONS, 'kando.events')
    if 'effects' in data and overrides:
        raise ValueError('Use legacy effects or kando.events, not both')
    cfg['kando_rules'] = {}
    for name in INTERACTIONS:
        base = Rule(name in cfg['effects'], ((cfg['effects'].get(name, 4), 0),),
                    priority=80 if name == 'selectButton' else 70, max_age_ms=cfg['max_age_ms'])
        cfg['kando_rules'][name] = rule(overrides.get(name, {}), base, f'kando.events.{name}')

    notify = table(data.get('notifications', {}), ('enabled', 'respect_dnd', 'ignore_replacements',
        'allow_apps', 'block_apps', 'burst_cooldown_ms', 'default', 'urgency', 'apps'), 'notifications')
    nc = {key: boolean(notify.get(key, default), f'notifications.{key}') for key, default in
          [('enabled', False), ('respect_dnd', True), ('ignore_replacements', True)]}
    for key in ('allow_apps', 'block_apps'):
        nc[key] = names(notify.get(key, []), f'notifications.{key}')
    nc['burst_cooldown_ms'] = integer(notify.get('burst_cooldown_ms', 500), 0, 60000, 'notifications.burst_cooldown_ms')
    nc['default'] = rule(notify.get('default', {}), Rule(pulses=((5, 0),), cooldown_ms=1000,
                       priority=20, max_age_ms=1500), 'notifications.default')
    urgency = table(notify.get('urgency', {}), ('low', 'normal', 'critical'), 'notifications.urgency')
    nc['urgency'] = {k: rule(v, nc['default'], f'notifications.urgency.{k}') for k, v in urgency.items()}
    apps = notify.get('apps', {})
    if not isinstance(apps, dict) or len(apps) > 128:
        raise ValueError('notifications.apps: expected up to 128 app rules')
    nc['apps'] = {}
    for app, value in apps.items():
        names([app], 'notifications.apps')
        key = app.casefold()
        if key in nc['apps']:
            raise ValueError('notifications.apps: duplicate app after case folding')
        nc['apps'][key] = rule(value, nc['default'], 'notifications.apps.' + app)
    cfg['notifications'] = nc
    kde = table(data.get('kde', {}), ('enabled', 'exclude_apps', 'events'), 'kde')
    kc = {'enabled': boolean(kde.get('enabled', False), 'kde.enabled'),
          'exclude_apps': names(kde.get('exclude_apps', ['kando', 'menu.kando.kando']), 'kde.exclude_apps')}
    events = table(kde.get('events', {}), DESKTOP_EVENTS, 'kde.events')
    kc['events'] = {name: rule(events.get(name, {}), Rule(enabled=False, cooldown_ms=120,
                             priority=40, max_age_ms=250), f'kde.events.{name}') for name in DESKTOP_EVENTS}
    cfg['kde'] = kc
    return cfg
