#!/bin/bash
# Needs Python 3.11 or newer; PYTHON says which one to take.
here=$(cd "$(dirname "$0")" && pwd)
command -v cygpath >/dev/null && here=$(cygpath -m "$here")
for python in ${PYTHON:+"$PYTHON"} python3 python; do
  "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && exec "$python" "$here/riftctl.py" "$@"
done
echo "riftctl: no Python 3.11 or newer found; PYTHON=<path> says where it is" >&2
exit 2
