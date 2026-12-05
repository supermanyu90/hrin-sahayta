// Madhav Kaka: the borrower app's illustrated AI helper.
// He breathes and blinks, leans in while the borrower speaks, moves his mouth with
// the agent's real voice, and between calls offers short rights tips. Every tip
// restates a chunk of the app's legal corpus (backend/corpus) and names its source.
// Tamil and Telugu tips fall back to English until they are reviewed by a speaker.
(() => {
  const $ = (id) => document.getElementById(id);
  const SRC = {
    fpc: "RBI Fair Practices Code, recovery agent directions",
    debt: "General position on civil debt recovery",
    court: "General position on court process",
    dl: "RBI Guidelines on Digital Lending",
    ios: "RBI Integrated Ombudsman Scheme, 2021",
    nbfc: "RBI registration requirements for NBFCs",
  };
  const TIPS = [
    { src: "fpc", chunk: "rbi-fpc-recovery-hours",
      en: "Recovery agents may call or visit only between 8 am and 7 pm.",
      hi: "रिकवरी एजेंट सिर्फ़ सुबह 8 से शाम 7 बजे के बीच ही फ़ोन या मुलाक़ात कर सकते हैं।",
      mr: "वसुली एजंट फक्त सकाळी 8 ते संध्याकाळी 7 या वेळेतच फोन किंवा भेट देऊ शकतात." },
    { src: "fpc", chunk: "rbi-fpc-no-harassment",
      en: "Whatever you owe, threats, abuse and shaming are not allowed.",
      hi: "आप पर कितना भी बकाया हो, धमकाना, गाली देना या बेइज़्ज़त करना मना है।",
      mr: "तुमचे कितीही देणे असले तरी धमकी, शिवीगाळ किंवा अपमान करणे मनाई आहे." },
    { src: "fpc", chunk: "rbi-fpc-third-party-contact",
      en: "They must not pressure you through your family, neighbours or employer.",
      hi: "वे आपके परिवार, पड़ोसियों या मालिक के ज़रिए आप पर दबाव नहीं डाल सकते।",
      mr: "ते तुमच्या कुटुंब, शेजारी किंवा मालकामार्फत तुमच्यावर दबाव आणू शकत नाहीत." },
    { src: "debt", chunk: "ni-138-no-arrest-for-debt",
      en: "Being unable to repay is not a crime by itself. No agency can have you arrested.",
      hi: "कर्ज़ न चुका पाना अपने आप में अपराध नहीं है। कोई एजेंसी आपको गिरफ़्तार नहीं करवा सकती।",
      mr: "कर्ज फेडता न येणे हा स्वतःहून गुन्हा नाही. कोणतीही एजन्सी तुम्हाला अटक करवू शकत नाही." },
    { src: "court", chunk: "ni-138-court-notice-vs-private-letter",
      en: "A letter on an agency's letterhead is not a court notice, whatever it says on top.",
      hi: "एजेंसी के लेटरहेड पर छपा पत्र कोर्ट नोटिस नहीं है, ऊपर चाहे कुछ भी लिखा हो।",
      mr: "एजन्सीच्या लेटरहेडवरील पत्र म्हणजे कोर्टाची नोटीस नाही, वर काहीही लिहिलेले असो." },
    { src: "fpc", chunk: "rbi-fpc-agent-identification",
      en: "You can ask any caller which agency they are from and who they act for.",
      hi: "आप फ़ोन करने वाले से पूछ सकते हैं कि वह किस एजेंसी से है और किसकी ओर से बोल रहा है।",
      mr: "फोन करणाऱ्याला तुम्ही विचारू शकता की तो कोणत्या एजन्सीचा आहे आणि कोणाच्या वतीने बोलत आहे." },
    { src: "dl", chunk: "rbi-dl-kfs-required",
      en: "Before a digital loan you must get a Key Fact Statement with the full yearly cost and every fee.",
      hi: "डिजिटल लोन से पहले आपको की फ़ैक्ट स्टेटमेंट मिलना ज़रूरी है, जिसमें पूरी सालाना लागत और हर फ़ीस लिखी हो।",
      mr: "डिजिटल कर्जापूर्वी तुम्हाला की फॅक्ट स्टेटमेंट मिळणे आवश्यक आहे, ज्यात पूर्ण वार्षिक खर्च आणि प्रत्येक शुल्क असते." },
    { src: "ios", chunk: "rbios-when-eligible",
      en: "If the lender doesn't reply in 30 days, or the reply doesn't help, the RBI Ombudsman is free: cms.rbi.org.in",
      hi: "अगर ऋणदाता 30 दिन में जवाब न दे या जवाब से हल न हो, तो आरबीआई लोकपाल में मुफ़्त शिकायत करें: cms.rbi.org.in",
      mr: "कर्जदात्याने 30 दिवसांत उत्तर दिले नाही किंवा उत्तराने प्रश्न सुटला नाही, तर आरबीआय लोकपालकडे मोफत तक्रार करा: cms.rbi.org.in" },
    { src: "nbfc", chunk: "rbi-fpc-nbfc-registration",
      en: "You can check your lender on RBI's public list of registered NBFCs.",
      hi: "आप अपने ऋणदाता को आरबीआई की पंजीकृत एनबीएफसी की सार्वजनिक सूची में जाँच सकते हैं।",
      mr: "तुम्ही तुमच्या कर्जदात्याची आरबीआयच्या नोंदणीकृत एनबीएफसीच्या सार्वजनिक यादीत तपासणी करू शकता." },
  ];
  const UI = {
    calm: { en: "Take a slow breath. You are not alone, and there is a way through this.",
            hi: "एक लंबी साँस लीजिए। आप अकेले नहीं हैं, इसका रास्ता निकलेगा।",
            mr: "एक दीर्घ श्वास घ्या. तुम्ही एकटे नाही, यातून मार्ग निघेल." },
    go: { en: "Talk to Kaka", hi: "काका से बात करें", mr: "काकांशी बोला" },
    listening: { en: "I'm listening. Take your time.", hi: "मैं सुन रहा हूँ। आराम से बताइए।", mr: "मी ऐकतोय. सावकाश सांगा." },
    speaking: { en: "", hi: "", mr: "" },
    ready: { en: "Tell me what happened, in your own words.", hi: "जो हुआ, अपने शब्दों में बताइए।", mr: "काय झालं ते तुमच्या शब्दांत सांगा." },
    another: { en: "Another tip", hi: "एक और बात", mr: "आणखी एक गोष्ट" },
    breatheIn: { en: "Breathe in…", hi: "साँस अंदर लीजिए…", mr: "श्वास आत घ्या…" },
    breatheOut: { en: "And slowly out…", hi: "और धीरे-धीरे छोड़िए…", mr: "आणि हळूहळू सोडा…" },
    breatheDone: { en: "Well done. Whenever you're ready, we can talk.", hi: "बहुत अच्छा। जब तैयार हों, हम बात करेंगे।", mr: "छान. तयार असाल तेव्हा आपण बोलूया." },
    crisis: { en: "You matter, and you don't have to face this alone. A trained counsellor will talk with you now, free, any time.",
              hi: "आप बहुत मायने रखते हैं, और आपको यह अकेले नहीं झेलना है। प्रशिक्षित सलाहकार अभी, मुफ़्त, कभी भी आपसे बात करेंगे।",
              mr: "तुम्ही महत्त्वाचे आहात, आणि हे तुम्हाला एकट्याने सोसायचे नाही. प्रशिक्षित समुपदेशक आत्ता, मोफत, कधीही तुमच्याशी बोलतील." },
  };
  const LANG_FOR = { hi: "hi", bho: "hi", mr: "mr", en: "en", ta: "en", te: "en" };
  let lang = "hi";
  let tipIndex = Math.floor(Math.random() * TIPS.length);
  let tipTimer = null;
  let inCall = false;
  const t = (key) => UI[key][LANG_FOR[lang]] ?? UI[key].en;
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

  function say(text, src) {
    $("tipText").textContent = text;
    $("tipSrc").textContent = src ? "Source: " + src : "";
  }
  function showTip(i) {
    tipIndex = (i + TIPS.length) % TIPS.length;
    const tip = TIPS[tipIndex];
    say(tip[LANG_FOR[lang]] || tip.en, SRC[tip.src]);
  }
  function scheduleTips() {
    clearInterval(tipTimer);
    if (reduceMotion) return;
    tipTimer = setInterval(() => { if (!inCall) showTip(tipIndex + 1); }, 14000);
  }
  $("nextTip").addEventListener("click", () => { showTip(tipIndex + 1); scheduleTips(); });

  function setLang(l) {
    lang = l;
    document.documentElement.lang = l === "bho" ? "hi" : l;
    $("goLabel").textContent = t("go");
    $("calmLine").textContent = t("calm");
    $("nextTip").textContent = t("another");
    if (!inCall) showTip(tipIndex);
  }

  // ---------- 3D tilt: follows the finger, mouse or the phone's tilt ----------
  const stage = $("stage");
  function tilt(x, y) { // x, y in -1..1
    stage.style.setProperty("--ry", (x * 5).toFixed(2) + "deg");
    stage.style.setProperty("--rx", (-y * 3).toFixed(2) + "deg");
  }
  if (!reduceMotion) {
    stage.addEventListener("pointermove", (e) => {
      const r = stage.getBoundingClientRect();
      tilt(((e.clientX - r.left) / r.width) * 2 - 1, ((e.clientY - r.top) / r.height) * 2 - 1);
    });
    stage.addEventListener("pointerleave", () => tilt(0, 0));
    window.addEventListener("deviceorientation", (e) => {
      if (e.gamma == null) return;
      tilt(Math.max(-1, Math.min(1, e.gamma / 30)), Math.max(-1, Math.min(1, (e.beta - 45) / 30)));
    });
  }

  // ---------- states during the call ----------
  function setState(state, text) {
    stage.classList.remove("listening", "thinking", "speaking");
    if (state) stage.classList.add(state);
    if (text != null) say(text.length > 160 ? "…" + text.slice(-158).replace(/^\S*\s/, "") : text, "");
    else if (state === "listening") say(t("listening"), "");
  }
  function startCall() {
    inCall = true;
    document.body.classList.add("in-call");
    $("nextTip").classList.add("hidden");
    say(t("ready"), "");
  }

  // ---------- mouth follows the agent's real voice ----------
  let analyser = null, levels = null, rafId = 0;
  function attachAudio(ctx) {
    analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    levels = new Uint8Array(analyser.fftSize);
    analyser.connect(ctx.destination);
    const mouth = $("mouth");
    const loop = () => {
      analyser.getByteTimeDomainData(levels);
      let sum = 0;
      for (let i = 0; i < levels.length; i++) { const v = (levels[i] - 128) / 128; sum += v * v; }
      const rms = Math.sqrt(sum / levels.length);
      const open = Math.min(1, rms * 9);
      mouth.style.transform = `scaleY(${1 + open * 4.2}) scaleX(${1 - open * 0.15})`;
      stage.classList.toggle("speaking", open > 0.05);
      rafId = requestAnimationFrame(loop);
    };
    cancelAnimationFrame(rafId);
    loop();
    return analyser; // playback connects here instead of ctx.destination
  }

  // ---------- breathe with Kaka: 6 slow breaths, 4 s in, 6 s out ----------
  let breathTimers = [];
  function breathe() {
    const box = $("breathBox"), orb = $("orb"), txt = $("breathText");
    box.classList.remove("hidden");
    $("breathStop").focus();
    const steps = [];
    for (let i = 0; i < 6; i++) {
      steps.push(["in", 4000], ["out", 6000]);
    }
    let at = 0;
    for (const [phase, ms] of steps) {
      breathTimers.push(setTimeout(() => {
        orb.className = "orb " + phase;
        txt.textContent = phase === "in" ? t("breatheIn") : t("breatheOut");
      }, at));
      at += ms;
    }
    breathTimers.push(setTimeout(() => { txt.textContent = t("breatheDone"); orb.className = "orb"; }, at));
  }
  function stopBreathing() {
    breathTimers.forEach(clearTimeout); breathTimers = [];
    $("breathBox").classList.add("hidden");
    $("orb").className = "orb";
    say(t("breatheDone"), "");
  }
  $("breathe").addEventListener("click", breathe);
  $("breathStop").addEventListener("click", stopBreathing);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("breathBox").classList.contains("hidden")) stopBreathing(); });

  function showCrisis() {
    $("crisisText").textContent = t("crisis");
    $("crisis").classList.remove("hidden");
    say(t("crisis"), "");
  }

  window.Kaka = { setLang, setState, startCall, attachAudio, showCrisis };
  setLang("hi");
  scheduleTips();
})();
