#!/bin/bash
# Idempotentná konfigurácia: blok # >>> hlava v config.txt + journald v RAM
set -euo pipefail
TS=$(date +%Y%m%d-%H%M%S)
CFG=/boot/firmware/config.txt

BLOCK='# >>> hlava
# I2S zvuk: MAX98357A (DIN GPIO21) + 2x INMP441 (DOUT GPIO20), BCLK GPIO18, LRCLK GPIO19
dtoverlay=googlevoicehat-soundcard
# <<< hlava'

if grep -q '^# >>> hlava' "$CFG" && \
   [ "$(sed -n '/^# >>> hlava/,/^# <<< hlava/p' "$CFG")" = "$BLOCK" ]; then
  echo "config.txt: blok hlava už je aktuálny"
else
  cp "$CFG" "$CFG.bak-$TS"; echo "záloha $CFG.bak-$TS"
  # odstráň starý blok, ak existuje
  sed -i '/^# >>> hlava/,/^# <<< hlava/d' "$CFG"
  # pridaj na koniec (za sekciu [all])
  tail -c1 "$CFG" | read -r _ || echo >> "$CFG"
  grep -q '^\[all\]' "$CFG" || printf '[all]\n' >> "$CFG"
  printf '%s\n' "$BLOCK" >> "$CFG"
  echo "config.txt: blok hlava zapísaný"
fi

J=/etc/systemd/journald.conf.d/hlava.conf
JC='[Journal]
Storage=volatile
RuntimeMaxUse=50M'
mkdir -p /etc/systemd/journald.conf.d
if [ -f "$J" ] && [ "$(cat "$J")" = "$JC" ]; then
  echo "journald: už nastavené"
else
  [ -f "$J" ] && cp "$J" "$J.bak-$TS"
  printf '%s\n' "$JC" > "$J"
  echo "journald: zapísané $J"
fi
