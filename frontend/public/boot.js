// Ранний запуск до приложения (отдельным файлом — политика безопасности запрещает встроенные скрипты).
// Тема — без мигания при загрузке.
(function () {
  var t = localStorage.getItem('theme');
  var dark = t ? t === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
  if (dark) document.documentElement.classList.add('dark');
})();
// Мини-приложение MAX: параметры запуска приходят в адресе после # (WebAppData=…). Библиотеку MAX Bridge
// (window.WebApp) подключаем только внутри MAX — синхронно, до старта приложения и до смены адреса роутером.
if (location.hash.indexOf('WebAppData=') !== -1) document.write('<script src="https://st.max.ru/js/max-web-app.js"><\/script>');
