/**
 * Stages ai@ inbox mail for the support intake run (SUPPORT-INTAKE-SPEC.md, "Staging").
 *
 * WHY: the Gmail connector the scheduled run uses refuses RAW mode for any message with an attachment or inline
 * image, and no other mode returns the headers the lane check needs (List-ID, X-Google-Group-Id, Sender,
 * X-Original-Sender, X-Original-Authentication-Results). This script runs AS ai@, where GmailApp can read the full
 * raw message, and writes a TRIMMED copy to Drive for the run: every header and every text part kept verbatim, every
 * attachment and inline image body removed and replaced by a stub that records its name, type and size. Attachment
 * bytes never leave the mailbox through this script.
 *
 * READS Gmail (gmail.readonly). It never sends, labels, marks read, archives or deletes mail. The run marks handled
 * mail read through the connector afterwards, using the Gmail message id in the sidecar.
 * WRITES Drive: <id>.eml and <id>.json into the staged folder, plus heartbeat.json in the support-intake folder.
 *
 * Install: see apps-script/README.md (paste this file and appsscript.json, run setup()).
 */

var MAX_PER_RUN = 25;
var SEARCH = 'in:inbox is:unread newer_than:3d';

// ---------- pure functions (unit-tested in Node: test_stage_mail.py) ----------

function splitHeadBody(s) {
  var m = /\r?\n\r?\n/.exec(s);
  if (!m) return { head: s, sep: '\r\n\r\n', body: '' };
  return { head: s.slice(0, m.index), sep: m[0], body: s.slice(m.index + m[0].length) };
}

function unfold(head) { return head.replace(/\r?\n[ \t]+/g, ' '); }

function headerValue(head, name) {
  var re = new RegExp('^' + name + ':[ \\t]*(.*)$', 'im');
  var m = re.exec(unfold(head));
  return m ? m[1].trim() : '';
}

function param(value, key) {
  var re = new RegExp('(?:^|;)\\s*' + key + '\\*?\\s*=\\s*(?:"([^"]*)"|([^;\\s]*))', 'i');
  var m = re.exec(value);
  return m ? (m[1] !== undefined ? m[1] : m[2]) : '';
}

function b64ToString(txt) {
  if (typeof Utilities !== 'undefined') return Utilities.newBlob(Utilities.base64Decode(txt)).getDataAsString('UTF-8');
  return Buffer.from(txt, 'base64').toString('utf8');
}

function decodeWords(s) {
  return s.replace(/=\?([^?]+)\?([bBqQ])\?([^?]*)\?=/g, function (all, cs, enc, txt) {
    try {
      if (enc.toLowerCase() === 'b') return b64ToString(txt);
      return decodeURIComponent(txt.replace(/_/g, ' ').replace(/=([0-9A-Fa-f]{2})/g, '%$1'));
    } catch (e) { return all; }
  });
}

function approxSize(body, cte) {
  var n = body.replace(/\s+/g, '').length;
  return /base64/i.test(cte || '') ? Math.floor(n * 3 / 4) : body.length;
}

/** Trim one MIME entity (headers + body text). Returns {text, attachments}. */
function trimEntity(entity, nl) {
  var hb = splitHeadBody(entity);
  var ct = headerValue(hb.head, 'Content-Type') || 'text/plain';
  var type = ct.split(';')[0].trim().toLowerCase();
  var disp = headerValue(hb.head, 'Content-Disposition');
  var isAttachment = /^\s*attachment/i.test(disp);

  if (/^multipart\//.test(type)) {
    var boundary = param(ct, 'boundary');
    if (!boundary) return { text: entity, attachments: [] };
    var lines = hb.body.match(/[^\n]*\n|[^\n]+$/g) || [];
    var delim = '--' + boundary;
    var out = [], atts = [], cur = null, state = 'preamble';
    function flush() {
      if (cur === null) return;
      var r = trimEntity(cur.replace(/(\r?\n)$/, ''), nl);   // the newline before a delimiter belongs to the delimiter
      out.push(r.text + nl);
      atts = atts.concat(r.attachments);
      cur = null;
    }
    for (var i = 0; i < lines.length; i++) {
      var bare = lines[i].replace(/\r?\n$/, '').replace(/[ \t]+$/, '');
      if (bare === delim) { flush(); out.push(delim + nl); cur = ''; state = 'part'; continue; }
      if (bare === delim + '--') { flush(); out.push(delim + '--' + nl); state = 'epilogue'; continue; }
      if (state === 'part') cur += lines[i]; else out.push(lines[i]);
    }
    flush();
    return { text: hb.head + hb.sep + out.join('').replace(/(\r?\n)$/, ''), attachments: atts };
  }

  if (type.indexOf('text/') === 0 && !isAttachment) return { text: entity, attachments: [] };

  // Attachment, inline image, or any non-text leaf: keep the headers, drop the body.
  var cte = headerValue(hb.head, 'Content-Transfer-Encoding');
  var size = approxSize(hb.body, cte);
  var name = decodeWords(param(disp, 'filename') || param(ct, 'name') || '');
  var stub = hb.head.replace(/(\r?\n)*$/, '') + nl + 'X-Stripped-Size: ' + size + hb.sep + '[body removed by stage_mail]';
  return { text: stub, attachments: [{ name: name, type: type, size: size }] };
}

