// Test helper: reads {"entry":..., "aliases":[...], "now": ms} on stdin and prints validateOutbox's answer.
const { validateOutbox } = require('./stage_mail.gs');
let s = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (d) => (s += d));
process.stdin.on('end', () => {
  const i = JSON.parse(s);
  process.stdout.write(JSON.stringify(validateOutbox(i.entry, i.aliases, i.now)));
});
