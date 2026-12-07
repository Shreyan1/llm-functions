#!/bin/sh
# Type-check every TypeScript file in the project.
# Node runs .ts files by stripping the types without checking them, so this is
# the step that proves the types are right.
#   sh tools/typecheck_ts.sh                 all files
#   sh tools/typecheck_ts.sh 02-context/compact    one directory
set -e
cd "$(dirname "$0")/.."
mkdir -p .build/ts
if [ ! -d .build/ts/node_modules/typescript ]; then
  (cd .build/ts && npm install --silent --no-audit --no-fund --prefix . typescript@5 @types/node@24)
fi
if [ "$#" -gt 0 ]; then
  files=$(find "$@" -name '*.ts' -not -path '*/node_modules/*')
else
  files=$(find [0-9]* -name '*.ts' -not -path '*/node_modules/*')
fi
[ -n "$files" ] || { echo "no .ts files"; exit 0; }
# shellcheck disable=SC2086
.build/ts/node_modules/.bin/tsc --noEmit --strict --noImplicitReturns --noFallthroughCasesInSwitch \
  --noUnusedLocals --noUnusedParameters --target es2023 --lib es2023,dom \
  --module esnext --moduleResolution bundler --allowImportingTsExtensions \
  --erasableSyntaxOnly --skipLibCheck --types node --typeRoots .build/ts/node_modules/@types \
  $files
echo "typescript: types ok ($(echo "$files" | wc -l | tr -d ' ') files)"