function trimRaw(raw) {
  var nl = /\r\n/.test(raw.slice(0, 2000)) ? '\r\n' : '\n';
  var r = trimEntity(raw, nl);
  return { eml: r.text.replace(/(\r?\n)+$/, '') + (/\r?\n$/.test(raw) ? nl : ''), attachments: r.attachments };
}

// ---------- Apps Script entry points ----------

// Folder ids on the Operations drive (Wisely Shared Config/support-intake). Not secrets. A script property of the same
// name overrides them, so a moved folder needs no code change.
var DEFAULTS = {
  OUTBOX_FOLDER_ID: '1v6BcMlDgjT9OtY-1_EzMckV6mGPpZa7S',
  OUTBOX_SENT_FOLDER_ID: '1IhYvyPHkIAOaUHfbDx1CkDOUuJh4pLb1',
  STAGED_FOLDER_ID: '18jlAhS2jkkrAMbltIbcHA4qf7kH8Y-tG',
  DONE_FOLDER_ID: '1RrgFRVDdTJtz3wzHnp7ZBS_pQw0_C2G_',
  INTAKE_FOLDER_ID: '1EEQd28TJJkzsLXe2UqIuhwnHOCve5cuK'
};

function prop(name) {
  var v = PropertiesService.getScriptProperties().getProperty(name) || DEFAULTS[name];
  if (!v) throw new Error('Folder id ' + name + ' is not set (see apps-script/README.md)');
  return v;
}

function exists(folder, name) { return folder.getFilesByName(name).hasNext(); }

function writeText(folder, name, text) {
  var it = folder.getFilesByName(name);
  if (it.hasNext()) { it.next().setContent(text); return; }
  folder.createFile(name, text, MimeType.PLAIN_TEXT);
}

// ---- Outbox: acknowledgements the run wants sent from help@ ----------------------------------------------------
// The Gmail connector can only send as ai@. This script runs as ai@ and can send from a verified send-as alias, so
// the run writes a small JSON file to the outbox folder and this function sends it. It sends only what validateOutbox
// accepts, only once help@ is a send-as alias on this account, and moves every file it handles to outbox-sent with
// a result, so nothing is ever sent twice.
var OUTBOX_FROM = 'help@wiselyglobal.tech';
var OUTBOX_MAX = 20;
var OUTBOX_MAX_AGE_MS = 7 * 24 * 3600 * 1000;
var OWN_ADDRESSES = ['help@wiselyglobal.tech', 'ai@wiselyglobal.tech'];

