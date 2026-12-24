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

## Control deck (1.1)

The **Deck** tab sends the fixed actions of the `deck` method (media, volume, lock, screen off,
focus, open window; sleep needs a 1 s hold). Settings is under More. Three
full-screen modes, left with **Exit** or Back:

- **Slides**: Prev / Next halves. Volume up is next, volume down is previous.
- **Side display**: clock, the next or running event, today's events, the Claude Code panel
  (buzzes once when a session needs your OK), cards, CPU / RAM / battery. Tap for Exit and the
  landscape lock. The screen stays awake. Home shows a small Claude Code card too.
- **Screen**: the laptop's screen, about 1 frame a second, pinch or double tap to zoom. Since 1.4,
  **Turn on screen view** (here or on the Deck row) asks for your fingerprint, face or phone PIN /
  pattern, then keeps it on for 30 minutes; **Turn off** ends it at once. The phone needs a screen
  lock. `amrit deck screen on` on the laptop still works.

## Skills (1.5)

Tabs are now Home, Chat, Skills, Inbox and More (Deck, Recipes and jobs, Settings). Deck is also
one tap away from the button on Home. **Skills** is the learning tracker of
[docs/SKILLS.md](../docs/SKILLS.md): streak, 26-week heatmap, charts, +15 / +30 / custom logging
and a details sheet with milestones and links. Offline it shows the last saved list with every
action disabled; nothing is queued. Home has a small Learning card.

## Offline (1.2)

The app keeps the last answer of each screen (Home, today's brief, cards, recipes, jobs, the
side display) and the last 40 chat messages in the WebView's local storage, under
`amrit.cache.v1.*`. When the laptop cannot be reached it shows them under an "Offline" banner and
retries after 3, 6, 12 and 24 seconds, then every minute, and at once when the app comes back or
Android has a network again. Anything that needs the laptop is disabled meanwhile. Nothing is
queued, so an approval is never sent later. Unpairing erases the cache. It is not encrypted by
the app (it sits in the app's private storage, and app backup is off).

## Notes

- All network traffic is Kotlin (`AmritBridge`). It only connects to literal IPv4 addresses in
  `100.64.0.0/10`, with no redirects and no proxy. The WebView only loads bundled files.
- The token is kept in EncryptedSharedPreferences. App backup is off.
- The QR scanner is Google's, so the phone needs Google Play services. Pasting the link works
  without it.
