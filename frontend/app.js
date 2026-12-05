// Hrin Sahayta borrower app: streams the microphone to /ws/live, plays Gemini's
// voice, shows both transcripts, the tools the agent runs, and the case.
(() => {
  const $ = (id) => document.getElementById(id);
  let lang = "hi";
  let caseId = null;
  let ws = null;
  let ctxIn = null, ctxOut = null, micNode = null, micStream = null;
  let muted = false;
  let playHead = 0;
  let sources = [];
  let agentSpeaking = false;
  let lastVoiceAt = 0;          // last 100 ms chunk with speech energy
  let awaitingReply = false;    // borrower spoke since the agent last replied
  const latencies = [];
  let lastRole = null, lastBubble = null;
  let voiceOut = null;          // Kaka's analyser: his mouth follows this audio

  // ---------- language picker ----------
  $("langs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-lang]");
    if (!b) return;
    lang = b.dataset.lang;
    for (const x of $("langs").querySelectorAll("button")) x.classList.toggle("on", x === b);
    window.Kaka && Kaka.setLang(lang);
  });

  // ---------- thread ----------
  function bubble(role, text, append) {
    if (append && lastRole === role && lastBubble) {
      lastBubble.textContent += text;
    } else {
      lastBubble = document.createElement("div");
      lastBubble.className = "msg " + role;
      lastBubble.textContent = text;
      $("thread").appendChild(lastBubble);
      lastRole = role;
    }
    window.scrollTo(0, document.body.scrollHeight);
    return lastBubble;
  }
  function note(role, text) { lastRole = null; bubble(role, text, false); lastRole = null; }

  // ---------- audio out (24 kHz PCM16) ----------
  function playPcm(b64) {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const pcm = new Int16Array(bytes.buffer, 0, bytes.byteLength >> 1);
    const buf = ctxOut.createBuffer(1, pcm.length, 24000);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const src = ctxOut.createBufferSource();
    src.buffer = buf;
    src.connect(voiceOut || ctxOut.destination);
    const now = ctxOut.currentTime;
    playHead = Math.max(playHead, now + 0.02);
    src.start(playHead);
    playHead += buf.duration;
    sources.push(src);
    src.onended = () => { sources = sources.filter((s) => s !== src); };
  }
  function stopPlayback() {
    for (const s of sources) { try { s.stop(); } catch (_) {} }
    sources = [];
    playHead = ctxOut ? ctxOut.currentTime : 0;
  }

  // ---------- latency ----------
  function markLatency() {
    if (!awaitingReply || !lastVoiceAt) return;
    awaitingReply = false;
    const ms = performance.now() - lastVoiceAt;
    if (ms < 0 || ms > 15000) return;
    latencies.push(ms);
    const sorted = [...latencies].sort((a, b) => a - b);
    const med = sorted[Math.floor(sorted.length / 2)];
    $("lat").textContent = `Replied in ${(ms / 1000).toFixed(2)} s (median ${(med / 1000).toFixed(2)} s)`;
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "latency", ms: Math.round(ms) }));
    $("lat").classList.remove("hidden");
  }

  // ---------- case card ----------
  function renderCase(c) {
    if (!c) return;
    $("ref").textContent = c.ref || "";
    const parts = [];
    if (c.money) {
      parts.push(`<div class="money"><div>Told: <b>${c.money.quoted_rate_percent}%</b> (${c.money.rate_type})</div>
        <div>Actually paying: <span class="big-n">${c.money.true_rate_percent_all_in}%</span></div></div>
        <div>That is <b style="color:var(--red)">${c.money.extra_paid_vs_honest_loan}</b> more than an honest loan at the rate you were told.</div>`);
    }
    $("moneyBox").innerHTML = parts.join("");
    const f = c.findings;
    let fh = "";
    if (f && (f.violations.length || f.things_to_check.length)) {
      fh += `<div class="status alert"><b>${f.violations.length} rules broken, ${f.things_to_check.length} to check</b></div>`;
      for (const v of f.violations) fh += `<div class="finding"><b>${esc(v.title)}</b><div>${esc(v.what_happened)}</div><div class="src">Source: ${esc(v.sources.join("; "))}</div></div>`;
      for (const t of f.things_to_check) fh += `<div class="finding check"><b>Check: ${esc(t.title)}</b><div>${esc(t.what_to_do)}</div><div class="src">Source: ${esc(t.sources.join("; "))}</div></div>`;
    }
    if (c.voice_note_url) fh += `<div style="margin-top:10px"><audio controls preload="none" src="${c.voice_note_url}" style="width:100%"></audio><div class="disclaimer">🔊 Your rights as a voice note, in your language (Cloud Text-to-Speech)</div></div>`;
    $("findingsBox").innerHTML = fh;
    let ah = "";
    if (c.letter) {
      ah += `<div class="status ok">✓ Complaint drafted (${esc(c.ref)})${c.letter.doc_url ? ` · <a href="${c.letter.doc_url}" target="_blank" rel="noopener">open Google Doc</a>` : ""}</div>`;
      ah += c.status === "sent"
        ? `<div class="status ok">✓ Approved by a paralegal and sent</div>`
        : `<div class="status wait">⏳ Waiting for a paralegal to approve — nothing has been sent</div>`;
    }
    if (c.callback) {
      const d = new Date(c.callback.start);
      ah += `<div class="status ok">✓ Paralegal callback: ${d.toLocaleString("en-IN", { weekday: "long", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" })}${c.callback.performed ? "" : " (recorded)"}</div>`;
    }
    if (c.handoff) ah += `<div class="status alert">A person has been asked to take over (${esc(c.handoff.urgency)}).</div>`;
    if (c.handoff && c.handoff.urgency === "crisis" && window.Kaka) Kaka.showCrisis();
    $("actionsBox").innerHTML = ah;
    $("caseCard").classList.toggle("hidden", !(c.money || fh || ah));
  }
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));

  // ---------- socket ----------
  function onMessage(ev) {
    const m = JSON.parse(ev.data);
    switch (m.type) {
      case "ready":
        $("st").textContent = "Live";
        window.Kaka && Kaka.setState(null);
        $("model").textContent = `${m.model} · ${m.region}${m.framework ? " · " + m.framework : ""}`;
        break;
      case "audio":
        if (!agentSpeaking) { agentSpeaking = true; markLatency(); }
        playPcm(m.data);
        break;
      case "transcript":
        if (m.role === "borrower") { awaitingReply = true; window.Kaka && Kaka.setState("listening"); }
        bubble(m.role, m.text, true);
        if (m.role === "agent" && window.Kaka) Kaka.setState("speaking", lastBubble.textContent);
        break;
      case "transcript_final":
        // ADK sends the complete utterance after the fragments: replace them.
        if (lastRole === m.role && lastBubble) lastBubble.textContent = m.text;
        else bubble(m.role, m.text, false);
        if (m.role === "agent" && window.Kaka) Kaka.setState("speaking", m.text);
        break;
      case "interrupted":
        stopPlayback();
        agentSpeaking = false;
        if (lastRole === "agent" && lastBubble) lastBubble.classList.add("cut");
        note("system", "You spoke, so Kaka stopped to listen.");
        window.Kaka && Kaka.setState("listening");
        break;
      case "turn_complete":
        agentSpeaking = false;
        lastRole = null;
        break;
      case "tool_start":
        note("tool", m.label + "…");
        window.Kaka && Kaka.setState("thinking", m.label);
        break;
      case "case":
        renderCase(m.case);
        break;
      case "usage":
        $("tok").textContent = `tokens in ${m.input_tokens.toLocaleString()} · out ${m.output_tokens.toLocaleString()}`;
        $("tok").classList.remove("hidden");
        break;
      case "notice":
      case "error":
        note("system", m.message);
        if (m.type === "error") $("st").textContent = "Disconnected";
        break;
    }
  }

  async function startMic() {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    ctxIn = new AudioContext();
    await ctxIn.audioWorklet.addModule("/static/capture-worklet.js");
    const srcNode = ctxIn.createMediaStreamSource(micStream);
    micNode = new AudioWorkletNode(ctxIn, "capture-processor");
    micNode.port.onmessage = (e) => {
      if (muted || !ws || ws.readyState !== 1) return;
      if (e.data.rms > 0.02) { lastVoiceAt = performance.now(); if (!agentSpeaking) awaitingReply = true; }
      const b = new Uint8Array(e.data.pcm);
      let s = "";
      for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]);
      ws.send(JSON.stringify({ type: "audio", data: btoa(s) }));
    };
    srcNode.connect(micNode);
  }

  async function start() {
    $("go").disabled = true;
    ctxOut = new AudioContext({ sampleRate: 24000 });
    if (window.Kaka) { voiceOut = Kaka.attachAudio(ctxOut); Kaka.startCall(); }
    const fd = new FormData();
    fd.append("language", lang);
    const r = await fetch("/api/cases", { method: "POST", body: fd });
    if (!r.ok) { note("system", "Could not start. Please try again."); $("go").disabled = false; return; }
    const c = await r.json();
    caseId = c.case_id;
    $("ref").textContent = c.ref;
    $("ref").classList.remove("hidden");
    $("start").classList.add("hidden");
    $("chips").classList.remove("hidden");
    $("dock").classList.remove("hidden");
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/live/${caseId}`);
    ws.onmessage = onMessage;
    ws.onclose = () => { $("st").textContent = "Call ended"; };
    try {
      await startMic();
    } catch (err) {
      note("system", "Microphone not available — you can type instead.");
    }
  }
  $("go").addEventListener("click", start);

  $("mic").addEventListener("click", () => {
    muted = !muted;
    $("mic").classList.toggle("off", muted);
    $("mic").querySelector("span").textContent = muted ? "🔇" : "🎙";
  });

  $("typed").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.value.trim() || !ws) return;
    lastVoiceAt = performance.now();
    awaitingReply = true;
    bubble("borrower", e.target.value.trim(), false);
    lastRole = null;
    ws.send(JSON.stringify({ type: "text", text: e.target.value.trim() }));
    e.target.value = "";
  });

  $("person").addEventListener("click", () => {
    if (!ws) return;
    const t = "I want to talk to a person, please.";
    bubble("borrower", t, false); lastRole = null;
    ws.send(JSON.stringify({ type: "text", text: t }));
  });

  // ---------- photo ----------
  let hint = "";
  $("cam").addEventListener("click", () => $("docDialog").showModal());
  $("docDialog").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-hint]");
    if (!b) return;
    $("docDialog").close();
    if (!b.dataset.hint) return;
    hint = b.dataset.hint;
    $("file").click();
  });
  $("file").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!f || !caseId) return;
    note("tool", `Reading your ${hint || "photo"}…`);
    window.Kaka && Kaka.setState("thinking", `Reading your ${hint || "photo"}`);
    const fd = new FormData();
    fd.append("file", f);
    fd.append("hint", hint);
    const r = await fetch(`/api/cases/${caseId}/document`, { method: "POST", body: fd });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      note("system", err.detail || "Could not read that photo. Please try again.");
      return;
    }
    const view = await r.json();
    renderCase(view);
    note("tool", view.parser === "gemini" ? "Read by Gemini" : "Read (offline demo data)");
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "document_ready" }));
  });
})();
