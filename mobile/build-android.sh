#!/usr/bin/env bash
# Сборка Android-приложения в Docker. Результат — dist/*.apk (поставить напрямую) и dist/*.aab (для RuStore/Google Play).
# Ключ подписи лежит ВНЕ репозитория: $KEYDIR/release.jks и $KEYDIR/keystore.properties (создаётся при первом запуске).
# Потеря ключа = невозможность обновить приложение в магазинах: храните копию в надёжном месте.
set -euo pipefail
cd "$(dirname "$0")"
KEYDIR=${KEYDIR:-/root/.flowerdash-android}
IMAGE=flowerdash-android-build
VERSION_NAME=$(node -p "require('./package.json').version" 2>/dev/null || grep -m1 '"version"' package.json | sed 's/.*: "\(.*\)".*/\1/')
# Номер сборки = 27 000 000 + минуты с 01.01.2026: растёт с каждой сборкой, больше первых сборок (26121901), влезает в int
VERSION_CODE=${VERSION_CODE:-$(( 27000000 + ($(date +%s) - 1767225600) / 60 ))}

docker build -q -t $IMAGE docker >/dev/null
mkdir -p "$KEYDIR" dist
if [ ! -f "$KEYDIR/release.jks" ]; then
  echo "Создаю ключ подписи в $KEYDIR (сделайте его резервную копию!)"
  PASS=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
  docker run --rm -v "$KEYDIR":/k $IMAGE keytool -genkeypair -v -keystore /k/release.jks -alias release -keyalg RSA -keysize 4096 \
    -validity 36500 -storepass "$PASS" -keypass "$PASS" -dname "CN=Tsvetomania Opt, C=RU" >/dev/null 2>&1
  printf 'storeFile=/k/release.jks\nstorePassword=%s\nkeyAlias=release\nkeyPassword=%s\n' "$PASS" "$PASS" > "$KEYDIR/keystore.properties"
  chmod 600 "$KEYDIR"/*
fi

docker run --rm -v "$PWD":/m -v "$KEYDIR":/k:ro -v flowerdash-gradle:/root/.gradle -v flowerdash-android-sdk:/opt/android-sdk \
  -e VERSION_NAME="$VERSION_NAME" -e VERSION_CODE="$VERSION_CODE" -e KEYSTORE_PROPS=/k/keystore.properties $IMAGE bash -c '
  set -e
  npm ci --no-audit --no-fund --loglevel=error
  npx cap sync android >/dev/null
  cd android && ./gradlew -q --no-daemon assembleRelease bundleRelease
'
cp android/app/build/outputs/apk/release/app-release.apk "dist/tsvetomania-opt-$VERSION_NAME.apk"
cp android/app/build/outputs/bundle/release/app-release.aab "dist/tsvetomania-opt-$VERSION_NAME.aab"
ls -la dist
