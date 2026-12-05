(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  let current = null;

  function pass() { return $("pass").value.trim(); }
  async function api(path, opts = {}) {
    const r = await fetch(path, { ...opts, headers: { "X-Passcode": pass(), "Content-Type": "application/json", ...(opts.headers || {}) } });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.detail || r.statusText);
    return body;
  }

  async function loadList() {
    try {
      const cases = await api("/api/counsellor/cases");
      $("list").innerHTML = cases.length ? "" : "<p>No cases yet.</p>";
      for (const c of cases) {
        const d = document.createElement("div");
        d.className = "item" + (current === c.case_id ? " sel" : "");
        const badge = c.handoff ? `<span style="color:var(--red)"> · hand-off (${esc(c.handoff.urgency)})</span>` : "";
        d.innerHTML = `<b>${esc(c.ref)}</b> · ${esc(c.status.replace("_", " "))}${badge}<br>
          <span style="color:var(--muted)">${esc(c.lender || "lender unknown")} · ${c.violations} breaches · ${c.flags} checks · ${new Date(c.created_at).toLocaleString("en-IN")}</span>`;
        d.onclick = () => openCase(c.case_id);
        $("list").appendChild(d);
      }
    } catch (e) { $("list").innerHTML = `<p style="color:var(--red)">${esc(e.message)}</p>`; }
  }

  async function openCase(id) {
    current = id;
    location.hash = id;
    const c = await api(`/api/counsellor/cases/${id}`);
    const r = c.compliance_report;
    const d = c.debt_analysis;
    let h = `<h2 style="margin-top:0">${esc(c.ref)} <span class="chip">${esc(c.status)}</span> <span class="chip">${esc(c.language)}</span></h2>`;
    if (c.handoff) h += `<div class="status alert"><b>Hand-off (${esc(c.handoff.urgency)}):</b> ${esc(c.handoff.reason)}</div>`;
    if (d) h += `<div class="card"><b>Money:</b> quoted ${d.quoted_rate}% (${esc(d.rate_type)}) → all-in APR <b>${d.all_in_apr.toFixed(2)}%</b>; hidden cost ₹${Math.round(d.hidden_cost_gap).toLocaleString("en-IN")}</div>`;
    if (r) {
      h += `<div class="card"><b>${r.violations.length} violations, ${r.flags.length} flags</b>`;
      for (const v of r.violations) h += `<div class="finding"><b>${esc(v.title)}</b> — ${esc(v.offending_fact)}<div class="src">▸ ${esc(v.citations.map((x) => x.source + " " + x.citation).join("; "))}</div></div>`;
      for (const f of r.flags) h += `<div class="finding"><b>Flag: ${esc(f.title)}</b> — ${esc(f.detail)}</div>`;
      h += `</div>`;
    }
    if (c.callback) h += `<div class="status ok">Callback: ${new Date(c.callback.start).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}</div>`;
    h += `<h3>Conversation</h3><div class="tx">${(c.transcript || []).map((t) => `<p><b>${esc(t.role)}:</b> ${esc(t.text)}</p>`).join("") || "<p>No transcript.</p>"}</div>`;
    if (c.letter) {
      h += `<h3>Letter ${c.letter_doc_url ? `· <a href="${c.letter_doc_url}" target="_blank" rel="noopener">Google Doc</a>` : ""}</h3>
        <p style="font-size:13px;color:var(--muted)">${esc(c.letter.subject)} — fill every [BRACKETED] blank before approving.</p>
        <textarea id="body">${esc(c.letter.body_english)}</textarea>
        <p><input id="approver" placeholder="Your name" style="padding:10px;border-radius:10px;border:1px solid var(--line)">
        <button class="btn-approve" id="approve">Approve &amp; send</button>
        <button class="btn-close" id="close">Close case</button></p><p id="out"></p>`;
    } else {
      h += `<p><button class="btn-close" id="close">Close case</button></p><p id="out"></p>`;
    }
    $("detail").innerHTML = h;
    if ($("approve")) $("approve").onclick = approve;
    $("close").onclick = async () => { await api(`/api/counsellor/cases/${id}/close`, { method: "POST" }); loadList(); openCase(id); };
    loadList();
  }

  async function approve() {
    const body = $("body").value;
    if (/\[[A-Z][A-Z \/'-]+\]/.test(body) && !confirm("The letter still has [BRACKETED] blanks. Send anyway?")) return;
    const approver = $("approver").value.trim();
    if (!approver) { $("out").textContent = "Add your name first."; return; }
    try {
      const res = await api(`/api/counsellor/cases/${current}/approve`, { method: "POST", body: JSON.stringify({ approver, body }) });
      $("out").innerHTML = res.sent ? `✓ Sent to ${esc(res.to)} (demo lender address)` : "Recorded, but not sent (Apps Script not configured).";
      loadList();
    } catch (e) { $("out").textContent = e.message; }
  }

  $("load").onclick = loadList;
  $("pass").addEventListener("keydown", (e) => { if (e.key === "Enter") loadList(); });
  if (location.hash.length > 1) current = location.hash.slice(1);
})();
