/* Spoken turn-by-turn directions for Dalil, in English or Arabic.
   Shared by the Windows app (index.html) and the phone app (copied to mobile/www/js by tools/export_mobile.py).

   const guide = DalilVoice.create(speak)      speak(text, "en-US" | "ar-SA") says it out loud
   guide.mode = "en" | "ar" | "off"
   guide.start(steps, quiet)                   steps: route steps with .at (metres from the start)
   guide.update(k, toNext, speed)              k: step being driven, toNext: metres to the next turn
   guide.arrived() / guide.recalculating()
*/
(function () {
  "use strict";
  const AR_TURN = {
    left: "انعطف يساراً", right: "انعطف يميناً", "slight-left": "انحرف قليلاً إلى اليسار", "slight-right": "انحرف قليلاً إلى اليمين",
    "sharp-left": "انعطف بحدة إلى اليسار", "sharp-right": "انعطف بحدة إلى اليمين", uturn: "قم بالدوران للخلف", straight: "استمر للأمام",
  };
  const AR_ORDINAL = ["", "الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع", "الثامن"];
  const AR_SIDE = { left: "اليسار", right: "اليمين" };

  /* English road name from the instruction: "Turn left onto King Fahd Road" -> "King Fahd Road". */
  function englishName(text) {
    const m = text.match(/ onto (.+)$/) || text.match(/^Head [\w-]+ on (.+)$/);
    return m ? m[1] : "";
  }

  function instruction(step, lang) {
    const t = step.text;
    if (lang === "en") {
      if (step.icon === "arrive") return "you'll arrive at your destination";
      // An English voice can't read Arabic: "Turn right onto مسكة" becomes "Turn right".
      return /[\u0600-\u06FF]/.test(t) ? t.replace(/ (?:onto|on) [^,]*$/, "") : t;
    }
    const name = step.name_ar || englishName(t);
    const to = name ? ` إلى ${name}` : "";
    let m;
    if (step.icon === "arrive") return "ستصل إلى وجهتك";
    if (step.icon === "roundabout") {
      m = t.match(/take the (\d)\w* exit/);
      return `عند الدوار، اسلك المخرج ${m ? AR_ORDINAL[+m[1]] || "المحدد" : "المحدد"}${to}`;
    }
    if ((m = t.match(/ramp on the (left|right)/))) return `اسلك المنحدر على ${AR_SIDE[m[1]]}${to}`;
    if ((m = t.match(/Keep (left|right) at the fork/))) return `الزم ${AR_SIDE[m[1]]} عند التفرع`;
    if (step.icon === "merge") return name ? `اندمج في ${name}` : "اندمج في الطريق الرئيسي";
    if (step.icon === "depart") return name ? `توجه على ${name}` : "انطلق";
    if (step.icon === "straight") return name ? `استمر على ${name}` : "استمر للأمام";
    return (AR_TURN[step.icon] || "استمر") + to;
  }

  /* Distances rounded the way people say them. */
  function distance(m, lang) {
    if (m < 1000) {
      const r = m < 100 ? Math.max(10, Math.round(m / 10) * 10) : Math.round(m / 50) * 50;
      return lang === "ar" ? `${r} متر` : `${r} metres`;
    }
    const km = Math.round(m / 500) / 2;
    const text = Number.isInteger(km) ? String(km) : km.toFixed(1);
    return lang === "ar" ? `${text} كيلومتر` : `${text} ${km === 1 ? "kilometre" : "kilometres"}`;
  }

  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  const lower = s => s.charAt(0).toLowerCase() + s.slice(1);

  function create(speak) {
    const guide = {
      mode: "en",
      steps: [],
      said: new Set(),
      lastStep: -1,
      say(en, ar) {
        if (guide.mode === "off") return;
        const text = guide.mode === "ar" ? ar : en;
        if (text) speak(text, guide.mode === "ar" ? "ar-SA" : "en-US");
      },
      start(steps, quiet) {
        guide.steps = steps; guide.said = new Set(); guide.lastStep = -1;
        if (!quiet && steps.length) guide.say(`Starting route. ${steps[0].text}.`, `لنبدأ. ${instruction(steps[0], "ar")}`);
      },
      /* Called every frame while driving; says each thing at most once. */
      update(k, toNext, speed) {
        const steps = guide.steps, next = steps[k + 1];
        if (!next || guide.mode === "off") return;
        const v = Math.max(speed || 0, 8);
        const far = Math.min(2000, Math.max(350, v * 35)), near = Math.min(200, Math.max(40, v * 7));
        const once = (key, fn) => { if (!guide.said.has(key)) { guide.said.add(key); fn(); } };
        if (k !== guide.lastStep) {
          guide.lastStep = k;
          if (k > 0 && toNext > far + 300 && toNext > 800) {
            once(`c${k}`, () => guide.say(`Continue for ${distance(toNext, "en")}.`, `استمر لمسافة ${distance(toNext, "ar")}`));
          }
        }
        if (next.icon !== "straight" && toNext <= far && toNext > near * 1.6) {
          once(`f${k + 1}`, () => guide.say(`In ${distance(toNext, "en")}, ${lower(instruction(next, "en"))}.`,
                                            `بعد ${distance(toNext, "ar")}، ${instruction(next, "ar")}`));
        }
        if (toNext <= near && next.icon !== "arrive") {
          once(`n${k + 1}`, () => {
            const after = steps[k + 2];
            const soon = after && after.icon !== "arrive" && after.at - next.at < 150;
            guide.say(`${instruction(next, "en")}${soon ? `, then ${lower(instruction(after, "en"))}` : ""}.`,
                      `${instruction(next, "ar")}${soon ? `، ثم ${instruction(after, "ar")}` : ""}`);
            if (soon) { guide.said.add(`f${k + 2}`); guide.said.add(`n${k + 2}`); }  // already told
          });
        }
      },
      arrived() { guide.say("You have arrived at your destination.", "لقد وصلت إلى وجهتك"); },
      recalculating() { guide.say("Recalculating.", "جاري إعادة حساب المسار"); },
    };
    return guide;
  }

  window.DalilVoice = { create, instruction, distance, englishName, cap };
})();
