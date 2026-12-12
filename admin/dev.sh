#!/bin/bash
# Lokálny vývoj v režime simulácie (bez HW): ./dev.sh  -> http://127.0.0.1:8000
set -e
cd "$(dirname "$0")"
export HLAVA_SIMULATE=1 HLAVA_DATA="$PWD/.devdata" HLAVA_SENSES_SOCK="$PWD/.devdata/senses.sock"
mkdir -p .devdata
.venv/bin/python -m hlava_admin.senses &
SENSES=$!
trap 'kill $SENSES 2>/dev/null' EXIT
.venv/bin/uvicorn hlava_admin.web.main:app --host 127.0.0.1 --port "${PORT:-8000}" --reload --reload-dir hlava_admin
