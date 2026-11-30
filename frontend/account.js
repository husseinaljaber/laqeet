/* One Laqeet account on the website too: sign in with the same email as the app, and the saved jobs and
   applications follow the person between the site and the app. Without signing in nothing changes: the tracker
   stays on this browser only. Talks to the same /api/v1 the app uses. */
(function () {
  'use strict';
  const AUTH_KEY = 'laqeet.auth';
  const SYNCED_KEY = 'laqeet.synced'; // ids the server had at the last sync: one missing later was removed elsewhere
  const read = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch (_) { return null; } };
  const write = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, JSON.stringify(v)); } catch (_) {} };

  let auth = read(AUTH_KEY); // {access, refresh, user}
  const listeners = [];
  const emit = () => listeners.forEach((fn) => { try { fn(auth && auth.user); } catch (_) {} });

  // ---------------------------------------------------------------- API with one refresh on an expired token
  async function call(method, path, body, authed) {
    const send = () => fetch(path, {
      method,
      headers: Object.assign({ 'Content-Type': 'application/json', 'X-Device': 'web' },
        authed && auth ? { Authorization: 'Bearer ' + auth.access } : {}),
      body: body == null ? undefined : JSON.stringify(body)
    });
    let r = await send();
    if (r.status === 401 && authed && auth && auth.refresh) {
      const rr = await fetch('/api/v1/auth/refresh', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Device': 'web' },
        body: JSON.stringify({ refresh_token: auth.refresh })
      });
      if (rr.ok) { keep(await rr.json()); r = await send(); }
      else { drop(); throw new Error('انتهت الجلسة، سجّل دخول من جديد'); }
    }
    let data = null;
    try { data = await r.json(); } catch (_) {}
    if (!r.ok) throw new Error((data && data.detail) || 'صار خطأ، جرّب كمان مرة');
    return data;
  }

  function keep(session) {
    auth = { access: session.access_token, refresh: session.refresh_token, user: session.user };
    write(AUTH_KEY, auth);
    emit();
  }
  function setUser(user) {
    if (!auth) return;
    auth.user = user;
    write(AUTH_KEY, auth);
    emit();
  }
  function drop() {
    auth = null;
    write(AUTH_KEY, null);
    write(SYNCED_KEY, null);
    emit();
  }

  // ---------------------------------------------------------------- tracker sync (site ⇄ server ⇄ app)
  const time = (s) => { const t = Date.parse(s || ''); return isNaN(t) ? 0 : t; };

  /** Merge the server's saved jobs into `map` (the site's tracker) and send up what only this browser has.
      Returns true when `map` changed. */
  async function sync(map) {
    if (!auth) return false;
    const data = await call('GET', '/api/v1/me/jobs', null, true);
    const server = new Map((data.items || []).map((i) => [String(i.job_id), i]));
    const synced = new Set(read(SYNCED_KEY) || []);
    let changed = false;
    for (const [id, it] of server) {
      if (!it.job) continue; // the ad was removed: keep whatever this browser shows
      const local = map[id];
      if (!local || time(local.updatedAt) < time(it.updated_at)) {
        map[id] = {
          job: it.job, stage: it.stage, note: it.note != null ? it.note : ((local && local.note) || ''),
          appliedAt: (local && local.appliedAt) || (it.stage === 'saved' ? null : it.updated_at),
          updatedAt: it.updated_at
        };
        changed = true;
      } else if (time(local.updatedAt) > time(it.updated_at) && (local.stage !== it.stage || (local.note || '') !== (it.note || ''))) {
        await put(id, local.stage, local.note).catch(() => {});
      }
    }
    for (const id of Object.keys(map)) {
      if (server.has(id)) continue;
      if (synced.has(id)) { delete map[id]; changed = true; } // removed in the app or on another browser
      else await put(id, map[id].stage, map[id].note).catch(() => {});
    }
    write(SYNCED_KEY, Object.keys(map));
    return changed;
  }

  function put(id, stage, note) {
    return call('PUT', '/api/v1/me/jobs/' + encodeURIComponent(id), { stage, note: note || '' }, true);
  }

  function markSynced(id, present) {
    const s = new Set(read(SYNCED_KEY) || []);
    present ? s.add(String(id)) : s.delete(String(id));
    write(SYNCED_KEY, [...s]);
  }

  /** The site changed one job's stage: tell the server (quietly; the next sync repairs a failure). */
  function pushStage(id, stage, note) {
    if (!auth) return;
    put(id, stage, note).then(() => markSynced(id, true)).catch(() => {});
  }
  function removeJob(id) {
    if (!auth) return;
    call('DELETE', '/api/v1/me/jobs/' + encodeURIComponent(id), null, true).then(() => markSynced(id, false)).catch(() => {});
  }

  // ---------------------------------------------------------------- the dialog
  const VIEWS = {
    login: `
      <h2>سجّل دخول</h2>
      <p class="drawer-desc">نفس حسابك بالتطبيق. محفوظاتك وتقديماتك بتصير نفسها هون وبالتطبيق.</p>
      <form data-form="login" class="drawer-fields">
        <label>الإيميل<input name="email" type="email" autocomplete="email" dir="ltr" required></label>
        <label>كلمة السر<input name="password" type="password" autocomplete="current-password" required></label>
        <p class="acc-error" role="alert" hidden></p>
        <button class="btn primary" type="submit">دخول</button>
      </form>
      <div class="acc-links">
        <button type="button" class="link-btn" data-go="register">ما عندك حساب؟ اعمل حساب مجاني</button>
        <button type="button" class="link-btn" data-go="forgot">نسيت كلمة السر</button>
      </div>`,
    register: `
      <h2>اعمل حساب مجاني</h2>
      <p class="drawer-desc">حساب واحد للموقع والتطبيق. منبعتلك رمز عالإيميل لنتأكد إنو إلك.</p>
      <form data-form="register" class="drawer-fields">
        <label>الاسم<input name="first_name" autocomplete="given-name" required maxlength="40"></label>
        <label>الكنية<input name="last_name" autocomplete="family-name" required maxlength="40"></label>
        <label>الجنس
          <select name="gender" required><option value="">اختار</option><option value="male">شب</option><option value="female">صبية</option></select>
        </label>
        <label>الإيميل<input name="email" type="email" autocomplete="email" dir="ltr" required></label>
        <label>كلمة السر (٨ حروف عالأقل)<input name="password" type="password" autocomplete="new-password" minlength="8" required></label>
        <label class="acc-check"><input name="accepted_terms" type="checkbox" required> موافق على <a href="terms.html" target="_blank">الشروط</a> و<a href="privacy.html" target="_blank">سياسة الخصوصية</a></label>
        <p class="acc-error" role="alert" hidden></p>
        <button class="btn primary" type="submit">اعمل الحساب</button>
      </form>
      <div class="acc-links"><button type="button" class="link-btn" data-go="login">عندك حساب؟ سجّل دخول</button></div>`,
    verify: `
      <h2>أكّد إيميلك</h2>
      <p class="drawer-desc">بعتنالك رمز من ٦ أرقام على <b data-slot="email" dir="ltr"></b>. شوف كمان بالـ Spam.</p>
      <form data-form="verify" class="drawer-fields">
        <label>الرمز<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" dir="ltr" required></label>
        <p class="acc-error" role="alert" hidden></p>
        <button class="btn primary" type="submit">تأكيد</button>
      </form>
      <div class="acc-links"><button type="button" class="link-btn" data-act="resend">ابعتلي رمز جديد</button></div>`,
    forgot: `
      <h2>نسيت كلمة السر</h2>
      <form data-form="forgot" class="drawer-fields">
        <label>الإيميل<input name="email" type="email" autocomplete="email" dir="ltr" required></label>
        <p class="acc-error" role="alert" hidden></p>
        <button class="btn primary" type="submit">ابعتلي رمز</button>
      </form>
      <div class="acc-links"><button type="button" class="link-btn" data-go="login">رجوع للدخول</button></div>`,
    reset: `
      <h2>كلمة سر جديدة</h2>
      <p class="drawer-desc">إذا الإيميل مسجّل عنا، وصلك رمز خلال دقيقة.</p>
      <form data-form="reset" class="drawer-fields">
        <label>الرمز<input name="code" inputmode="numeric" maxlength="6" dir="ltr" required></label>
        <label>كلمة السر الجديدة<input name="new_password" type="password" autocomplete="new-password" minlength="8" required></label>
        <p class="acc-error" role="alert" hidden></p>
        <button class="btn primary" type="submit">احفظ وادخل</button>
      </form>`,
    me: `
      <h2>حسابي</h2>
      <p class="drawer-desc"><b data-slot="name"></b><br><span data-slot="email" dir="ltr"></span></p>
      <p class="drawer-desc">محفوظاتك وتقديماتك متزامنة مع التطبيق. التنبيهات وتعديل ملفك من التطبيق.</p>
      <div class="drawer-actions">
        <a class="btn primary" href="/app/">افتح التطبيق</a>
        <button type="button" class="btn ghost" data-act="logout">تسجيل خروج</button>
      </div>`
  };

  let dlg = null;
  let pendingEmail = '';

  function ensureDialog() {
    if (dlg) return dlg;
    dlg = document.createElement('dialog');
    dlg.id = 'accountDialog';
    dlg.setAttribute('aria-label', 'حسابي');
    dlg.innerHTML = '<div class="drawer-body"><div class="drawer-header"><span></span><button class="close" type="button" aria-label="إغلاق">×</button></div><div data-view></div></div>';
    dlg.querySelector('.close').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener('submit', onSubmit);
    dlg.addEventListener('click', onClick);
    document.body.append(dlg);
    return dlg;
  }

  function show(view) {
    const box = ensureDialog().querySelector('[data-view]');
    box.innerHTML = VIEWS[view];
    const u = auth && auth.user;
    box.querySelectorAll('[data-slot=email]').forEach((n) => { n.textContent = (u && u.email) || pendingEmail; });
    box.querySelectorAll('[data-slot=name]').forEach((n) => { n.textContent = u ? `${u.first_name} ${u.last_name}` : ''; });
    if (pendingEmail) box.querySelectorAll('input[name=email]').forEach((n) => { n.value = pendingEmail; });
    if (!dlg.open) dlg.showModal();
    const first = box.querySelector('input:not([type=checkbox])');
    if (first && !first.value) first.focus();
  }

  function open() { show(!auth ? 'login' : auth.user && !auth.user.email_verified ? 'verify' : 'me'); }

  function fail(form, err) {
    const p = form.querySelector('.acc-error');
    p.textContent = err.message || String(err);
    p.hidden = false;
  }

  async function onSubmit(e) {
    const form = e.target.closest('form[data-form]');
    if (!form) return;
    e.preventDefault();
    const f = Object.fromEntries(new FormData(form));
    const btn = form.querySelector('button[type=submit]');
    btn.disabled = true;
    form.querySelector('.acc-error').hidden = true;
    try {
      switch (form.dataset.form) {
        case 'login':
          keep(await call('POST', '/api/v1/auth/login', { email: f.email, password: f.password }));
          return afterSignIn();
        case 'register':
          pendingEmail = f.email;
          keep(await call('POST', '/api/v1/auth/register', {
            first_name: f.first_name, last_name: f.last_name, gender: f.gender, email: f.email, password: f.password,
            accepted_terms: !!f.accepted_terms, source: 'web'
          }));
          return afterSignIn();
        case 'verify':
          setUser(await call('POST', '/api/v1/auth/verify-email', { code: String(f.code).trim() }, true));
          toast('تأكّد إيميلك ✓');
          return show('me');
        case 'forgot':
          pendingEmail = f.email;
          await call('POST', '/api/v1/auth/forgot-password', { email: f.email });
          return show('reset');
        case 'reset':
          keep(await call('POST', '/api/v1/auth/reset-password', { email: pendingEmail, code: String(f.code).trim(), new_password: f.new_password }));
          return afterSignIn();
      }
    } catch (err) {
      fail(form, err);
    } finally {
      btn.disabled = false;
    }
  }

  function afterSignIn() {
    if (auth.user && !auth.user.email_verified) return show('verify');
    toast('أهلين ' + auth.user.first_name + ' ✓ محفوظاتك صارت متزامنة مع التطبيق');
    dlg.close();
  }

  async function onClick(e) {
    const go = e.target.closest('[data-go]');
    if (go) return show(go.dataset.go);
    const act = e.target.closest('[data-act]');
    if (!act) return;
    if (act.dataset.act === 'logout') {
      const refresh = auth && auth.refresh;
      drop();
      if (refresh) call('POST', '/api/v1/auth/logout', { refresh_token: refresh }).catch(() => {});
      dlg.close();
      toast('طلعت من حسابك. محفوظاتك بقيت على هالمتصفح.');
    } else if (act.dataset.act === 'resend') {
      try { await call('POST', '/api/v1/auth/resend-verification', null, true); toast('بعتنا رمز جديد'); }
      catch (err) { toast(err.message); }
    }
  }

  function toast(msg) {
    const t = document.getElementById('toast');
    if (!t) return;
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 3200);
  }

  // ---------------------------------------------------------------- nav button
  function renderButton() {
    const btn = document.getElementById('navAccountBtn');
    if (!btn) return;
    const u = auth && auth.user;
    btn.querySelector('.acc-lbl').textContent = u ? u.first_name : 'دخول';
    btn.title = u ? 'حسابي' : 'سجّل دخول بنفس حساب التطبيق';
  }

  function init() {
    const btn = document.getElementById('navAccountBtn');
    if (btn) btn.addEventListener('click', open);
    renderButton();
    if (auth) call('GET', '/api/v1/me', null, true).then(setUser).catch(() => {});
  }
  listeners.push(renderButton);

  window.LaqeetAccount = {
    get user() { return auth && auth.user; },
    onChange(fn) { listeners.push(fn); },
    sync, pushStage, removeJob, open
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
