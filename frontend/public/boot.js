// Ранний запуск до приложения (отдельным файлом — политика безопасности запрещает встроенные скрипты).
// Тема — без мигания при загрузке.
(function () {
  var t = localStorage.getItem('theme');
  var dark = t ? t === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  if (dark) document.documentElement.classList.add('dark');
  // Приложение на экране «Домой»: без случайного приближения щипком — иначе нижнее меню «уплывает» вместе с экраном
  var standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  var vp = document.querySelector('meta[name=viewport]');
  if (standalone && vp) vp.setAttribute('content', vp.getAttribute('content') + ', maximum-scale=1');
})();
// Мини-приложение MAX: параметры запуска приходят в адресе после # (WebAppData=…). Библиотеку MAX Bridge
// (window.WebApp) подключаем только внутри MAX — синхронно, до старта приложения и до смены адреса роутером.
if (location.hash.indexOf('WebAppData=') !== -1) document.write('<script src="https://st.max.ru/js/max-web-app.js"><\/script>');
// Мелкие запасные функции для старых WebView (Chrome < 85, Safari < 14): без них падают отдельные экраны
(function () {
  if (typeof globalThis === 'undefined') window.globalThis = window;
  if (!Object.fromEntries) Object.fromEntries = function (it) {
    var o = {}; Array.from(it, function (p) { o[p[0]] = p[1]; }); return o;
  };
  if (!String.prototype.replaceAll) String.prototype.replaceAll = function (a, b) {
    return typeof a === 'string' ? this.split(a).join(b) : this.replace(a, b);
  };
  if (!Array.prototype.at) Object.defineProperty(Array.prototype, 'at', { configurable: true, writable: true, value: function (i) {
    i = Math.trunc(i) || 0; if (i < 0) i += this.length; return this[i];
  } });
  if (window.Promise && !Promise.allSettled) Promise.allSettled = function (ps) {
    return Promise.all(Array.from(ps, function (p) {
      return Promise.resolve(p).then(function (v) { return { status: 'fulfilled', value: v }; },
        function (e) { return { status: 'rejected', reason: e }; });
    }));
  };
  if (!window.queueMicrotask) window.queueMicrotask = function (f) { Promise.resolve().then(f); };
})();

// Заставка и запасной экран. Vue при запуске заменяет содержимое #app; приложение сообщает о готовности
// через __bootReady(). Не готово за 8 с — подсказка и «Обновить»; ошибка запуска — «Перезагрузить» вместо белого экрана.
(function () {
  var ready = false, failed = false;
  function box() {
    var b = document.getElementById('boot');
    if (!b) {  // Vue уже убрал заставку из #app — показываем поверх
      b = document.createElement('div');
      b.id = 'boot';
      b.innerHTML = '<img src="/api/public/icon/192.png" alt="" /><i></i><p></p><button type="button"></button>';
      document.body.appendChild(b);
    }
    return b;
  }
  // Полная перезагрузка: старый кэш файлов приложения удаляем (service worker сам скачает свежие)
  function hardReload() {
    var done = function () { location.reload(); };
    try {
      if (!window.caches) return done();
      caches.keys().then(function (ks) {
        return Promise.all(ks.filter(function (k) { return k.indexOf('precache') !== -1; }).map(function (k) { return caches['delete'](k); }));
      }).then(done, done);
      setTimeout(done, 3000);
    } catch (e) { done(); }
  }
  // fail — ошибка (без крутилки); hard — перезагрузка с очисткой кэша файлов приложения
  function show(text, btn, fail, hard) {
    if (ready) return;
    var b = box();
    b.className = fail ? 'slow fail' : 'slow';
    var p = b.querySelector('p'), k = b.querySelector('button');
    if (p) p.textContent = text;
    if (k) { k.textContent = btn; k.onclick = hard ? hardReload : function () { location.reload(); }; }
  }
  window.__bootReady = function () {
    ready = true;
    var b = document.getElementById('boot');
    if (b && b.parentNode && b.parentNode.id !== 'app') b.parentNode.removeChild(b);
  };
  window.__bootFail = function (text) {
    if (ready) return;
    show(text || 'Не удалось запустить приложение.', 'Перезагрузить', true, true);
  };
  // Совсем старый браузер без модулей — приложение не запустится, перезагрузка не поможет
  var modules = 'noModule' in document.createElement('script');
  var old = 'Браузер устарел — обновите его (на Android — «Android System WebView» и Chrome в Google Play).';
  if (!modules) setTimeout(function () { show(old, 'Перезагрузить', true); }, 300);

  // Ошибки до запуска: синтаксис (старый WebView) или не загрузился файл приложения (вышла новая версия)
  window.addEventListener('error', function (e) {
    if (ready) return;
    var t = e.target;
    if (t && t !== window && (t.tagName === 'SCRIPT' || t.tagName === 'LINK')) {
      var src = t.src || t.href || '';
      if (src.indexOf(location.origin + '/assets/') !== 0 && src.indexOf('/src/') === -1) return;
      // index.html от прошлой версии ссылается на удалённые файлы — один раз перезагружаемся
      var last = +sessionStorage.getItem('boot_reload') || 0;
      if (navigator.onLine !== false && Date.now() - last > 30000) {
        sessionStorage.setItem('boot_reload', String(Date.now()));
        return hardReload();
      }
      return show('Не удалось загрузить приложение. Проверьте интернет и перезагрузите.', 'Перезагрузить', true, true);
    }
    var f = e.filename || '';
    if (f && f.indexOf(location.origin) !== 0) return;  // ошибки библиотек Telegram/MAX не наши
    if (e.error && e.error.name === 'SyntaxError') return show(old, 'Перезагрузить', true);
    failed = true;  // ошибка в коде до запуска — если приложение так и не поднимется, покажем «Перезагрузить»
  }, true);

  setTimeout(function () {
    if (failed) window.__bootFail();
    else show('Связь медленная — загружаем…', 'Обновить', false);
  }, 8000);
  // Совсем долго (30 с) — вероятно, запуск сломан, а не медленная связь
  setTimeout(function () { show('Приложение долго не запускается. Попробуйте перезагрузить.', 'Перезагрузить', true); }, 30000);
})();
