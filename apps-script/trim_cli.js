// node apps-script/trim_cli.js < raw.eml   ->  {"eml": "...", "attachments": [...]}   (used by test_stage_mail.py)
const { trimRaw } = require('./stage_mail.gs');
let s = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (d) => (s += d));
process.stdin.on('end', () => process.stdout.write(JSON.stringify(trimRaw(s))));