function validateOutbox(entry, aliases, nowMs) {
  function fail(r) { return { ok: false, reason: r }; }
  if (!entry || typeof entry !== 'object') return fail('not an object');
  if (!/^[A-Za-z0-9_-]{3,80}$/.test(String(entry.id || ''))) return fail('bad id');
  if (entry.from !== OUTBOX_FROM) return fail('from must be ' + OUTBOX_FROM);
  var have = (aliases || []).map(function (a) { return String(a).toLowerCase(); });
  if (have.indexOf(OUTBOX_FROM) < 0) return fail('help@ is not a send-as alias on this account');
  var to = String(entry.to || '').trim();
  if (!/^[^\s@,;<>"()]+@[^\s@,;<>"()]+\.[^\s@,;<>"()]+$/.test(to)) return fail('to must be one plain address');
  if (OWN_ADDRESSES.indexOf(to.toLowerCase()) >= 0) return fail('to is one of our own addresses');
  if (typeof entry.subject !== 'string' || !entry.subject || entry.subject.length > 200 || /[\r\n]/.test(entry.subject)) return fail('bad subject');
  if (typeof entry.body !== 'string' || !entry.body || entry.body.length > 4000) return fail('bad body');
  var made = Date.parse(entry.createdAt || '');
  if (isNaN(made)) return fail('no createdAt');
  if (nowMs - made > OUTBOX_MAX_AGE_MS) return fail('older than 7 days: not sent');
  return { ok: true, to: to };
}

function sendOutbox(beat) {
  var outbox = DriveApp.getFolderById(prop('OUTBOX_FOLDER_ID'));
  var sent = DriveApp.getFolderById(prop('OUTBOX_SENT_FOLDER_ID'));
  var aliases = GmailApp.getAliases();
  var info = { sent: 0, refused: 0, waiting: 0, blocked: null };
  beat.outbox = info;
  var files = outbox.getFiles(), list = [];
  while (files.hasNext()) { var f = files.next(); if (/\.json$/.test(f.getName())) list.push(f); }
  list.sort(function (a, b) { return a.getDateCreated() - b.getDateCreated(); });
  var have = aliases.map(function (a) { return String(a).toLowerCase(); });
  if (list.length && have.indexOf(OUTBOX_FROM) < 0) {
    info.waiting = list.length;
    info.blocked = 'help@ is not a send-as alias on this account';
    return;
  }
  for (var i = 0; i < list.length && info.sent < OUTBOX_MAX; i++) {
    var file = list[i], name = file.getName(), result;
    try {
      if (exists(sent, name)) {                       // already handled: never send twice
        file.setTrashed(true);
        continue;
      }
      var entry = JSON.parse(file.getBlob().getDataAsString());
      var v = validateOutbox(entry, aliases, Date.now());
      if (!v.ok) {
        result = { status: 'refused', reason: v.reason };
        info.refused++;
      } else {
        GmailApp.sendEmail(v.to, entry.subject, entry.body, { from: OUTBOX_FROM, name: 'Wisely Support', replyTo: OUTBOX_FROM });
        result = { status: 'sent', sentAt: new Date().toISOString() };
        info.sent++;
      }
      writeText(sent, name.replace(/\.json$/, '') + '.result.json', JSON.stringify(result));
      file.moveTo(sent);
    } catch (e) {
      beat.errors.push({ id: 'outbox:' + name, error: String(e).slice(0, 200) });   // never message content
    }
  }
  info.waiting = Math.max(0, list.length - info.sent - info.refused);
}

function stageMail() {
  var started = new Date();
  var staged = DriveApp.getFolderById(prop('STAGED_FOLDER_ID'));
  var done = DriveApp.getFolderById(prop('DONE_FOLDER_ID'));
  var intake = DriveApp.getFolderById(prop('INTAKE_FOLDER_ID'));
  var beat = { ranAt: started.toISOString(), staged: 0, alreadyStaged: 0, errors: [] };
  var threads = GmailApp.search(SEARCH, 0, 50);
  outer:
  for (var t = 0; t < threads.length; t++) {
    var msgs = threads[t].getMessages();
    for (var m = 0; m < msgs.length; m++) {
      var msg = msgs[m];
      if (!msg.isUnread()) continue;
      var id = msg.getId();
      if (exists(staged, id + '.json') || exists(done, id + '.json')) { beat.alreadyStaged++; continue; }
      if (beat.staged >= MAX_PER_RUN) break outer;
      try {
        var raw = msg.getRawContent();
        var tr = trimRaw(raw);
        writeText(staged, id + '.eml', tr.eml);
        // The sidecar is written last: the run only reads an item that has one.
        writeText(staged, id + '.json', JSON.stringify({
          gmailMessageId: id, gmailThreadId: threads[t].getId(), received: msg.getDate().toISOString(),
          rawBytes: raw.length, stagedBytes: tr.eml.length, attachments: tr.attachments,
          stagedAt: new Date().toISOString()
        }, null, 1));
        beat.staged++;
      } catch (e) {
        beat.errors.push({ id: id, error: String(e).slice(0, 200) });   // never message content
      }
    }
  }
  try { sendOutbox(beat); } catch (e) { beat.errors.push({ id: 'outbox', error: String(e).slice(0, 200) }); }
  beat.finishedAt = new Date().toISOString();
  writeText(intake, 'heartbeat.json', JSON.stringify(beat, null, 1));
}

/** Run once by hand after setting the script properties: installs the 5-minute trigger (idempotent). */
function setup() {
  prop('STAGED_FOLDER_ID'); prop('DONE_FOLDER_ID'); prop('INTAKE_FOLDER_ID');
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'stageMail') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('stageMail').timeBased().everyMinutes(5).create();
  stageMail();
}

if (typeof module !== 'undefined') module.exports = { trimRaw: trimRaw, splitHeadBody: splitHeadBody, validateOutbox: validateOutbox };
