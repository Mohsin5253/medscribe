// MedScribe assistant voice: the browser's own speech synthesis, tuned to sound as natural as possible.
//
// What "tuning" means here:
// - choose the best installed female voice for the language (neural "Natural/Online" voices in Edge,
//   "Google हिन्दी" in Chrome, "Lekha"/"Veena" (Enhanced) on Mac), or the clinic's own saved choice;
// - speak sentence by sentence: browsers mispronounce and sometimes cut off long utterances, and short
//   sentences give natural pauses;
// - rewrite things voices read badly (emergency number, units, the brand name) into speakable words;
// - a slightly slower, warmer delivery for Hindi;
// - report word boundaries so the 3D avatar's lips move with the actual words.
(() => {
  const PREFS_KEY = 'medscribe.voice.v1';
  const DEFAULTS = { hi: { rate: 0.95, pitch: 1.0 }, en: { rate: 0.95, pitch: 1.02 } };

  const FEMALE = /lekha|swara|kalpana|kiyara|hindi|हिन्दी|veena|isha|tara|neerja|heera|sangeeta|kajal|aditi|raveena|ananya|female|samantha|karen|moira|tessa|serena|zira|susan|aria|jenny|sonia|libby|natasha|fiona|victoria|allison|ava|nicky/i;
  const MALE = /rishi|aman|ravi|hemant|prabhat|madhur|\bmale\b|daniel|alex|fred|arthur|oliver|thomas|guy|ryan|george|aaron|gordon|rocko|grandpa/i;
  const QUALITY = /natural|neural|online|enhanced|premium|siri/i;

  const prefs = (() => { try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch { return {}; } })();
  const savePrefs = () => { try { localStorage.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* private mode */ } };

  const supported = () => 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window;
  const langOf = (v) => v.lang.replace('_', '-').toLowerCase();

  // Voices load asynchronously (Chrome fills the list after "voiceschanged").
  function voicesReady(timeout = 2000) {
    return new Promise((resolve) => {
      if (!supported()) return resolve([]);
      const now = speechSynthesis.getVoices();
      if (now.length) return resolve(now);
      const timer = setTimeout(() => resolve(speechSynthesis.getVoices()), timeout);
      speechSynthesis.addEventListener('voiceschanged', () => { clearTimeout(timer); resolve(speechSynthesis.getVoices()); }, { once: true });
    });
  }

  function score(v, lang) {
    const l = langOf(v);
    let s = 0;
    if (lang === 'hi') s += l === 'hi-in' ? 40 : l.startsWith('hi') ? 30 : -100;
    else s += l === 'en-in' ? 40 : l === 'en-gb' ? 22 : l === 'en-us' ? 18 : l.startsWith('en') ? 10 : -100;
    if (FEMALE.test(v.name)) s += 30;
    if (MALE.test(v.name)) s -= 50;
    if (QUALITY.test(v.name)) s += 25; // Edge/Azure neural, Mac enhanced/premium, Siri
    if (/google/i.test(v.name)) s += 15; // Chrome's network voices are smoother than the old local ones
    if (/compact|eloquence|espeak/i.test(v.name)) s -= 25;
    return s;
  }

  function ranked(voices, lang) {
    return voices.filter((v) => langOf(v).split('-')[0] === lang).sort((a, b) => score(b, lang) - score(a, lang));
  }

  function chosen(voices, lang) {
    const saved = prefs[lang]?.voice;
    const list = ranked(voices, lang);
    return (saved && list.find((v) => v.name === saved)) || list[0] || null;
  }

  function settings(lang) {
    return { ...DEFAULTS[lang] || DEFAULTS.en, ...(prefs[lang] || {}) };
  }

  // Words and symbols voices read badly, rewritten as they should sound.
  function speakable(text, lang) {
    let t = ` ${text} `;
    if (lang === 'hi') {
      t = t.replace(/\b112\b/g, 'एक एक दो')
        .replace(/MedScribe/gi, 'मेड स्क्राइब')
        .replace(/(\d+)\s*mg\b/gi, '$1 मिलीग्राम')
        .replace(/\bBP\b/g, 'बी पी');
    } else {
      t = t.replace(/\b112\b/g, 'one one two')
        .replace(/MedScribe/g, 'Med Scribe')
        .replace(/(\d+)\s*mg\b/gi, '$1 milligrams')
        .replace(/(\d+)\s*\/\s*(\d+)/g, '$1 over $2');
    }
    return t.replace(/["“”'‘’()]/g, ' ').replace(/\s+/g, ' ').trim();
  }

  // Sentence by sentence, keeping each piece short enough for every browser to read in one go.
  function sentences(text) {
    const parts = text.split(/(?<=[.!?।])\s+/).map((s) => s.trim()).filter(Boolean);
    const out = [];
    for (const p of parts) {
      if (p.length <= 180) { out.push(p); continue; }
      out.push(...p.split(/(?<=,)\s+/).filter(Boolean)); // very long sentence: break at commas
    }
    return out;
  }

  let speaking = null; // { cancelled }

  function speakOne(textPart, voice, opts, hooks, token) {
    return new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(textPart);
      utterance.lang = voice.lang;
      utterance.voice = voice;
      utterance.rate = opts.rate;
      utterance.pitch = opts.pitch;
      let keepAlive;
      const finish = (played) => {
        clearTimeout(guard);
        clearInterval(keepAlive);
        utterance.onstart = utterance.onend = utterance.onerror = utterance.onboundary = null;
        token.finish = null;
        resolve(played);
      };
      const guard = setTimeout(() => {
        finish(false);
        speechSynthesis.cancel();
      }, 3000 + textPart.length * 150 / opts.rate);
      token.finish = () => finish(false);
      utterance.onend = () => finish(true);
      utterance.onerror = () => finish(false);
      utterance.onboundary = (event) => {
        if (event.name === 'word' || event.name === undefined) hooks.onWord?.(event.charLength || 4);
      };
      utterance.onstart = () => {
        hooks.onStart?.();
        if (/google/i.test(voice.name)) {
          keepAlive = setInterval(() => { speechSynthesis.pause(); speechSynthesis.resume(); }, 10000);
        }
      };
      try { speechSynthesis.speak(utterance); } catch { finish(false); }
    });
  }

  async function speak(text, lang, hooks = {}) {
    stop();
    const token = { cancelled: false, finish: null };
    speaking = token;
    try {
      const voice = chosen(await voicesReady(), lang);
      if (!voice || token.cancelled) return false;
      const opts = settings(lang);
      for (const part of sentences(speakable(text, lang))) {
        if (token.cancelled || !await speakOne(part, voice, opts, hooks, token)) return false;
        if (!token.cancelled) await new Promise((resolve) => setTimeout(resolve, 140));
      }
      return !token.cancelled;
    } finally {
      if (speaking === token) speaking = null;
    }
  }

  function stop() {
    if (speaking) {
      speaking.cancelled = true;
      speaking.finish?.();
    }
    speaking = null;
    if (supported()) speechSynthesis.cancel();
  }

  // ---- for the voice picker in the interview form
  async function options(lang) {
    const voices = await voicesReady();
    const list = ranked(voices, lang);
    const current = chosen(voices, lang);
    return list.map((v, i) => ({
      name: v.name, lang: v.lang, recommended: i === 0, selected: v === current,
      female: FEMALE.test(v.name) && !MALE.test(v.name), natural: QUALITY.test(v.name) || /google/i.test(v.name),
    }));
  }

  function choose(lang, values) { prefs[lang] = { ...(prefs[lang] || {}), ...values }; savePrefs(); }

  function advice(list, lang) {
    if (!supported()) return 'This browser cannot speak. Use Chrome or Edge.';
    if (!list.length) {
      return lang === 'hi'
        ? 'No Hindi voice is installed. Use Microsoft Edge (voice "Swara") or Google Chrome (voice "Google हिन्दी"), or add a Hindi voice in your computer settings.'
        : 'No English voice found.';
    }
    if (!list[0].natural) {
      return lang === 'hi'
        ? 'For the most natural Hindi, open MedScribe in Microsoft Edge (voice "Swara – Natural") or Chrome ("Google हिन्दी"). On a Mac you can also download "Lekha (Enhanced)" in System Settings → Accessibility → Spoken Content.'
        : 'For the most natural voice, use Microsoft Edge ("Neerja – Natural") or a Mac "Enhanced" voice.';
    }
    return '';
  }

  window.MedScribeVoice = { speak, stop, options, choose, settings, advice, speakable, sentences, score, voicesReady, DEFAULTS };
})();
