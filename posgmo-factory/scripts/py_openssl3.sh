#!/bin/bash
# Runs the factory's Python with OpenSSL 3 for the SQL Server ODBC driver (macOS).
# msodbcsql18 loads /usr/local/opt/openssl, which Homebrew now points at OpenSSL 4
# ("OpenSSL library could not be loaded"). Only this process is affected.
#   scripts/py_openssl3.sh -m knowledge_sync --check
# Generated SQL is never executed from here unless FACTORY_SKIP_DB_EXECUTION=0 is set on purpose.
cd "$(dirname "$0")/.." || exit 1
lib="${OPENSSL3_LIB:-/usr/local/opt/openssl@3/lib}"
[ -e "$lib/libssl.3.dylib" ] || { echo "OpenSSL 3 not found in $lib (brew install openssl@3)" >&2; exit 1; }
export DYLD_LIBRARY_PATH="$lib${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
export FACTORY_SKIP_DB_EXECUTION="${FACTORY_SKIP_DB_EXECUTION:-1}"
exec .venv/bin/python "$@"
