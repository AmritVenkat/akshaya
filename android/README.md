# Amrit for Android

The phone app for Amrit. It talks to the Amrit daemon on your laptop over Tailscale, following
[docs/PHONE_APP.md](../docs/PHONE_APP.md). Built by Amrit.

## Build

Needs JDK 17 and the Android SDK (platform 35), here in `C:\android-dev`. In `cmd`, from
`android\`:

```bat
set JAVA_HOME=C:\android-dev\jdk17
set ANDROID_HOME=C:\android-dev\sdk
gradlew.bat assembleRelease
```

PowerShell: `$env:JAVA_HOME="C:\android-dev\jdk17"; $env:ANDROID_HOME="C:\android-dev\sdk"; .\gradlew.bat assembleRelease`

First time only: `gradle/wrapper/gradle-wrapper.jar` is not in the repo. With a Gradle 8.11.1
install, run `gradle wrapper --gradle-version 8.11.1` in `android\` (it also rewrites
`gradlew` and `gradlew.bat`).

`gradlew.bat assembleDebug` makes a debug APK that installs without any signing setup:
`app\build\outputs\apk\debug\app-debug.apk`.

## Signing the release APK

Once, from `android\`:

```bat
mkdir keystore
"%JAVA_HOME%\bin\keytool.exe" -genkeypair -v -keystore keystore\amrit.jks -alias amrit -keyalg RSA -keysize 4096 -validity 10000
```

keytool asks for a password. Then create `keystore\keystore.properties`:

```properties
storeFile=amrit.jks
storePassword=YOUR_PASSWORD
keyAlias=amrit
keyPassword=YOUR_PASSWORD
```

`keystore/` is gitignored. Back it up: an update must be signed with the same key. Without
`keystore.properties` the release APK comes out unsigned and the phone will not install it.

## Install

1. Copy `app\build\outputs\apk\release\app-release.apk` to the phone (USB or Drive).
2. Open it on the phone and allow "Install unknown apps" for the app you opened it with.
3. Turn on Tailscale on the phone and the laptop.
4. On the laptop run `amrit phone app`, then scan the QR code in the app.

## Notes

- All network traffic is Kotlin (`AmritBridge`). It only connects to literal IPv4 addresses in
  `100.64.0.0/10`, with no redirects and no proxy. The WebView only loads bundled files.
- The token is kept in EncryptedSharedPreferences. App backup is off.
- The QR scanner is Google's, so the phone needs Google Play services. Pasting the link works
  without it.
