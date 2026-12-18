#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
tools="$sdk/build-tools/36.0.0"
jar="$sdk/platforms/android-36/android.jar"
mkdir -p .build
work=$(mktemp -d .build/compile.XXXXXXXX)
mkdir "$work/classes"
"$tools/aapt2" compile --dir res -o "$work/res.zip"
"$tools/aapt2" link -I "$jar" --manifest AndroidManifest.xml -o "$work/base.apk" "$work/res.zip"
javac --release 11 -encoding UTF-8 -cp "$jar" -d "$work/classes" src/*.java
"$tools/d8" --min-api 31 --lib "$jar" --output "$work" "$work"/classes/local/flowtype/mobile/*.class
(cd "$work"; zip -q base.apk classes.dex)
"$tools/zipalign" -f 4 "$work/base.apk" .build/FlowType-unsigned.apk
"$tools/aapt" dump badging .build/FlowType-unsigned.apk | sed -n '1,8p'
