#!/usr/bin/env bash
# Personal files (real CV facts and private profiles) are kept out of this public repository.
# They live in private/ (ignored by git) and travel as ONE GitHub secret, PRIVATE_FILES:
# a gzipped tar of private/, base64-encoded.
#
#   scripts/private_files.sh unpack            # CI: secret PRIVATE_FILES -> private/
#   scripts/private_files.sh require <path>..  # CI: stop a real run if a private file is missing
#   scripts/private_files.sh pack > value.txt  # after editing private/: new value for the secret
#
# To change a profile: unpack (or keep) private/, edit the files, run "pack", and paste the
# output into Settings > Secrets and variables > Actions > PRIVATE_FILES.
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
  unpack)
    if [ -z "${PRIVATE_FILES:-}" ]; then
      echo "::warning::The PRIVATE_FILES secret is not set: only the example profile is available."
      exit 0
    fi
    printf '%s' "$PRIVATE_FILES" | tr -d ' \r\n' | base64 -d | tar -xz
    echo "Private files unpacked: $(find private -type f | wc -l) file(s)."
    ;;
  require)
    shift
    for path in "$@"; do
      if [ ! -e "$path" ]; then
        echo "::error::$path is missing. Add the PRIVATE_FILES secret (see scripts/private_files.sh)."
        exit 1
      fi
    done
    ;;
  pack)
    tar --exclude=__pycache__ --exclude='*.pyc' --sort=name --owner=0 --group=0 --numeric-owner --mtime='2026-01-01' -cz private | base64 -w0
    echo
    ;;
  *)
    sed -n '2,11p' "$0"
    exit 2
    ;;
esac
