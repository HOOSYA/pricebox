# Мобильное приложение (Android; iOS — позже)

Нативная оболочка [Capacitor](https://capacitorjs.com) над сайтом магазина. Приложение открывает сайт
(`server.url` в `capacitor.config.json`), поэтому правки сайта приходят в приложение сразу, без новой сборки.
Новая сборка нужна только при изменении нативной части: плагинов, иконки, разрешений, адреса сайта.

Что даёт оболочка (связка с сайтом — `frontend/src/composables/native.ts`):
- иконка, заставка, строка состояния в цвет темы, экран «нет связи» (`www/offline.html`);
- кнопка «Назад» Android: закрывает шторку → назад по истории → сворачивает приложение;
- вибрация при сборке и действиях (плагин Haptics);
- выгрузки (Excel и т. п.) сохраняются через «Поделиться» (Filesystem + Share);
- ссылки `https://tsvetomania-opt.ru/...` открываются сразу в приложении (App Links,
  подтверждение — `frontend/public/.well-known/assetlinks.json`, отпечаток ключа подписи);
- вход через VK открывается внутри приложения, через Telegram/MAX — бот в приложении мессенджера.

## Сборка

```bash
./build-android.sh          # результат: dist/tsvetomania-opt-<версия>.apk и .aab
```

Нужен только Docker: JDK, Node и Android SDK живут в образе `flowerdash-android-build` (`docker/Dockerfile`),
кэш Gradle и SDK — в томах `flowerdash-gradle`, `flowerdash-android-sdk`. Номер версии (`versionCode`)
растёт автоматически (дата и час сборки), название версии — `version` из `package.json`.

## Ключ подписи — ВАЖНО

Ключ создаётся при первой сборке в `/root/.flowerdash-android/` (`release.jks` + `keystore.properties`)
и **никогда не кладётся в репозиторий**. Без него нельзя выпустить обновление уже установленного
приложения (и в RuStore/Google Play). Сделайте резервную копию папки в надёжное место.
При смене ключа обновите отпечаток в `assetlinks.json`.

## Выкладка APK на сайт

APK для установки напрямую лежит в томе медиа: `/media/uploads/app/android.apk`.
Кнопка «Скачать приложение для Android» в профиле (баннер установки) появляется, только если файл есть.

## Дальше

- нативные push-уведомления: нужен проект Firebase (`android/app/google-services.json`) и отправка с сервера;
- публикация: RuStore (`.aab`/`.apk`), Google Play (`.aab`);
- iOS: та же оболочка + сборка на macOS (облачная), «Войти через Apple», удаление аккаунта.
