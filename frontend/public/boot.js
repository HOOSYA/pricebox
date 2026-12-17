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
// Заставка: если приложение не запустилось за 8 секунд — подсказка и кнопка «Обновить» (вместо вечной загрузки)
setTimeout(function () {
  var b = document.getElementById('boot');
  if (!b) return;
  b.className = 'slow';
  var btn = b.querySelector('button');
  if (btn) btn.onclick = function () { location.reload(); };
}, 8000);
