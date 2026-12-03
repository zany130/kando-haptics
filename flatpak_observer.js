// Executed with Kando's bundled Node runtime in its existing Flatpak namespace.
// Receives only a loopback URL; never opens menus or changes Kando configuration.
const uri = process.argv[1];
if (!/^ws:\/\/127\.0\.0\.1:\d+$/.test(uri)) process.exit(2);
const ws = new WebSocket(uri);
const emit = value => process.stdout.write(JSON.stringify(value) + '\n');
const timer = setTimeout(() => process.exit(1), 5000);
ws.addEventListener('open', () => {
  clearTimeout(timer);
  ws.send(JSON.stringify({type: 'start-observing'}));
  emit({type: 'bridge-ready'});
});
ws.addEventListener('message', ({data}) => {
  if (typeof data !== 'string' || Buffer.byteLength(data) > 16384) return;
  try { emit(JSON.parse(data)); } catch {}
});
ws.addEventListener('close', () => process.exit(0));
ws.addEventListener('error', () => process.exit(1));
setInterval(() => {
  if (ws.readyState === WebSocket.OPEN) emit({type: 'bridge-heartbeat'});
}, 10000);
process.on('SIGTERM', () => { ws.close(); process.exit(0); });
