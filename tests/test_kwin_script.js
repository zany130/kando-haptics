// Execute the actual observer in a small KWin API fixture; no desktop access.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
function signal() {
    const slots = [];
    return {connect: fn => slots.push(fn), emit: (...args) => slots.forEach(fn => fn(...args))};
}
const win = {normalWindow:true, internalId:'w1', desktopFileName:'mail',
    resourceClass:'fallback', maximizeMode:0, tile:null,
    maximizedChanged:signal(), tileChanged:signal()};
const output1 = {}, output2 = {};
let output = output1;
const ws = {activeWindow:win, windowActivated:signal(), currentDesktop:{},
    currentDesktopChanged:signal(), cursorPosChanged:signal(), cursorPos:{},
    screenAt:() => output, windowList:() => [win], windowAdded:signal()};
const calls = [];
const context = {workspace:ws, callDBus:(...args) => calls.push(args),
    HAPTICS_EVENTS:Object.fromEntries(['window_focus','application_switch','monitor_switch',
        'desktop_switch','maximize','restore','tile','untile'].map(x=>[x,true]))};
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), context);
const events = () => calls.filter(x=>x[3]==='Event').map(x=>x.slice(4));
assert.deepEqual(events(), [['baseline','w1','mail','']]);
ws.windowActivated.emit(win);
output=output2; ws.cursorPosChanged.emit(); ws.cursorPosChanged.emit();
ws.currentDesktop={}; ws.currentDesktopChanged.emit(); ws.currentDesktopChanged.emit();
win.maximizeMode=3; win.maximizedChanged.emit(); win.maximizedChanged.emit();
win.maximizeMode=0; win.maximizedChanged.emit();
win.tile={}; win.tileChanged.emit(); win.tileChanged.emit();
win.tile=null; win.tileChanged.emit();
assert.deepEqual(events().map(x=>x[0]), ['baseline','focus','monitor_switch','desktop_switch','maximize','restore','tile','untile']);
assert.equal(calls.filter(x=>x[3]==='Ready').length,1);
// Reduced KWin API: unsupported optional signals cause no crash or fabricated events.
const reduced=[];
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), {
    workspace:{activeWindow:null,windowActivated:signal(),windowList:()=>[]},
    callDBus:(...args)=>reduced.push(args), HAPTICS_EVENTS:{window_focus:true}});
assert.deepEqual(JSON.parse(reduced.find(x=>x[3]==='Ready')[4]),['window_focus','application_switch']);
console.log('KWin JavaScript event and capability tests passed');
