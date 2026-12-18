#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
py="$HOME/Library/Application Support/FlowType/venv/bin/python"
"$py" -B -m unittest discover -v -s Tests -p 'test_*.py'
swift run --package-path Shared CoreChecks
mkdir -p .build
options=(-warnings-as-errors -swift-version 5 -target arm64-apple-macosx15.0)
swiftc "${options[@]}" -typecheck Shared/Sources/FlowTypeCore/*.swift App/*.swift
for suite in Audio Context Input Sounds HUD Library TermList; do
    case "$suite" in
      Context) files=(Shared/Sources/FlowTypeCore/*.swift App/Context.swift) ;;
      Library) files=(App/LibraryStore.swift) ;;
      Input) files=(Shared/Sources/FlowTypeCore/*.swift App/Hotkeys.swift App/Service.swift App/Settings.swift) ;;
      *) files=("App/$suite.swift") ;;
    esac
    swiftc "${options[@]}" -O App/Localization.swift "${files[@]}" "Tests/${suite}Tests.swift" -o ".build/${suite}Tests"
    ".build/${suite}Tests"
done
swiftc "${options[@]}" -D FLOWTYPE_PREVIEW Shared/Sources/FlowTypeCore/Writing.swift App/{WritingTools,Audio,Collections,Hub,LibraryStore,Localization,Options,Overview,Settings,TermList}.swift \
    Tests/HubTests.swift -o .build/HubTests
.build/HubTests
