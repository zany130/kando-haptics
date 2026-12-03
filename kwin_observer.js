// MIT, Copyright (c) 2026 zany130. Uses the documented KWin scripting API.
// No titles, coordinates, input simulation, or changes to window state.
(function () {
    'use strict';
    const wanted = typeof HAPTICS_EVENTS === 'undefined' ? {} : HAPTICS_EVENTS;
    const capabilities = [];
    function send(kind, window, app, value) {
        callDBus('org.kde.KandoHaptics', '/org/kde/KandoHaptics',
                 'org.kde.KandoHaptics', 'Event', kind, window, app, value);
    }
    function normal(w) { return w && (w.normalWindow || w.dialog); }
    function id(w) { return w && w.internalId ? String(w.internalId) : ''; }
    function app(w) { return w ? String(w.desktopFileName || w.resourceClass || '') : ''; }
    function available(signal) { return signal && typeof signal.connect === 'function'; }
    function focus(w) {
        if (normal(w)) send('focus', id(w), app(w), '');
    }
    if (available(workspace.windowActivated)) {
        capabilities.push('window_focus', 'application_switch');
        if (wanted.window_focus || wanted.application_switch) {
            workspace.windowActivated.connect(focus);
            const w = workspace.activeWindow;
            send('baseline', normal(w) ? id(w) : '', normal(w) ? app(w) : '', '');
        }
    }
    if (available(workspace.currentDesktopChanged)) {
        capabilities.push('desktop_switch');
        if (wanted.desktop_switch) {
            let desktop = workspace.currentDesktop;
            workspace.currentDesktopChanged.connect(function () {
                const next = workspace.currentDesktop;
                if (next !== desktop) {
                    desktop = next;
                    send('desktop_switch', '', app(workspace.activeWindow), '');
                }
            });
        }
    }
    if (available(workspace.cursorPosChanged) && typeof workspace.screenAt === 'function') {
        capabilities.push('monitor_switch');
        if (wanted.monitor_switch) {
            let output = workspace.screenAt(workspace.cursorPos);
            workspace.cursorPosChanged.connect(function () {
                const next = workspace.screenAt(workspace.cursorPos);
                if (next && next !== output) {
                    if (output) send('monitor_switch', '', app(workspace.activeWindow), '');
                    output = next;
                }
            });
        }
    }
    function attach(w) {
        if (!normal(w)) return;
        if (available(w.maximizedChanged) && typeof w.maximizeMode === 'number') {
            if (capabilities.indexOf('maximize') < 0) capabilities.push('maximize', 'restore');
            if (wanted.maximize || wanted.restore) {
                let mode = w.maximizeMode;
                w.maximizedChanged.connect(function () {
                    const next = w.maximizeMode;
                    if (next !== mode) {
                        mode = next;
                        send(next ? 'maximize' : 'restore', id(w), app(w), '');
                    }
                });
            }
        }
        if (available(w.tileChanged) && typeof w.tile !== 'undefined') {
            if (capabilities.indexOf('tile') < 0) capabilities.push('tile', 'untile');
            if (wanted.tile || wanted.untile) {
                let tile = w.tile;
                w.tileChanged.connect(function () {
                    const next = w.tile;
                    if (next !== tile) {
                        tile = next;
                        send(next ? 'tile' : 'untile', id(w), app(w), '');
                    }
                });
            }
        }
    }
    if (typeof workspace.windowList === 'function') workspace.windowList().forEach(attach);
    if (available(workspace.windowAdded)) workspace.windowAdded.connect(attach);
    callDBus('org.kde.KandoHaptics', '/org/kde/KandoHaptics',
             'org.kde.KandoHaptics', 'Ready', JSON.stringify(capabilities));
}());
