/**
 * Hrin Sahayta — Workspace actions web app.
 *
 * Deploy: Deploy > New deployment > Web app, "Execute as: Me",
 * "Who has access: Anyone". Set GCP_PROJECT below to your project ID and run
 * `setup` once from the editor: it reads the shared secret straight from
 * Secret Manager (hs-apps-script-secret), so the secret is never copied by
 * hand. Every request must carry it.
 *
 * Runs as the account owner, so letters are Google Docs in their Drive,
 * callbacks are events in their Calendar, and mail leaves from their Gmail.
 */

var FOLDER_NAME = 'Hrin Sahayta cases';
var GCP_PROJECT = 'project-117a2130-08aa-4943-9b4';
var SECRET_NAME = 'hs-apps-script-secret';

/** The shared secret, fetched once from Secret Manager and cached. */
function secret_() {
  var props = PropertiesService.getScriptProperties();
  var cached = props.getProperty('HS_SECRET');
  if (cached) return cached;
  var url = 'https://secretmanager.googleapis.com/v1/projects/' + GCP_PROJECT +
            '/secrets/' + SECRET_NAME + '/versions/latest:access';
  var res = UrlFetchApp.fetch(url, {
    headers: { Authorization: 'Bearer ' + ScriptApp.getOAuthToken(), 'x-goog-user-project': GCP_PROJECT },
    muteHttpExceptions: true
  });
  if (res.getResponseCode() !== 200) {
    throw new Error('Secret Manager returned ' + res.getResponseCode() + ': ' + res.getContentText().slice(0, 200));
  }
  var value = Utilities.newBlob(Utilities.base64Decode(JSON.parse(res.getContentText()).payload.data))
                .getDataAsString().trim();
  props.setProperty('HS_SECRET', value);
  return value;
}

/** Run once from the editor: authorises the script and caches the secret. */
function setup() {
  var n = secret_().length;
  folder_();
  Logger.log('Secret cached (' + n + ' characters). Drive folder ready. Now Deploy > New deployment > Web app.');
}

function doPost(e) {
  var out;
  try {
    var req = JSON.parse(e.postData.contents);
    var secret = secret_();
    if (!secret || req.secret !== secret) {
      out = { ok: false, error: 'unauthorised' };
    } else {
      var p = req.payload || {};
      switch (req.action) {
        case 'createLetter': out = createLetter_(p); break;
        case 'bookCallback': out = bookCallback_(p); break;
        case 'sendLetter': out = sendLetter_(p); break;
        case 'notifyHandoff': out = notifyHandoff_(p); break;
        case 'ping': out = { ok: true, user: Session.getEffectiveUser().getEmail() }; break;
        default: out = { ok: false, error: 'unknown action' };
      }
    }
  } catch (err) {
    out = { ok: false, error: String(err) };
  }
  return ContentService.createTextOutput(JSON.stringify(out)).setMimeType(ContentService.MimeType.JSON);
}

function folder_() {
  var it = DriveApp.getFoldersByName(FOLDER_NAME);
  return it.hasNext() ? it.next() : DriveApp.createFolder(FOLDER_NAME);
}

function createLetter_(p) {
  var doc = DocumentApp.create(p.ref + ' — grievance letter (DRAFT, awaiting paralegal approval)');
  var body = doc.getBody();
  body.appendParagraph('DRAFT — not sent. Awaiting review by a paralegal / counsellor.')
      .setHeading(DocumentApp.ParagraphHeading.SUBTITLE);
  body.appendParagraph('Case reference: ' + p.ref);
  if (p.summary) {
    body.appendParagraph('Summary for the borrower').setHeading(DocumentApp.ParagraphHeading.HEADING3);
    body.appendParagraph(p.summary);
  }
  body.appendParagraph(p.subject).setHeading(DocumentApp.ParagraphHeading.HEADING2);
  String(p.body || '').split('\n').forEach(function (line) { body.appendParagraph(line); });
  doc.saveAndClose();
  var file = DriveApp.getFileById(doc.getId());
  file.moveTo(folder_());
  return { ok: true, docUrl: doc.getUrl(), docId: doc.getId() };
}

function bookCallback_(p) {
  var start = new Date(p.start);
  var end = new Date(start.getTime() + (p.minutes || 20) * 60000);
  var ev = CalendarApp.getDefaultCalendar().createEvent(
    'Hrin Sahayta callback — ' + p.ref, start, end,
    { description: 'Paralegal callback for case ' + p.ref + '.\n' + (p.note || '') });
  ev.addPopupReminder(15);
  return { ok: true, eventId: ev.getId() };
}

function sendLetter_(p) {
  if (!p.to) return { ok: false, error: 'LENDER_DEMO_EMAIL is not set' };
  var opts = { name: 'Hrin Sahayta (demo)' };
  if (p.docUrl) {
    var id = DocumentApp.openByUrl(p.docUrl).getId();
    opts.attachments = [DriveApp.getFileById(id).getAs(MimeType.PDF).setName(p.ref + '-grievance.pdf')];
  }
  MailApp.sendEmail(p.to, '[' + p.ref + '] ' + p.subject,
    'DEMO — this is a test message from Hrin Sahayta, not sent to a real lender.\n\n' + p.body, opts);
  return { ok: true };
}

function notifyHandoff_(p) {
  var to = p.to || Session.getEffectiveUser().getEmail();
  MailApp.sendEmail(to, '[' + (p.urgency || 'routine').toUpperCase() + '] Hrin Sahayta hand-off ' + p.ref,
    'A borrower needs a person.\n\nReason: ' + p.reason + '\nUrgency: ' + p.urgency +
    '\nOpen the case: ' + p.link + '\n\nCall them back as soon as you can.');
  return { ok: true };
}
