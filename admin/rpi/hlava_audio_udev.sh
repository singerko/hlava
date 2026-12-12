#!/bin/bash
# Fáza 5 (ALSA) + 6 (udev) + libportaudio2 – opakovateľné
set -euo pipefail
TS=$(date +%Y%m%d-%H%M%S)
put() { # put SÚBOR OBSAH – zapíše len pri zmene, so zálohou
  local f=$1 c=$2
  if [ -f "$f" ] && [ "$(cat "$f")" = "$c" ]; then echo "$f: už aktuálne"; return; fi
  [ -f "$f" ] && cp "$f" "$f.bak-$TS" && echo "záloha $f.bak-$TS"
  printf '%s\n' "$c" > "$f"; echo "$f: zapísané"
}

DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=300 libportaudio2 >/dev/null && echo "libportaudio2 OK"

put /etc/asound.conf '# >>> hlava – I2S karta (googlevoicehat: MAX98357A + 2x INMP441), 48 kHz, S32_LE, stereo
pcm.hlava_dmix {
    type dmix
    ipc_key 5701
    ipc_perm 0666
    slave { pcm "hw:sndrpigooglevoi,0"; channels 2; rate 48000; format S32_LE; period_size 1024; buffer_size 4096 }
}
pcm.hlava_dsnoop {
    type dsnoop
    ipc_key 5702
    ipc_perm 0666
    slave { pcm "hw:sndrpigooglevoi,0"; channels 2; rate 48000; format S32_LE; period_size 1024; buffer_size 4096 }
}
# softvérová hlasitosť: amixer -c sndrpigooglevoi sset Hlava 30%
pcm.hlava_vol {
    type softvol
    slave.pcm "hlava_dmix"
    control { name "Hlava"; card sndrpigooglevoi }
    min_dB -51.0
    max_dB 0.0
}
pcm.hlava_out { type plug; slave.pcm "hlava_vol" }
pcm.hlava_mic { type plug; slave.pcm "hlava_dsnoop" }
pcm.!default { type asym; playback.pcm "hlava_out"; capture.pcm "hlava_mic" }
ctl.!default { type hw; card sndrpigooglevoi }
# <<< hlava'

put /etc/udev/rules.d/99-hlava.rules '# Arduino Uno klon s CH340 -> stály názov /dev/hlava-arduino
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", SYMLINK+="hlava-arduino"'
udevadm control --reload && udevadm trigger --subsystem-match=tty && echo "udev reload OK"
