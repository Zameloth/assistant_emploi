#!/usr/bin/env bash
# Publie une version de l'extension : vérifications, montée de version, commit, tag, push.
# Le tag déclenche la signature et la release (.github/workflows/extension.yml).
# Usage, à la racine du dépôt : make release-extension VERSION=0.4.0
set -euo pipefail

erreur() {
  echo "Release annulée : $1" >&2
  exit 1
}

version=${1:-}
tag="extension-v$version"
cd "$(dirname "$0")/.."

[[ $version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] ||
  erreur "version attendue sous la forme 0.4.0 (make release-extension VERSION=0.4.0)."
actuelle=$(node -p 'require("./package.json").version')
[[ $version != "$actuelle" && $(printf '%s\n' "$actuelle" "$version" | sort -V | tail -1) == "$version" ]] ||
  erreur "$version ne suit pas la version actuelle, $actuelle."

[[ $(git branch --show-current) == main ]] || erreur "la branche courante n'est pas main."
[[ -z $(git status --porcelain) ]] || erreur "des modifications ne sont pas commitées."
git fetch --quiet --tags origin main
[[ $(git rev-parse HEAD) == $(git rev-parse FETCH_HEAD) ]] ||
  erreur "main diffère d'origin/main (git pull ou git push d'abord)."
! git rev-parse --quiet --verify "refs/tags/$tag" >/dev/null || erreur "le tag $tag existe déjà."

npm ci
npm run verifier
[[ -z $(git status --porcelain) ]] || erreur "les vérifications ont modifié des fichiers suivis."

npm version --no-git-tag-version "$version" >/dev/null
# La ligne « Release-Extension » évite à la CI de vérifier deux fois ce commit (main et tag).
git commit --quiet --message "Extension $version" --message "Release-Extension: $version" -- package.json package-lock.json
git tag "$tag"
# Tout ou rien : jamais de tag publié sans son commit sur main.
if ! git push --atomic origin main "refs/tags/$tag"; then
  echo "Push refusé ; le commit et le tag $tag restent en local. Pour réessayer :" >&2
  echo "  git push --atomic origin main $tag" >&2
  echo "Pour annuler : git tag -d $tag && git reset --keep HEAD~1" >&2
  exit 1
fi
echo "$tag est poussé : signature et release en cours (gh run list --workflow extension.yml)."
