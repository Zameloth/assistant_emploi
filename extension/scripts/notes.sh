#!/usr/bin/env bash
# Notes de release : les commits qui touchent l'extension depuis le tag précédent.
# Usage : scripts/notes.sh extension-v<version>
set -euo pipefail

tag=$1
cd "$(git rev-parse --show-toplevel)"
precedent=$(git describe --tags --abbrev=0 --match 'extension-v*' "$tag^" 2>/dev/null || true)

# Les scripts DOM de l'app sont embarqués dans l'extension. Les commits qui ne font que monter
# la version (« Extension 0.3.0 : … ») n'apprennent rien.
commits=$(git log --no-merges --format='- %s' "${precedent:+$precedent..}$tag" -- \
  extension 'src/assistant_emploi/navigateur/*.js' |
  sed -E '/^- Extension [0-9]+\.[0-9]+\.[0-9]+( |$)/d; s/^- Extension : /- /')

[[ -n $commits ]] || commits="Aucun changement dans l'extension."
echo "$commits"
