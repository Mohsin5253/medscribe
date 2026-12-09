// MedScribe frontend: captures the microphone, streams 16 kHz PCM over a WebSocket,
// shows transcript segments as they arrive, and renders, edits and exports the AI clinical summary.
(() => {
  const $ = (id) => document.getElementById(id);
  const els = {
    app: $('app'), record: $('record'), status: $('status'), timer: $('timer'), levelBar: $('levelBar'),
    transcript: $('transcript'), summary: $('summary'), summarize: $('summarize'), edit: $('edit'),
    approve: $('approve'), copy: $('copy'), exportBtn: $('export'), sessions: $('sessions'), refresh: $('refresh'),
    search: $('search'), health: $('health'), logout: $('logout'), sessionBar: $('sessionBar'), title: $('title'),
    deleteSession: $('deleteSession'), noteBadge: $('noteBadge'), disclaimer: $('disclaimer'),
    login: $('login'), loginForm: $('loginForm'), loginError: $('loginError'), toasts: $('toasts'),
    email: $('email'), password: $('password'), name: $('name'), nameField: $('nameField'), codeField: $('codeField'),
    signupCode: $('signupCode'), loginTitle: $('loginTitle'), loginIntro: $('loginIntro'), loginSubmit: $('loginSubmit'),
    modeSwitch: $('modeSwitch'), switchText: $('switchText'), switchMode: $('switchMode'),
    account: $('account'), accountDialog: $('accountDialog'), closeAccount: $('closeAccount'), accountWho: $('accountWho'),
    passwordForm: $('passwordForm'), currentPassword: $('currentPassword'), newPassword: $('newPassword'),
    passwordMsg: $('passwordMsg'), auditList: $('auditList'), deleteForm: $('deleteForm'),
    deletePassword: $('deletePassword'), deleteMsg: $('deleteMsg'),
    vocabForm: $('vocabForm'), vocabTerms: $('vocabTerms'), vocabName: $('vocabName'), vocabMsg: $('vocabMsg'),
    pName: $('pName'), pAge: $('pAge'), pSex: $('pSex'), pdf: $('pdf'),
    clinicForm: $('clinicForm'), clinicMsg: $('clinicMsg'), cName: $('cName'), cPhone: $('cPhone'),
    cAddress: $('cAddress'), cSuggest: $('cSuggest'), cEmail: $('cEmail'), cDoctor: $('cDoctor'), cQual: $('cQual'), cReg: $('cReg'),
    interviewBtn: $('interviewBtn'), interview: $('interview'), ivAvatar: $('ivAvatar'), ivCaption: $('ivCaption'),
    ivState: $('ivState'), ivLevel: $('ivLevel'), ivClose: $('ivClose'), ivForm: $('ivForm'), ivName: $('ivName'),
    ivAge: $('ivAge'), ivSex: $('ivSex'), ivPhone: $('ivPhone'), ivConsent: $('ivConsent'), ivError: $('ivError'),
    ivLive: $('ivLive'), ivChat: $('ivChat'), ivDone: $('ivDone'), ivEnd: $('ivEnd'), ivResult: $('ivResult'),
    ivUrgent: $('ivUrgent'), ivResultText: $('ivResultText'), ivPdf: $('ivPdf'), ivOpen: $('ivOpen'),
    ivVoice: $('ivVoice'), ivRate: $('ivRate'), ivPitch: $('ivPitch'), ivTest: $('ivTest'), ivVoiceTip: $('ivVoiceTip'),
    ivVoiceName: $('ivVoiceName'),
  };

  const FINISH_TIMEOUT_MS = 60_000; // give up waiting for the last segments after this long
  const NOT_MENTIONED = 'Not mentioned';

  // The open session (what the transcript and summary panels show).
  const blankSession = (id = null) => ({
    id, title: '', segments: [], summary: null, reviewed: false, kind: 'consultation',
    patient: { name: '', age: '', sex: '', phone: '' },
  });
  let current = blankSession();
  let sessionsCache = [];
  let rec = null; // the active recording, or null; each recording gets its own object so a stale socket can't write into a newer one
  let busy = false; // a summary request or save is in flight
  let editing = false;
  let healthTimer = null;
  let serverVoice = false; // a server voice (Sarvam) is configured; otherwise the tuned browser voice speaks
  let me = null; // the signed-in user
  let authInfo = { signup_allowed: false, signup_code_required: false };
  let signupMode = false;

  // ---------------------------------------------------------------- helpers
  const fmt = (s) => {
    const m = Math.floor(s / 60), r = Math.floor(s % 60);
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  };
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const setStatus = (text, cls) => { els.status.textContent = text; els.status.className = `status ${cls}`; };

  function toast(message, kind = 'error', ms = 6000) {
    const t = el('div', message, `toast ${kind}`);
    els.toasts.append(t);
    setTimeout(() => t.remove(), ms);
  }

  class AuthError extends Error {}

  async function api(path, options = {}) {
    let res;
    try {
      res = await fetch(path, { credentials: 'same-origin', ...options });
    } catch {
      throw new Error('Cannot reach the MedScribe server. Is it running?');
    }
    if (res.status === 401 && !path.startsWith('/api/login')) { showLogin(); throw new AuthError('Sign in required'); }
    if (res.status === 204) return null;
    const type = res.headers.get('content-type') || '';
    const body = type.includes('json') ? await res.json() : await res.text();
    if (!res.ok) {
      const detail = typeof body === 'object' && body ? body.detail : body;
      throw new Error(typeof detail === 'string' ? detail : res.statusText || `HTTP ${res.status}`);
    }
    return body;
  }
  const report = (e) => { if (!(e instanceof AuthError)) toast(e.message); };

  // ---------------------------------------------------------------- auth
  const json = (body, method = 'POST') => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  function setSignupMode(on) {
    signupMode = on && authInfo.signup_allowed;
    els.nameField.hidden = !signupMode;
    els.codeField.hidden = !(signupMode && authInfo.signup_code_required);
    els.loginTitle.textContent = signupMode ? 'Create your MedScribe account' : 'Sign in to MedScribe';
    els.loginIntro.textContent = signupMode
      ? 'Your sessions are private to your account.'
      : 'Use the email and password for your MedScribe account.';
    els.loginSubmit.textContent = signupMode ? 'Create account' : 'Sign in';
    els.password.autocomplete = signupMode ? 'new-password' : 'current-password';
    els.password.placeholder = signupMode ? 'At least 10 characters' : '';
    els.modeSwitch.hidden = !authInfo.signup_allowed;
    els.switchText.textContent = signupMode ? 'Already have an account?' : 'New to MedScribe?';
    els.switchMode.textContent = signupMode ? 'Sign in' : 'Create an account';
    els.loginError.textContent = '';
  }

  function showLogin() {
    me = null;
    els.account.hidden = true;
    els.logout.hidden = true;
    setSignupMode(signupMode);
    els.login.hidden = false;
    els.app.setAttribute('aria-hidden', 'true');
    (signupMode ? els.name : els.email).focus();
  }

  function signedIn(user) {
    me = user;
    els.login.hidden = true;
    els.app.removeAttribute('aria-hidden');
    els.account.textContent = user.name || user.email;
    els.account.hidden = false;
    els.logout.hidden = false;
  }

  async function initAuth() {
    const a = await api('/api/auth');
    authInfo = a;
    if (!a.authenticated) { showLogin(); return false; }
    signedIn(a.user);
    return true;
  }

  els.switchMode.onclick = () => { setSignupMode(!signupMode); (signupMode ? els.name : els.email).focus(); };

  els.loginForm.onsubmit = async (e) => {
    e.preventDefault();
    els.loginError.textContent = '';
    const email = els.email.value.trim(), password = els.password.value;
    if (!email || !password) { els.loginError.textContent = 'Enter your email and password.'; return; }
    if (signupMode && password.length < 10) { els.loginError.textContent = 'Use a password of at least 10 characters.'; return; }
    els.loginSubmit.disabled = true;
    try {
      const user = signupMode
        ? await api('/api/signup', json({ email, password, name: els.name.value.trim(), signup_code: els.signupCode.value.trim() }))
        : await api('/api/login', json({ email, password }));
      els.password.value = '';
      els.signupCode.value = '';
      signedIn(user);
      clearSession();
      loadSessions();
      if (signupMode) toast('Welcome to MedScribe. Press Start recording to begin.', 'info', 4000);
    } catch (err) { els.loginError.textContent = err.message; }
    finally { els.loginSubmit.disabled = false; }
  };

  els.logout.onclick = async () => {
    if (rec) return toast('Stop the recording before signing out.', 'info');
    if (editing && !confirm('Discard your unsaved edits to the note?')) return;
    await api('/api/logout', { method: 'POST' }).catch(() => {});
    clearSession();
    sessionsCache = [];
    els.sessions.replaceChildren();
    setSignupMode(false);
    showLogin();
  };

  // ---------------------------------------------------------------- account
  const ACTIONS = {
    signup: 'Created account', login: 'Signed in', login_failed: 'Failed sign-in attempt', logout: 'Signed out',
    password_change: 'Changed password', recording_start: 'Started recording', recording_end: 'Finished recording',
    session_view: 'Opened session', session_rename: 'Renamed session', session_delete: 'Deleted session',
    session_export: 'Exported session', summary_generate: 'Generated AI note', summary_review: 'Reviewed note',
    summary_edit: 'Edited note', segment_edit: 'Corrected transcript', vocabulary_update: 'Updated vocabulary',
    profile_update: 'Updated letterhead', patient_update: 'Updated patient details', report_download: 'Downloaded PDF report',
    interview_urgent: 'Interview flagged urgent',
  };

  async function loadVocabulary() {
    els.vocabMsg.textContent = '';
    try {
      const v = await api('/api/account/vocabulary');
      els.vocabTerms.value = v.terms.join('\n');
      els.vocabName.textContent = v.name_terms.length
        ? `Your name (${v.name_terms.join(', ')}) is always included.`
        : 'Add your full name to your account to have it included automatically.';
    } catch (e) { report(e); }
  }

  els.vocabForm.onsubmit = async (e) => {
    e.preventDefault();
    const terms = els.vocabTerms.value.split('\n').map((t) => t.trim()).filter(Boolean);
    try {
      const v = await api('/api/account/vocabulary', json({ terms }, 'PUT'));
      els.vocabTerms.value = v.terms.join('\n');
      els.vocabMsg.textContent = '';
      toast(`Vocabulary saved (${v.terms.length} ${v.terms.length === 1 ? 'term' : 'terms'}). It applies from the next segment.`, 'info', 3500);
    } catch (err) { els.vocabMsg.textContent = err.message; }
  };

  const CLINIC_TOGGLES = { cSuggest: 'medicine_suggestions' };
  const CLINIC_FIELDS = { cName: 'clinic_name', cPhone: 'clinic_phone', cAddress: 'clinic_address', cEmail: 'clinic_email',
    cDoctor: 'doctor_name', cQual: 'qualifications', cReg: 'registration_number' };

  async function loadClinic() {
    els.clinicMsg.textContent = '';
    try {
      const p = await api('/api/account/profile');
      for (const [id, key] of Object.entries(CLINIC_FIELDS)) els[id].value = p[key] || '';
      for (const [id, key] of Object.entries(CLINIC_TOGGLES)) els[id].checked = !!p[key];
    } catch (e) { report(e); }
  }

  els.clinicForm.onsubmit = async (e) => {
    e.preventDefault();
    const body = {};
    for (const [id, key] of Object.entries(CLINIC_FIELDS)) body[key] = els[id].value.trim();
    for (const [id, key] of Object.entries(CLINIC_TOGGLES)) body[key] = els[id].checked;
    try {
      await api('/api/account/profile', json(body, 'PUT'));
      els.clinicMsg.textContent = '';
      toast('Letterhead saved. It appears on every PDF report.', 'info', 3000);
    } catch (err) { els.clinicMsg.textContent = err.message; }
  };

  async function openAccount() {
    els.accountWho.textContent = me ? `${me.name ? `${me.name} · ` : ''}${me.email}` : '';
    els.passwordMsg.textContent = '';
    els.deleteMsg.textContent = '';
    loadVocabulary();
    loadClinic();
    els.auditList.replaceChildren(el('li', 'Loading…', 'placeholder'));
    els.accountDialog.showModal();
    try {
      const events = await api('/api/audit');
      els.auditList.replaceChildren();
      if (!events.length) els.auditList.append(el('li', 'No activity yet.', 'placeholder'));
      for (const ev of events.slice(0, 50)) {
        const li = el('li');
        li.append(el('span', new Date(ev.at).toLocaleString(), 'when'), el('span', ACTIONS[ev.action] || ev.action));
        if (ev.ip) li.append(el('span', ev.ip, 'ip'));
        els.auditList.append(li);
      }
    } catch (e) { els.auditList.replaceChildren(); report(e); }
  }

  els.account.onclick = openAccount;
  els.closeAccount.onclick = () => els.accountDialog.close();

  els.passwordForm.onsubmit = async (e) => {
    e.preventDefault();
    els.passwordMsg.textContent = '';
    try {
      await api('/api/account/password', json({ current_password: els.currentPassword.value, new_password: els.newPassword.value }));
      els.passwordForm.reset();
      toast('Password updated. Other devices were signed out.', 'info', 4000);
    } catch (err) { els.passwordMsg.textContent = err.message; }
  };

  els.deleteForm.onsubmit = async (e) => {
    e.preventDefault();
    els.deleteMsg.textContent = '';
    if (rec) { els.deleteMsg.textContent = 'Stop the recording first.'; return; }
    if (!confirm('Permanently delete your account and ALL sessions, transcripts and notes? This cannot be undone.')) return;
    try {
      await api('/api/account', json({ password: els.deletePassword.value }, 'DELETE'));
      els.deleteForm.reset();
      els.accountDialog.close();
      clearSession();
      sessionsCache = [];
      els.sessions.replaceChildren();
      setSignupMode(false);
      showLogin();
      toast('Your account and data were deleted.', 'info', 5000);
    } catch (err) { els.deleteMsg.textContent = err.message; }
  };

  // ---------------------------------------------------------------- health
  async function checkHealth() {
    clearTimeout(healthTimer);
    try {
      const h = await (await fetch('/health')).json();
      serverVoice = h.voice === 'sarvam';
      const where = h.stt_provider === 'local' ? 'local' : 'Groq';
      const parts = [`${h.stt_model} (${where})${h.stt_ready ? '' : ' — loading…'}`];
      parts.push(h.llm_configured ? h.llm_model : 'LLM key missing');
      els.health.textContent = parts.join(' · ');
      els.health.className = `pill ${!h.llm_configured ? 'bad' : h.stt_ready ? 'ok' : 'warn'}`;
      els.health.title = h.llm_configured
        ? `Speech-to-text: Whisper ${h.stt_model}${h.transcript_cleanup ? ' + medical proofreading' : ''}`
        : 'Set GROQ_API_KEY in .env and restart the server to enable transcription and summaries.';
      if (!h.stt_ready && h.llm_configured) healthTimer = setTimeout(checkHealth, 3000);
    } catch {
      els.health.textContent = 'Server offline';
      els.health.className = 'pill bad';
      healthTimer = setTimeout(checkHealth, 5000);
    }
  }

  // ---------------------------------------------------------------- history
  async function loadSessions() {
    try { sessionsCache = await api('/api/sessions'); } catch (e) { return report(e); }
    renderSessions();
  }

  function renderSessions() {
    const q = els.search.value.trim().toLowerCase();
    const list = q
      ? sessionsCache.filter((s) => `${s.patient_name} ${s.title} ${s.preview}`.toLowerCase().includes(q))
      : sessionsCache;
    els.sessions.replaceChildren();
    if (!list.length) {
      els.sessions.append(el('li', q ? 'No matching sessions' : 'No sessions yet', 'placeholder'));
      return;
    }
    for (const s of list) {
      const li = el('li');
      li.tabIndex = 0;
      li.setAttribute('role', 'button');
      if (s.id === current.id) li.classList.add('active');
      const when = el('div', undefined, 'when');
      const tag = s.summary_reviewed ? el('span', '✓ reviewed', 'tag ok') : s.has_summary ? el('span', 'draft', 'tag') : el('span', '');
      when.append(el('span', new Date(s.created_at).toLocaleString()), tag);
      li.append(when);
      const heading = [s.patient_name, s.title].filter(Boolean).join(' · ');
      if (heading) li.append(el('div', heading, 'title'));
      if (s.kind === 'interview') when.prepend(el('span', '🩺', 'kind'));
      li.append(el('div', s.preview || '(no speech)', 'preview'));
      const open = () => { if (rec) return toast('Stop the recording before opening another session.', 'info'); openSession(s.id); };
      li.onclick = open;
      li.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } };
      els.sessions.append(li);
    }
  }

  els.search.oninput = renderSessions;

  async function openSession(id) {
    if (editing && !confirm('Discard your unsaved edits to the note?')) return;
    let s;
    try { s = await api(`/api/sessions/${id}`); } catch (e) { return report(e); }
    editing = false;
    current = { id: s.id, title: s.title, segments: s.segments, summary: s.summary, reviewed: s.summary_reviewed,
      kind: s.kind, patient: s.patient };
    els.pName.value = s.patient.name;
    els.pAge.value = s.patient.age;
    els.pSex.value = s.patient.sex;
    els.transcript.replaceChildren();
    if (!s.segments.length) els.transcript.append(el('p', 'No speech was captured in this session.', 'placeholder'));
    s.segments.forEach(addSegment);
    els.title.value = s.title;
    els.sessionBar.hidden = false;
    if (!busy) setStatus('Idle', 'idle');
    renderNote();
    renderSessions();
  }

  function clearSession() {
    current = blankSession();
    editing = false;
    els.sessionBar.hidden = true;
    els.title.value = '';
    els.pName.value = ''; els.pAge.value = ''; els.pSex.value = '';
    els.transcript.replaceChildren(el('p', 'Press Start recording and speak naturally. Text appears after each pause; click any line to correct it.', 'placeholder'));
    renderNote();
  }

  async function saveTitle() {
    const title = els.title.value.trim();
    if (!current.id || title === current.title) return;
    try {
      await api(`/api/sessions/${current.id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
      });
      current.title = title;
      const cached = sessionsCache.find((s) => s.id === current.id);
      if (cached) cached.title = title;
      renderSessions();
    } catch (e) { report(e); }
  }
  els.title.onblur = saveTitle;

  async function savePatient() {
    if (!current.id) return;
    const patient = { ...current.patient, name: els.pName.value.trim(), age: els.pAge.value.trim(), sex: els.pSex.value };
    if (JSON.stringify(patient) === JSON.stringify(current.patient)) return;
    try {
      const s = await api(`/api/sessions/${current.id}`, json({ patient }, 'PATCH'));
      current.patient = s.patient;
      const cached = sessionsCache.find((x) => x.id === current.id);
      if (cached) cached.patient_name = s.patient.name;
      renderSessions();
    } catch (e) { report(e); }
  }
  for (const f of [els.pName, els.pAge]) {
    f.onblur = savePatient;
    f.onkeydown = (e) => { if (e.key === 'Enter') f.blur(); };
  }
  els.pSex.onchange = savePatient;
  els.title.onkeydown = (e) => { if (e.key === 'Enter') els.title.blur(); if (e.key === 'Escape') { els.title.value = current.title; els.title.blur(); } };

  els.deleteSession.onclick = async () => {
    if (!current.id || rec) return;
    const label = current.title || new Date((sessionsCache.find((s) => s.id === current.id) || {}).created_at || Date.now()).toLocaleString();
    if (!confirm(`Delete the session "${label}"? Its transcript and note will be permanently removed.`)) return;
    try {
      await api(`/api/sessions/${current.id}`, { method: 'DELETE' });
      clearSession();
      await loadSessions();
      toast('Session deleted.', 'info', 3000);
    } catch (e) { report(e); }
  };

  // ---------------------------------------------------------------- transcript
  function markEdited(span, seg) {
    const changed = seg.raw_text && seg.raw_text !== seg.text;
    span.classList.toggle('polished', !!changed && !seg.edited);
    span.classList.toggle('corrected', !!seg.edited);
    const heard = changed ? `Whisper heard: “${seg.raw_text}”\n` : '';
    span.title = seg.id != null ? `${heard}${seg.edited ? 'Corrected by you. ' : ''}Click to correct this line.` : heard;
  }

  function segmentNode(seg) {
    const p = el('p', undefined, 'seg');
    if (seg.id != null) p.dataset.id = seg.id;
    const span = el('span', seg.text, 'seg-text');
    markEdited(span, seg);
    if (seg.id != null) {
      span.tabIndex = 0;
      span.setAttribute('role', 'button');
      span.onclick = () => editSegment(seg, p);
      span.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); editSegment(seg, p); } };
    }
    if (seg.speaker) {
      p.classList.add(seg.speaker);
      span.prepend(el('b', seg.speaker === 'assistant' ? 'Assistant: ' : 'Patient: ', 'who'));
    }
    if (seg.translation) span.append(el('span', seg.translation, 'translation')); // English meaning of Hindi
    p.append(el('time', fmt(seg.start)), span);
    return p;
  }

  function addSegment(seg) {
    els.transcript.querySelector('.placeholder')?.remove();
    const atBottom = els.transcript.scrollHeight - els.transcript.scrollTop - els.transcript.clientHeight < 40;
    els.transcript.append(segmentNode(seg));
    if (atBottom) els.transcript.scrollTop = els.transcript.scrollHeight;
  }

  function updateSegment(id, text) {
    const seg = current.segments.find((s) => s.id === id);
    if (!seg || seg.edited) return; // never overwrite the clinician's own correction
    seg.text = text;
    const p = els.transcript.querySelector(`p.seg[data-id="${id}"]`);
    if (p && !p.classList.contains('editing')) p.replaceWith(segmentNode(seg));
  }

  // Click a line to correct it. Enter saves, Shift+Enter adds a line break, Escape cancels.
  function editSegment(seg, p) {
    if (p.classList.contains('editing')) return;
    const sessionId = current.id;
    p.classList.add('editing');
    const box = el('div', undefined, 'seg-edit');
    const ta = el('textarea');
    ta.value = seg.text;
    ta.rows = Math.min(8, Math.max(2, Math.ceil(seg.text.length / 60)));
    ta.setAttribute('aria-label', 'Correct this transcript line');
    const remember = el('label', undefined, 'remember');
    const cb = el('input');
    cb.type = 'checkbox';
    cb.checked = true;
    remember.append(cb, document.createTextNode(' Remember new words (names, drugs) for next time'));
    const save = el('button', 'Save', 'primary');
    const cancel = el('button', 'Cancel', 'ghost');
    const actions = el('div', undefined, 'seg-actions');
    actions.append(save, cancel, remember);
    if (seg.raw_text && seg.raw_text !== seg.text) actions.append(el('small', `Whisper heard: “${seg.raw_text}”`, 'heard'));
    box.append(ta, actions);
    p.querySelector('.seg-text').replaceWith(box);
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);

    const close = () => { if (p.isConnected) p.replaceWith(segmentNode(seg)); };
    cancel.onclick = close;
    save.onclick = async () => {
      const text = ta.value.trim();
      if (!text) return toast('A line cannot be empty. Cancel to keep it as it was.', 'info');
      if (text === seg.text) return close();
      save.disabled = true;
      try {
        const r = await api(`/api/sessions/${sessionId}/segments/${seg.id}`, json({ text, remember: cb.checked }, 'PATCH'));
        seg.text = r.text;
        seg.edited = true;
        close();
        const notes = [];
        if (r.remembered.length) notes.push(`Remembered: ${r.remembered.join(', ')}`);
        if (current.id === sessionId && current.summary) notes.push('Regenerate the summary to include this correction.');
        toast(['Correction saved.', ...notes].join(' '), 'info', notes.length ? 6000 : 2500);
      } catch (e) { save.disabled = false; report(e); }
    };
    ta.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); save.onclick(); }
      else if (e.key === 'Escape') { e.preventDefault(); close(); }
    };
  }

  // ---------------------------------------------------------------- recording
  function micErrorMessage(e) {
    if (!window.isSecureContext) return 'The microphone only works over HTTPS (or on localhost). Open MedScribe through a secure address.';
    if (e.name === 'NotAllowedError') return 'Microphone access was blocked. Allow it in the browser’s site settings and try again.';
    if (e.name === 'NotFoundError') return 'No microphone was found. Connect one and try again.';
    if (e.name === 'NotReadableError') return 'The microphone is in use by another app.';
    return `Could not start the microphone: ${e.message}`;
  }

  // Resolves once the server has created the session; rejects with the server's reason otherwise
  // (signed out, already recording in another tab, daily limit reached, ...).
  function openSocket(mode, lang) {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const query = mode === 'interview' ? `?mode=interview&lang=${lang === 'hi' ? 'hi' : 'en'}` : '';
    const ws = new WebSocket(`${proto}://${location.host}/ws/transcribe${query}`);
    ws.binaryType = 'arraybuffer';
    return new Promise((resolve, reject) => {
      let reason = null;
      ws.onmessage = (e) => {
        const m = JSON.parse(e.data);
        if (m.type === 'session') resolve({ ws, sessionId: m.session_id });
        else if (m.type === 'error') reason = m.message;
      };
      ws.onerror = () => {};
      ws.onclose = (e) => reject(new Error(e.code === 4401 ? 'Your sign-in expired. Sign in again.'
        : reason || 'Could not connect to the transcription server.'));
    });
  }

  // Ask the browser to capture at 16 kHz so its own resampler does the work. Some browsers refuse to
  // connect a microphone to a context at another rate; then fall back to the device rate and let the
  // worklet filter and resample.
  async function audioGraph(stream) {
    for (const opts of [{ sampleRate: 16000 }, {}]) {
      let ctx;
      try {
        ctx = new AudioContext(opts);
        const source = ctx.createMediaStreamSource(stream);
        await ctx.audioWorklet.addModule('/static/recorder-worklet.js');
        return { ctx, source };
      } catch (e) {
        if (ctx && ctx.state !== 'closed') ctx.close();
        if (!opts.sampleRate) throw e;
      }
    }
  }

  // options.mode = 'interview' records a patient talking to the avatar; options.onFinished(sessionId | null)
  // runs once the server has saved everything. Returns the recording, or null if it could not start.
  async function start(options = {}) {
    if (rec || busy) return null;
    if (editing && !confirm('Discard your unsaved edits to the note?')) return null;
    if (!navigator.mediaDevices?.getUserMedia) { toast(micErrorMessage(new Error('unsupported'))); return null; }
    els.record.disabled = true;
    setStatus('Starting…', 'busy');
    const r = { ws: null, stream: null, audioCtx: null, node: null, analyser: null, timerId: null, levelId: null, finishTimer: null, sessionId: null, gotSegment: false, startedAt: 0, finishing: false,
      mode: options.mode || 'consultation', onFinished: options.onFinished, muted: false, flushResolve: null };
    try {
      // Browser noise suppression smears consonants and drops quiet syllables, which costs Whisper
      // more accuracy than the background noise it removes, so it stays off.
      r.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: false, autoGainControl: true },
      });
      const graph = await audioGraph(r.stream);
      r.audioCtx = graph.ctx;
      r.source = graph.source;
      const sock = await openSocket(r.mode, options.lang);
      r.ws = sock.ws;
      r.sessionId = sock.sessionId;
    } catch (e) {
      cleanup(r);
      els.record.disabled = false;
      setStatus('Idle', 'idle');
      if (e.message?.includes('Sign in')) showLogin();
      toast(e instanceof DOMException ? micErrorMessage(e) : e.message);
      return null;
    }

    rec = r;
    const source = r.source;
    r.node = new AudioWorkletNode(r.audioCtx, 'pcm-recorder');
    r.analyser = r.audioCtx.createAnalyser();
    r.analyser.fftSize = 512;
    source.connect(r.analyser);
    source.connect(r.node);
    // While the avatar speaks the microphone is "muted": silence is sent instead of audio, so the assistant
    // never transcribes itself and the audio clock stays in step with real time.
    r.node.port.onmessage = (e) => {
      if (r.ws.readyState === WebSocket.OPEN) r.ws.send(r.muted ? new ArrayBuffer(e.data.byteLength) : e.data);
    };
    r.ws.onmessage = (e) => onMessage(r, JSON.parse(e.data));
    r.ws.onclose = () => onClosed(r);
    r.ws.onerror = null;
    r.stream.getAudioTracks()[0].onended = () => { if (rec === r && !r.finishing) { toast('The microphone was disconnected.'); stop(); } };

    editing = false;
    current = blankSession(r.sessionId);
    current.kind = r.mode === 'interview' ? 'interview' : 'consultation';
    els.sessionBar.hidden = true;
    els.title.value = '';
    els.transcript.replaceChildren(el('p', 'Listening… speak naturally; text appears after each pause.', 'placeholder'));
    renderNote();
    r.startedAt = performance.now();
    r.timerId = setInterval(() => { els.timer.textContent = fmt((performance.now() - r.startedAt) / 1000); }, 250);
    r.levelId = setInterval(() => drawLevel(r), 80);
    els.record.textContent = '■ Stop';
    els.record.classList.add('recording');
    els.record.disabled = false;
    setStatus('Recording', 'live');
    renderSessions();
    return r;
  }

  // Close the phrase being spoken and wait until everything said so far is transcribed and saved.
  function flushSpeech(r) {
    return new Promise((resolve) => {
      if (!r || r.ws.readyState !== WebSocket.OPEN) return resolve();
      const timer = setTimeout(resolve, 20_000);
      r.flushResolve = () => { clearTimeout(timer); r.flushResolve = null; resolve(); };
      r.node?.port.postMessage('flush');
      setTimeout(() => { if (r.ws.readyState === WebSocket.OPEN) r.ws.send(JSON.stringify({ type: 'flush' })); }, 120);
    });
  }

  function micLevel(r) {
    if (!r?.analyser) return 0;
    const buf = new Uint8Array(r.analyser.fftSize);
    r.analyser.getByteTimeDomainData(buf);
    let peak = 0;
    for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
    return peak / 128;
  }

  function drawLevel(r) {
    els.levelBar.style.width = `${Math.min(100, micLevel(r) * 160)}%`;
  }

  function cleanup(r) {
    clearInterval(r.timerId); clearInterval(r.levelId); clearTimeout(r.finishTimer);
    r.stream?.getTracks().forEach((t) => t.stop());
    if (r.audioCtx && r.audioCtx.state !== 'closed') r.audioCtx.close();
    if (r.ws && r.ws.readyState <= WebSocket.OPEN) { r.ws.onclose = null; r.ws.close(); }
    els.levelBar.style.width = '0';
  }

  function stop() {
    const r = rec;
    if (!r || r.finishing) return;
    r.finishing = true;
    clearInterval(r.timerId); clearInterval(r.levelId);
    els.levelBar.style.width = '0';
    r.node?.port.postMessage('flush');
    // Give the worklet a moment to post its last chunk, then tell the server we're done.
    setTimeout(() => {
      r.stream?.getTracks().forEach((t) => t.stop());
      if (r.ws.readyState === WebSocket.OPEN) r.ws.send(JSON.stringify({ type: 'stop' }));
    }, 150);
    r.finishTimer = setTimeout(() => finish(r, 'The server took too long to finish. Segments received so far were saved.'), FINISH_TIMEOUT_MS);
    els.record.textContent = '● Start recording';
    els.record.classList.remove('recording');
    els.record.disabled = true; // until the server confirms the last segment
    setStatus('Finishing…', 'busy');
  }

  function finish(r, warning) {
    if (rec !== r) return;
    cleanup(r);
    rec = null;
    els.record.disabled = false;
    els.record.textContent = '● Start recording';
    els.record.classList.remove('recording');
    if (warning) toast(warning);
    r.flushResolve?.();
    if (r.sessionId && r.gotSegment) {
      setStatus('Done', 'idle');
      openSession(r.sessionId).then(loadSessions);
    } else {
      setStatus('Idle', 'idle');
      els.transcript.replaceChildren(el('p', 'No speech detected. Check your microphone and try again.', 'placeholder'));
      loadSessions();
    }
    r.onFinished?.(r.sessionId && r.gotSegment ? r.sessionId : null);
  }

  function onClosed(r) {
    if (rec !== r) return;
    finish(r, r.finishing ? null : 'Lost the connection to the server. Segments received so far were saved.');
  }

  function onMessage(r, msg) {
    if (rec !== r) return; // a message from an older recording
    if (msg.type === 'segment') {
      r.gotSegment = true; current.segments.push(msg); addSegment(msg);
      if (r.mode === 'interview') ivBubble('patient', msg.text, msg.id, msg.translation);
    } else if (msg.type === 'segment_update') {
      updateSegment(msg.id, msg.text);
      if (r.mode === 'interview') ivBubbleUpdate(msg.id, msg.text);
    } else if (msg.type === 'flushed') r.flushResolve?.();
    else if (msg.type === 'error') { toast(msg.message); if (!r.finishing && /limit/.test(msg.message)) stop(); }
    else if (msg.type === 'done') { if (!msg.session_id) r.gotSegment = false; finish(r); }
  }

  window.addEventListener('beforeunload', (e) => { if (rec || editing) { e.preventDefault(); e.returnValue = ''; } });

  // ---------------------------------------------------------------- summary
  function noteToText(s) {
    const list = (items, empty = NOT_MENTIONED) => (items.length ? items : [empty]).map((i) => `- ${i}`).join('\n');
    const meds = s.medications.map((m) => `${m.name} — ${m.dose}, ${m.frequency}`);
    return [
      current.title ? `${current.title}\n` : '',
      `CLINICAL SUMMARY${current.reviewed ? ' (reviewed)' : ' (AI draft — review before use)'}`,
      `\nChief complaint:\n${s.chief_complaint}`,
      `\nHistory of present illness:\n${s.history_of_present_illness}`,
      `\nPast medical history:\n${list(s.past_medical_history)}`,
      `\nMedications:\n${list(meds)}`,
      `\nAllergies:\n${list(s.allergies)}`,
      `\nVitals & findings:\n${list(s.vitals_and_findings)}`,
      `\nAssessment:\n${s.assessment}`,
      `\nPlan:\n${list(s.plan)}`,
      `\nFollow-up:\n${s.follow_up}`,
      `\nRed flags:\n${list(s.red_flags, 'None noted')}`,
      ...(s.suggested_medicines?.length || s.suggestion_note ? [
        `\nSuggested medicines (AI suggestion, not a prescription):\n${s.suggested_medicines.map((m) => `- ${medLine(m)}`).join('\n')}`,
        s.suggestion_note ? `\n${s.suggestion_note}` : '',
      ] : []),
    ].join('\n').trim();
  }

  const medLine = (m) => `${m.name}${m.use ? ` — for ${m.use}` : ''}: ${m.dose}${m.avoid ? `. Avoid if: ${m.avoid}` : ''}`;

  // AI-suggested over-the-counter medicines, always shown with their disclaimer (or why there are none).
  function suggestionsBlock(s) {
    const frag = document.createDocumentFragment();
    if (!s.suggested_medicines?.length && !s.suggestion_note) return frag;
    const box = el('div', undefined, 'suggest-box');
    box.append(el('h3', 'Suggested medicines · AI suggestion, not a prescription'));
    if (s.suggested_medicines.length) {
      const ul = el('ul');
      for (const m of s.suggested_medicines) {
        const li = el('li');
        li.append(el('b', m.name), document.createTextNode(`${m.use ? ` — for ${m.use}` : ''}: ${m.dose}`));
        if (m.avoid) li.append(el('div', `Avoid if: ${m.avoid}`, 'avoid'));
        ul.append(li);
      }
      box.append(ul);
    }
    if (s.suggestion_note) box.append(el('p', s.suggestion_note, 'suggest-note'));
    frag.append(box);
    return frag;
  }

  function section(title, value, cls) {
    const frag = document.createDocumentFragment();
    frag.append(el('h3', title));
    if (Array.isArray(value)) {
      const ul = el('ul');
      (value.length ? value : [NOT_MENTIONED]).forEach((v) => ul.append(el('li', v, cls)));
      frag.append(ul);
    } else frag.append(el('p', value));
    return frag;
  }

  function updateButtons() {
    const hasSession = !!current.id && !rec;
    const hasText = current.segments.length > 0;
    const hasNote = !!current.summary;
    els.summarize.disabled = !hasSession || !hasText || busy || editing;
    els.summarize.textContent = hasNote ? 'Regenerate' : 'Generate summary';
    els.edit.disabled = !hasSession || !hasNote || busy || editing;
    els.approve.disabled = !hasSession || !hasNote || busy || editing || current.reviewed;
    els.copy.disabled = !hasNote || editing;
    els.exportBtn.disabled = !hasSession || editing;
    els.pdf.disabled = !hasSession || !hasNote || editing;
    els.interviewBtn.disabled = !!rec || busy;
    els.deleteSession.disabled = !hasSession || busy;
    els.noteBadge.hidden = !hasNote;
    els.noteBadge.textContent = current.reviewed ? 'Reviewed' : 'AI draft';
    els.noteBadge.className = `badge ${current.reviewed ? 'ok' : 'draft'}`;
    els.disclaimer.hidden = hasNote && current.reviewed;
  }

  function renderNote() {
    const s = current.summary;
    if (!s) {
      els.summary.replaceChildren(el('p', current.id && current.segments.length
        ? 'Click Generate summary to draft the clinical note from this transcript.'
        : 'The SOAP-style note will appear here after you stop recording and click Generate summary.', 'placeholder'));
    } else {
      els.summary.replaceChildren(
        section('Chief complaint', s.chief_complaint),
        section('History of present illness', s.history_of_present_illness),
        section('Past medical history', s.past_medical_history),
        section('Medications', s.medications.map((m) => `${m.name} — ${m.dose}, ${m.frequency}`)),
        section('Allergies', s.allergies),
        section('Vitals & findings', s.vitals_and_findings),
        section('Assessment', s.assessment),
        section('Plan', s.plan),
        section('Follow-up', s.follow_up),
        section('Red flags', s.red_flags.length ? s.red_flags : ['None noted'], s.red_flags.length ? 'redflag' : ''),
        suggestionsBlock(s),
      );
    }
    updateButtons();
  }

  els.summarize.onclick = async () => {
    const id = current.id;
    if (!id) return;
    if (current.reviewed && !confirm('This note has been reviewed. Regenerating replaces it with a new AI draft. Continue?')) return;
    busy = true;
    updateButtons();
    setStatus('Summarising…', 'busy');
    els.summary.replaceChildren(el('p', 'Generating the clinical note with the LLM… this usually takes a few seconds.', 'placeholder'));
    try {
      const summary = await api(`/api/sessions/${id}/summary`, { method: 'POST' });
      if (current.id === id) { current.summary = summary; current.reviewed = false; }
      setStatus('Done', 'idle');
      loadSessions();
    } catch (e) {
      report(e);
      setStatus('Error', 'live');
    } finally {
      busy = false;
      if (current.id === id) renderNote(); else updateButtons();
    }
  };

  // ---------------------------------------------------------------- editing
  const FIELDS = [
    ['chief_complaint', 'Chief complaint', 'text'],
    ['history_of_present_illness', 'History of present illness', 'text'],
    ['past_medical_history', 'Past medical history', 'list'],
    ['medications', 'Medications', 'meds'],
    ['allergies', 'Allergies', 'list'],
    ['vitals_and_findings', 'Vitals & findings', 'list'],
    ['assessment', 'Assessment', 'text'],
    ['plan', 'Plan', 'list'],
    ['follow_up', 'Follow-up', 'text'],
    ['red_flags', 'Red flags', 'list'],
    ['suggested_medicines', 'Suggested medicines (AI)', 'suggest'],
  ];
  const HINTS = { list: 'One item per line', meds: 'One per line: name | dose | frequency', text: '',
    suggest: 'One per line: name | for | dose | avoid if. Delete a line to remove it' };

  function startEdit() {
    const s = current.summary;
    if (!s) return;
    editing = true;
    const form = el('form', undefined, 'note-form');
    for (const [key, label, kind] of FIELDS) {
      const id = `f_${key}`;
      const lab = el('label', label);
      lab.htmlFor = id;
      if (HINTS[kind]) lab.append(el('small', ` — ${HINTS[kind]}`));
      const ta = el('textarea');
      ta.id = id;
      ta.name = key;
      ta.rows = kind === 'text' ? (key === 'history_of_present_illness' ? 4 : 2) : Math.max(2, ((s[key] || []).length || 1) + 1);
      ta.value = kind === 'meds'
        ? s.medications.map((m) => [m.name, m.dose, m.frequency].join(' | ')).join('\n')
        : kind === 'suggest' ? (s.suggested_medicines || []).map((m) => [m.name, m.use, m.dose, m.avoid].join(' | ')).join('\n')
        : kind === 'list' ? s[key].join('\n') : s[key];
      form.append(lab, ta);
    }
    const actions = el('div', undefined, 'form-actions');
    const save = el('button', 'Save & mark reviewed', 'primary');
    save.type = 'submit';
    const cancel = el('button', 'Cancel', 'ghost');
    cancel.type = 'button';
    cancel.onclick = () => { editing = false; renderNote(); };
    actions.append(save, cancel);
    form.append(actions);
    form.onsubmit = (e) => { e.preventDefault(); saveEdit(form); };
    els.summary.replaceChildren(form);
    els.summary.scrollTop = 0;
    form.querySelector('textarea').focus();
    updateButtons();
  }

  function readForm(form) {
    const out = { suggestion_note: current.summary?.suggestion_note || '' };
    for (const [key, , kind] of FIELDS) {
      const raw = form.elements[key].value;
      const lines = raw.split('\n').map((l) => l.trim()).filter(Boolean);
      if (kind === 'text') out[key] = raw.trim() || NOT_MENTIONED;
      else if (kind === 'list') out[key] = lines.filter((l) => l.toLowerCase() !== NOT_MENTIONED.toLowerCase() && l.toLowerCase() !== 'none noted');
      else if (kind === 'suggest') out[key] = lines.map((l) => {
        const [name, use, dose, avoid] = l.split('|').map((p) => p.trim());
        return { name, use: use || '', dose: dose || '', avoid: avoid || '' };
      }).filter((m) => m.name);
      else out[key] = lines.map((l) => {
        const [name, dose, frequency] = l.split('|').map((p) => p.trim());
        return { name, dose: dose || NOT_MENTIONED, frequency: frequency || NOT_MENTIONED };
      }).filter((m) => m.name);
    }
    return out;
  }

  async function putSummary(summary, reviewed) {
    const id = current.id;
    busy = true;
    updateButtons();
    try {
      const s = await api(`/api/sessions/${id}/summary`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ summary, reviewed }),
      });
      if (current.id === id) { current.summary = s.summary; current.reviewed = s.summary_reviewed; editing = false; }
      loadSessions();
      return true;
    } catch (e) { report(e); return false; } finally {
      busy = false;
      if (!editing) renderNote(); else updateButtons();
    }
  }

  async function saveEdit(form) {
    if (await putSummary(readForm(form), true)) toast('Note saved and marked as reviewed.', 'info', 3000);
  }

  els.edit.onclick = startEdit;
  els.approve.onclick = async () => {
    if (!confirm('Mark this note as reviewed? Confirm you have checked it against the transcript.')) return;
    if (await putSummary(current.summary, true)) toast('Note marked as reviewed.', 'info', 3000);
  };

  els.copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(noteToText(current.summary));
      toast('Note copied to the clipboard.', 'info', 2500);
    } catch { toast('Copying was blocked by the browser.'); }
  };

  els.exportBtn.onclick = () => { if (current.id) location.href = `/api/sessions/${current.id}/export.md`; };

  // The PDF is saved under the patient's name, so ask for it first.
  async function downloadPdf() {
    if (!current.id || !current.summary) return;
    await savePatient();
    if (!current.patient.name) {
      els.pName.focus();
      return toast("Add the patient's name first, so the PDF is saved under it.", 'info', 4000);
    }
    location.href = `/api/sessions/${current.id}/report.pdf`;
  }
  els.pdf.onclick = downloadPdf;
  els.record.onclick = () => (rec ? stop() : start());
  els.refresh.onclick = loadSessions;


  // ---------------------------------------------------------------- patient interview (3D assistant)
  const iv = { avatar: null, rec: null, lang: 'en', patient: null, running: false, listenTimer: null,
    answering: false, serverVoice: { en: true, hi: true }, playCtx: null, bubbles: new Map(), sessionId: null };
  const IV_STATES = { idle: 'Ready', speaking: 'Speaking…', listening: 'Listening…', thinking: 'Thinking…', report: 'Preparing report…' };

  function ivSetState(state) {
    els.ivState.textContent = IV_STATES[state] || state;
    els.ivState.className = `iv-state ${state}`;
    iv.avatar?.setState(state === 'report' ? 'thinking' : state);
  }

  // Give up on a 3D model that has not appeared after this long (a slow connection, or a stuck GPU) and
  // use the next, lighter fallback.
  const IV_AVATAR_TIMEOUT_MS = 25000;

  function ivWithTimeout(promise, ms, label) {
    let timer;
    const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`${label} timed out`)), ms); });
    return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
  }

  function ivShowPhotoFallback() {
    // Last resort with no WebGL at all: her photo (or the stethoscope if even that is missing).
    const photo = document.createElement('img');
    photo.src = '/static/model3d/photo.jpg';
    photo.alt = 'The assistant doctor';
    photo.className = 'iv-photo';
    photo.onerror = () => els.ivAvatar.replaceChildren(el('div', '🩺', 'iv-fallback'));
    els.ivAvatar.replaceChildren(photo);
    iv.avatar = { setState() {}, setLevel() {}, useSyntheticMouth() {}, word() {}, dispose() {} };
  }

  async function ivLoadAvatar() {
    if (iv.avatar) return;
    els.ivAvatar.replaceChildren(el('div', 'Loading the 3D doctor…', 'iv-loading'));
    // The clinic's doctor as a full 360° 3D model; else her photo as a living 3D portrait; else the
    // stylised 3D doctor; else a still photo.
    for (const mod of ['/static/model-avatar.js', '/static/portrait-avatar.js', '/static/avatar.js']) {
      try {
        const { createAvatar } = await import(mod);
        const pending = Promise.resolve(createAvatar(els.ivAvatar));
        const timedOut = { value: false };
        pending.then((a) => { if (timedOut.value && a) a.dispose?.(); }, () => {});
        let avatar;
        try { avatar = await ivWithTimeout(pending, IV_AVATAR_TIMEOUT_MS, mod); } catch (e) { timedOut.value = true; throw e; }
        els.ivAvatar.querySelector('.iv-loading')?.remove();
        iv.avatar = avatar;
        if (mod.includes('model-avatar')) {
          const hint = el('div', '⟲ Drag to turn her round', 'iv-hint');
          els.ivAvatar.append(hint);
          setTimeout(() => hint.classList.add('fade'), 4000);
        }
        return;
      } catch (e) {
        console.warn(`Avatar ${mod} unavailable`, e);
        els.ivAvatar.replaceChildren(el('div', 'Loading the 3D doctor…', 'iv-loading'));
      }
    }
    ivShowPhotoFallback();
  }

  function ivShowStep(step) {
    els.ivForm.hidden = step !== 'form';
    els.ivLive.hidden = step !== 'live';
    els.ivResult.hidden = step !== 'result';
  }

  // A chat bubble: the words (Hindi in English letters, or English) with the English meaning underneath.
  function ivBubble(who, text, id, translation = '') {
    const b = el('div', undefined, `bubble ${who}`);
    b.append(el('span', text, 'said'));
    if (translation) b.append(el('span', translation, 'translation'));
    if (id != null) iv.bubbles.set(id, b);
    els.ivChat.append(b);
    els.ivChat.scrollTop = els.ivChat.scrollHeight;
  }
  function ivBubbleUpdate(id, text) { const b = iv.bubbles.get(id); if (b) b.querySelector('.said').textContent = text; }

  async function openInterview() {
    if (rec) return toast('Stop the current recording first.', 'info');
    if (editing && !confirm('Discard your unsaved edits to the note?')) return;
    editing = false;
    els.ivForm.reset();
    els.ivError.textContent = '';
    els.ivChat.replaceChildren();
    iv.bubbles.clear();
    els.ivCaption.textContent = 'Hello! Enter the patient’s details to begin.';
    ivShowStep('form');
    els.interview.hidden = false;
    els.app.setAttribute('aria-hidden', 'true');
    ivVoicePicker();
    els.ivName.focus();
    // Do not hold the form back while the 3D model downloads.
    ivLoadAvatar().then(() => ivSetState('idle'));
  }

  function closeInterview() {
    if (iv.running && !confirm('End the interview? What the patient said so far is kept.')) return;
    if (iv.running) ivEnd();
    Voice.stop();
    els.interview.hidden = true;
    els.app.removeAttribute('aria-hidden');
    iv.avatar?.dispose();
    iv.avatar = null;
    els.ivAvatar.replaceChildren();
  }

  // ---- the assistant's voice: the browser's own voice, tuned in voice.js (a server voice only if configured)
  const Voice = window.MedScribeVoice;
  const SAMPLE = {
    hi: 'नमस्ते, मैं मेडस्क्राइब की असिस्टेंट हूँ। आपको क्या परेशानी हो रही है?',
    en: 'Hello, I am the MedScribe assistant. What is happening to you today?',
  };

  function speakWithBrowser(text, lang) {
    iv.avatar?.useSyntheticMouth();
    return Voice.speak(text, lang, { onWord: (n) => iv.avatar?.word?.(n) });
  }

  const ivLangValue = () => els.ivForm.elements.ivLang.value;

  async function ivVoicePicker() {
    const lang = ivLangValue();
    const list = await Voice.options(lang);
    els.ivVoice.replaceChildren();
    for (const v of list) {
      const o = el('option', `${v.name} (${v.lang})${v.recommended ? ' — recommended' : ''}${v.female ? '' : ' · may be male'}`);
      o.value = v.name;
      o.selected = v.selected;
      els.ivVoice.append(o);
    }
    if (!list.length) els.ivVoice.append(el('option', 'No voice for this language'));
    const st = Voice.settings(lang);
    els.ivRate.value = st.rate;
    els.ivPitch.value = st.pitch;
    const current = list.find((v) => v.selected);
    els.ivVoiceName.textContent = current ? `· ${current.name}` : '· none installed';
    els.ivVoiceTip.textContent = Voice.advice(list, lang);
  }

  els.ivVoice.onchange = () => { Voice.choose(ivLangValue(), { voice: els.ivVoice.value }); ivVoicePicker(); };
  els.ivRate.oninput = () => Voice.choose(ivLangValue(), { rate: Number(els.ivRate.value) });
  els.ivPitch.oninput = () => Voice.choose(ivLangValue(), { pitch: Number(els.ivPitch.value) });
  els.ivTest.onclick = async () => {
    const lang = ivLangValue();
    els.ivTest.disabled = true;
    iv.avatar?.setState('speaking');
    els.ivCaption.textContent = SAMPLE[lang];
    try { await speakWithBrowser(SAMPLE[lang], lang); } finally {
      iv.avatar?.setState('idle');
      els.ivTest.disabled = false;
    }
  };
  for (const r of els.ivForm.elements.ivLang) r.addEventListener('change', ivVoicePicker);

  async function speakWithServer(text, lang) {
    const res = await fetch('/api/tts', json({ text, language: lang }));
    if (!res.ok) throw new Error('server voice unavailable');
    const url = URL.createObjectURL(await res.blob());
    try {
      const audio = new Audio(url);
      iv.playCtx = iv.playCtx || new AudioContext();
      const src = iv.playCtx.createMediaElementSource(audio);
      const analyser = iv.playCtx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);
      analyser.connect(iv.playCtx.destination);
      const buf = new Uint8Array(analyser.fftSize);
      const lip = setInterval(() => {
        analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) sum += ((v - 128) / 128) ** 2;
        iv.avatar?.setLevel(Math.min(1, Math.sqrt(sum / buf.length) * 5));
      }, 50);
      await new Promise((resolve, reject) => { audio.onended = resolve; audio.onerror = reject; audio.play().catch(reject); });
      clearInterval(lip);
    } finally { URL.revokeObjectURL(url); }
  }

  // Speak one line. For Hindi the voice reads the Devanagari (so it sounds right) while the caption shows
  // the same words in English letters with the English meaning underneath.
  async function say(reply) {
    const shown = reply.question, spoken = reply.speak || reply.question;
    els.ivCaption.replaceChildren(el('span', shown, 'said'));
    if (reply.translation) els.ivCaption.append(el('span', reply.translation, 'translation'));
    if (iv.rec) iv.rec.muted = true;
    ivSetState('speaking');
    try {
      if (serverVoice && iv.serverVoice[iv.lang]) {
        try { await speakWithServer(spoken, iv.lang); return; } catch { iv.serverVoice[iv.lang] = false; }
      }
      await speakWithBrowser(spoken, iv.lang);
    } finally {
      ivSetState('idle');
      // A short tail so the end of the assistant's voice isn't picked up as the patient's answer.
      await new Promise((r) => setTimeout(r, 300));
      if (iv.rec) iv.rec.muted = false;
    }
  }

  // ---- the conversation loop
  const elapsed = () => (iv.rec ? (performance.now() - iv.rec.startedAt) / 1000 : 0);

  async function askNext() {
    if (!iv.running || !iv.rec) return;
    ivSetState('thinking');
    let reply;
    try {
      reply = await api(`/api/sessions/${iv.rec.sessionId}/interview`, json({ language: iv.lang, at: elapsed() }));
    } catch (e) {
      report(e);
      els.ivCaption.textContent = 'Sorry, I lost my connection. The doctor will continue from here.';
      return ivEnd();
    }
    if (!iv.running) return;
    ivBubble('assistant', reply.question, null, reply.translation);
    await say(reply);
    if (!iv.running) return;
    if (reply.done) return ivEnd(reply.urgent);
    listen();
  }

  function listen() {
    ivSetState('listening');
    els.ivDone.disabled = false;
    const startedAt = performance.now();
    let heardMs = 0, lastVoice = startedAt;
    clearInterval(iv.listenTimer);
    iv.listenTimer = setInterval(() => {
      const level = micLevel(iv.rec);
      els.ivLevel.style.width = `${Math.min(100, level * 160)}%`;
      const now = performance.now();
      if (level > 0.08) { heardMs += 100; lastVoice = now; }
      const quiet = now - lastVoice;
      // Answer over: speech followed by a 2.2 s pause; or nothing said for 15 s; or a 2-minute answer.
      if ((heardMs >= 500 && quiet > 2200) || (heardMs < 500 && now - startedAt > 15000) || now - startedAt > 120000) answered();
    }, 100);
  }

  async function answered() {
    if (iv.answering || !iv.running) return;
    iv.answering = true;
    clearInterval(iv.listenTimer);
    els.ivDone.disabled = true;
    els.ivLevel.style.width = '0';
    ivSetState('thinking');
    await flushSpeech(iv.rec);
    iv.answering = false;
    askNext();
  }

  function ivEnd(urgent = false) {
    if (!iv.running) return;
    iv.running = false;
    clearInterval(iv.listenTimer);
    els.ivDone.disabled = true;
    els.ivEnd.disabled = true;
    els.ivUrgent.hidden = !urgent;
    ivSetState('report');
    els.ivResultText.textContent = 'Saving the conversation…';
    ivShowStep('result');
    els.ivPdf.disabled = true;
    stop();
  }

  async function ivFinished(sessionId) {
    iv.rec = null;
    iv.sessionId = sessionId;
    if (!sessionId) {
      ivSetState('idle');
      els.ivResultText.textContent = 'No answer from the patient was recorded, so there is no report. Check the microphone and try again.';
      return;
    }
    els.ivResultText.textContent = 'Writing the report…';
    busy = true;
    try {
      await api(`/api/sessions/${sessionId}/summary`, { method: 'POST' });
      busy = false;
      await openSession(sessionId);
      loadSessions();
      els.ivResultText.textContent = `The report for ${iv.patient.name} is ready. Review it before use, then download the PDF.`;
      els.ivPdf.disabled = false;
    } catch (e) {
      report(e);
      els.ivResultText.textContent = 'The conversation was saved, but the report could not be written. Open it and press Generate summary.';
    } finally {
      busy = false;
      updateButtons();
      ivSetState('idle');
    }
  }

  els.ivForm.onsubmit = async (e) => {
    e.preventDefault();
    els.ivError.textContent = '';
    const name = els.ivName.value.trim();
    if (!name) { els.ivError.textContent = 'Enter the patient’s name.'; return els.ivName.focus(); }
    if (!els.ivConsent.checked) { els.ivError.textContent = 'The patient must agree to the recording first.'; return; }
    iv.patient = { name, age: els.ivAge.value.trim(), sex: els.ivSex.value, phone: els.ivPhone.value.trim() };
    iv.lang = els.ivForm.elements.ivLang.value;
    iv.running = true;
    els.ivEnd.disabled = false;
    // Unlock audio playback inside this click (browsers block sound that doesn't follow a user gesture).
    try { speechSynthesis?.getVoices(); iv.playCtx = iv.playCtx || new AudioContext(); await iv.playCtx.resume(); } catch {}
    const r = await start({ mode: 'interview', lang: iv.lang, onFinished: ivFinished });
    if (!r) { iv.running = false; els.ivError.textContent = 'Could not start the microphone.'; return; }
    iv.rec = r;
    try {
      const s = await api(`/api/sessions/${r.sessionId}`, json({ patient: iv.patient, title: 'Patient interview' }, 'PATCH'));
      current.patient = s.patient;
      current.title = s.title;
    } catch (err) { report(err); }
    ivShowStep('live');
    askNext();
  };

  els.ivDone.onclick = answered;
  els.ivEnd.onclick = () => { if (confirm('End the interview now and write the report from what was said?')) ivEnd(); };
  els.ivClose.onclick = closeInterview;
  els.ivPdf.onclick = () => { if (iv.sessionId) location.href = `/api/sessions/${iv.sessionId}/report.pdf`; };
  els.ivOpen.onclick = () => { const id = iv.sessionId; closeInterview(); if (id) openSession(id); };
  els.interviewBtn.onclick = openInterview;
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !els.interview.hidden) closeInterview(); });
  if ('speechSynthesis' in window) speechSynthesis.onvoiceschanged = () => speechSynthesis.getVoices();

  // ---------------------------------------------------------------- boot
  (async () => {
    checkHealth();
    clearSession();
    try { if (await initAuth()) await loadSessions(); } catch (e) { report(e); }
    els.accountDialog.addEventListener('close', () => { els.passwordForm.reset(); els.deleteForm.reset(); });
  })();
})();
