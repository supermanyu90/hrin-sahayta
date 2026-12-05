/**
 * Hrin Sahayta — Workspace actions web app.
 *
 * Deploy: Deploy > New deployment > Web app, "Execute as: Me",
 * "Who has access: Anyone". Then set the Script Property HS_SECRET to the
 * same value as APPS_SCRIPT_SECRET on Cloud Run. Every request must carry it.
 *
 * Runs as the account owner, so letters are Google Docs in their Drive,
 * callbacks are events in their Calendar, and mail leaves from their Gmail.
 */

var FOLDER_NAME = 'Hrin Sahayta cases';

function doPost(e) {
  var out;
  try {
    var req = JSON.parse(e.postData.contents);
    var secret = PropertiesService.getScriptProperties().getProperty('HS_SECRET');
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
