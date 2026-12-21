# Laya review (Android)

Grade Laya's agent-rack marks from your phone. One screen, and ONE conversation on it at a time, as on the rack's web
review page: its title, your first message, then its turns under the prompt each one answered. Swipe left or right
(or ◀ ▶) for the next or the previous conversation; scrolling up and down never leaves the one you are reading. A
light says whether the Mac answers, and one bar of grades acts on the turn you are reading (DONE, READ, RUNNING,
NEEDS YOU, SKIP; UNDO takes the last one back). Every grade is a tap. The app first tries `127.0.0.1:7683`,
which adb forwards to the Mac's `phone-link` listener. If that connection fails, the app can reach the same
listener over HTTPS through the [experimental tailnet door](../plugins/phone-link/README.md#the-tailnet-door-experimental-off).
This fallback is off by default.

Package `world.voidcraft.tldrack`. The link `tldrack://review` opens it; the bridge's daily push uses it.

## Two limits

- **The link needs a debug build.** The Mac pushes the link's token into the app's private storage with
  `adb shell run-as`, and Android refuses `run-as` on a release build. Install with `./gradlew installDebug`.
- **The first link needs the cable.** The Mac writes the token to a phone on USB only, because the name a phone
  goes by over Wi-Fi can be copied by another device on the network. After that one plug-in the app works unplugged
  (below).

The why of both, and the whole contract between the app and the Mac:
[`plugins/phone-link/README.md`](../plugins/phone-link/README.md).

## Build and install

You need JDK 21 (Temurin) and the Android SDK (platform 37.1, which the build fetches itself once the SDK's
licenses are accepted). Point Gradle at them, then, with the phone on USB and USB debugging on:

```bash
export JAVA_HOME=/Library/Java/JavaVirtualMachines/temurin-21.jdk/Contents/Home
export ANDROID_HOME=~/Library/Android/sdk        # or write sdk.dir=… into local.properties (never committed)
./gradlew installDebug
```

`./gradlew assembleDebug` builds the APK without a phone: `app/build/outputs/apk/debug/app-debug.apk`.

## Link

1. Check that **phone-link** is loaded in Settings → PLUGINS. It loads by default. Its keeper finds the phone over adb, arms
   `adb reverse tcp:7683 tcp:7683`, and pushes the token.
2. Open the app. The light turns mint and reads LINKED, then the list arrives.

Amber means it is not linked, and the screen names the fix: UNLINKED (turn Wireless debugging on, or plug in),
BRIDGE DOWN (start the bridge), or REFUSED (the bridge said no, and why). It asks again by itself every few
seconds, so the list arrives as soon as the link does.

## Unplugged

Pair Wireless debugging with the Mac once (`adb pair`) and add its Quick Settings tile. From then on: tile on, open
the app. Android may switch Wireless debugging off when the phone leaves your Wi-Fi, so check the tile first. The
steps, and what the Mac does to link quickly: [`plugins/phone-link/README.md` § Wireless debugging](../plugins/phone-link/README.md#wireless-debugging-the-phone-unplugged).

## Layout

| Path | Holds |
|---|---|
| `app/src/main/java/world/voidcraft/tldrack/MainActivity.kt` | The one activity: the screen, and the `tldrack://review` link |
| `…/laya/LayaScreen.kt` | The screen. Its rules live in `LayaRules.kt`, its fetches in `LayaViewModel.kt` |
| `…/laya/LayaRules.kt` | Pure rules (no Android), ported from the web page's `ui/src/laya-review/` |
| `…/laya/LayaThreads.kt` | Which turns are one conversation, and the pager over them: a port of `thread-model.ts` |
| `…/laya/LayaClient.kt`, `PhoneLinkProof.kt` | The calls, each one signed by the phone-link handshake |
| `…/ui/Theme.kt` | The palette and the few shared controls |
| `app/src/main/res/xml/` | Cleartext to `127.0.0.1` only; no backup of the token |

## Tests

```bash
./gradlew :app:testDebugUnitTest
```

JVM unit tests of the rules, the client against a fake link, and the handshake's test vector, which the Python
side checks too (`plugins/phone-link/tests/test_proof.py`).
