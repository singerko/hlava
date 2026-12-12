#!/bin/bash
# Nasadenie z PC na Pi: ./deploy/deploy.sh [singerko@IP]
# Synchronizuje len kód; dáta (~/projekt/hlava_admin_data) a .venv na Pi nikdy neprepíše.
set -euo pipefail
TARGET=${1:-singerko@192.168.0.209}
cd "$(dirname "$0")/.."
.venv/bin/python -m pytest -q
rsync -az --delete \
  --exclude .venv/ --exclude .git/ --exclude .devdata/ --exclude __pycache__/ \
  --exclude .pytest_cache/ --exclude '*.pyc' --exclude arduino/ \
  ./ "$TARGET:projekt/hlava_admin/"
# program Arduina je v nadradenom projekte hlava (arduino-cli chce adresár s rovnakým menom ako .ino)
rsync -az --mkpath ../ovladanie_hlavy.ino "$TARGET:projekt/hlava_admin/arduino/ovladanie_hlavy/"
ssh "$TARGET" 'cd ~/projekt/hlava_admin && bash deploy/install_pi.sh && sudo systemctl restart hlava-senses hlava-web && sleep 3 && systemctl is-active hlava-senses hlava-web'
