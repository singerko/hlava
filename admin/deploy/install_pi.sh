#!/bin/bash
# Príprava Pi pre hlava_admin. Spúšťa sa NA Pi ako singerko (sudo bez hesla).
# Opakovateľné – druhé spustenie nič nezdvojí.
set -euo pipefail
APP=/home/singerko/projekt/hlava_admin
DATA=/home/singerko/projekt/hlava_admin_data
cd "$APP"

echo "== dátový adresár"
mkdir -p "$DATA/voices"
chmod 700 "$DATA"

echo "== systémové balíky aplikácie"
for pkg in libportaudio2 python3-picamera2 python3-opencv python3-numpy python3-psutil; do
  dpkg -s "$pkg" >/dev/null 2>&1 || NEED="${NEED:-} $pkg"
done
if [ -n "${NEED:-}" ]; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=300 $NEED >/dev/null
  echo "   nainštalované:$NEED"
fi

echo "== modely pre učenie (OpenCV Zoo: YuNet, SFace, MobileNetV2) – CPU, spolu 53 MB"
mkdir -p "$DATA/models"
ZOO=https://github.com/opencv/opencv_zoo/raw/main/models
while read -r sum rel; do
  f="$DATA/models/$(basename "$rel")"
  if [ "$(sha256sum "$f" 2>/dev/null | cut -d' ' -f1)" != "$sum" ]; then
    curl -fsSL -o "$f.part" "$ZOO/$rel" && mv "$f.part" "$f"
    [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$sum" ] && echo "   $(basename "$rel") stiahnutý" || echo "   !!! $(basename "$rel") zlý kontrolný súčet"
  fi
done <<'SUMS'
8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 face_detection_yunet/face_detection_yunet_2023mar.onnx
0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 face_recognition_sface/face_recognition_sface_2021dec.onnx
c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5 image_classification_mobilenet/image_classification_mobilenetv2_2022apr.onnx
SUMS
[ -f "$DATA/models/Qwen2-VL-2B-Instruct.hef" ] || echo "   (VLM Qwen2-VL-2B chýba – popis scény pôjde bez AI; viď postup.txt)"

echo "== slovenský hlas pre reč (Piper sk_SK-lili-medium, 63 MB)"
mkdir -p "$DATA/voices"
VOX=https://huggingface.co/rhasspy/piper-voices/resolve/main/sk/sk_SK/lili/medium
while read -r sum name; do
  f="$DATA/voices/$name"
  if [ "$(sha256sum "$f" 2>/dev/null | cut -d' ' -f1)" != "$sum" ]; then
    curl -fsSL -o "$f.part" "$VOX/$name" && mv "$f.part" "$f"
    [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$sum" ] && echo "   $name stiahnutý" || echo "   !!! $name zlý kontrolný súčet"
  fi
done <<'SUMS'
5e157712483b66d99289e663ca5728bceb4b4e48d84d837c58796b2f9690de16 sk_SK-lili-medium.onnx
3dd2ed090b681d8ddd9117c8413d9c8a5b56e6845b7bdcae8e2269447917e464 sk_SK-lili-medium.onnx.json
SUMS

echo "== venv (so systémovými balíkmi kvôli picamera2 a hailo_platform)"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv --system-site-packages .venv
fi
REQ_HASH=$(sha256sum requirements.txt | cut -d' ' -f1)
if [ "$(cat .venv/.req_hash 2>/dev/null)" != "$REQ_HASH" ]; then
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
  echo "$REQ_HASH" > .venv/.req_hash
else
  echo "   závislosti bez zmeny"
fi

echo "== PipeWire vypnúť (zvuk ide priamo cez ALSA, vlastník karty = hlava-senses)"
export XDG_RUNTIME_DIR=/run/user/$(id -u)
for u in pipewire.socket pipewire.service pipewire-pulse.socket pipewire-pulse.service wireplumber.service; do
  if [ "$(systemctl --user is-enabled "$u" 2>/dev/null)" != "masked" ]; then
    systemctl --user mask --now "$u" >/dev/null 2>&1 && echo "   $u zamaskované" || true
  fi
done

echo "== plocha pre admin (wayvnc na 127.0.0.1:5901, ovládanie wlrctl/wtype)"
for pkg in wayvnc wlrctl wtype; do
  dpkg -s "$pkg" >/dev/null 2>&1 || NEEDD="${NEEDD:-} $pkg"
done
if [ -n "${NEEDD:-}" ]; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=300 $NEEDD >/dev/null
  echo "   nainštalované:$NEEDD"
fi
mkdir -p ~/.config/systemd/user
if ! cmp -s deploy/hlava-wayvnc.service ~/.config/systemd/user/hlava-wayvnc.service; then
  install -m 644 deploy/hlava-wayvnc.service ~/.config/systemd/user/hlava-wayvnc.service
  systemctl --user daemon-reload
  systemctl --user enable -q hlava-wayvnc
  systemctl --user restart hlava-wayvnc || true
fi
systemctl --user start hlava-wayvnc 2>/dev/null || true
echo "   hlava-wayvnc: $(systemctl --user is-active hlava-wayvnc 2>/dev/null)"

echo "== systemd služby"
changed=0
for s in hlava-senses hlava-web; do
  if ! cmp -s "deploy/$s.service" "/etc/systemd/system/$s.service"; then
    sudo install -m 644 "deploy/$s.service" "/etc/systemd/system/$s.service"
    changed=1
  fi
done
[ $changed = 1 ] && sudo systemctl daemon-reload
sudo systemctl enable -q hlava-senses hlava-web

echo "== jazykový model na CPU (llama.cpp + Gemma 3 4B) – len ak je skompilovaný a model nahratý"
LLAMA=/home/singerko/src/llama.cpp/build/bin/llama-server
GGUF="$DATA/models/llm/gemma-3-4b-it-Q4_K_M.gguf"
if [ -x "$LLAMA" ] && [ -f "$GGUF" ]; then
  FIRST=0; [ -f /etc/systemd/system/hlava-llm.service ] || FIRST=1
  if ! cmp -s deploy/hlava-llm.service /etc/systemd/system/hlava-llm.service; then
    sudo install -m 644 deploy/hlava-llm.service /etc/systemd/system/hlava-llm.service
    sudo systemctl daemon-reload
    echo "   hlava-llm.service aktualizovaná"
  fi
  # zapnúť len pri prvej inštalácii; inak rešpektuj ručné vypnutie (napr. model beží na inom stroji)
  if [ $FIRST = 1 ]; then sudo systemctl enable -q --now hlava-llm; fi
  systemctl is-active -q hlava-llm && systemctl is-enabled -q hlava-llm && sudo systemctl try-restart hlava-llm || true
  echo "   hlava-llm: $(systemctl is-enabled hlava-llm 2>/dev/null) / $(systemctl is-active hlava-llm 2>/dev/null)"
else
  echo "   (llama.cpp alebo Gemma chýba – slovenčina pôjde len cez externé modely; viď postup.txt)"
fi

echo "== HTTPS (Caddy s lokálnou CA, port 443; port 80 presmeruje na HTTPS)"
if ! command -v caddy >/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=300 caddy >/dev/null
  echo "   caddy nainštalovaný"
fi
# Adresy, na ktoré certifikát platí: všetky IPv4 Pi + mDNS meno + hostname + localhost
IPS=$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' || true)
HOST=$(hostname)
SITES=""
for a in $IPS "$HOST.local" "$HOST" localhost; do SITES="$SITES${SITES:+, }https://$a"; done
FIRST_IP=$(echo "$IPS" | head -1)
TMP=$(mktemp)
sed -e "s|@@SITES@@|$SITES|" -e "s|@@DEFAULT_SNI@@|${FIRST_IP:-$HOST.local}|" deploy/Caddyfile.in > "$TMP"
if ! cmp -s "$TMP" /etc/caddy/Caddyfile; then
  [ -f /etc/caddy/Caddyfile ] && sudo cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak-$(date +%Y%m%d-%H%M%S)"
  sudo install -m 644 "$TMP" /etc/caddy/Caddyfile
  if ! sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    echo "   !!! Caddyfile neplatný"
    sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    exit 1
  fi
  sudo systemctl enable -q caddy
  sudo systemctl restart caddy
  echo "   Caddyfile: $SITES"
fi
rm -f "$TMP"
sudo systemctl enable -q --now caddy
# koreňový certifikát lokálnej CA -> dátový adresár (na stiahnutie cez /ca.crt)
ROOT=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
for i in $(seq 1 15); do sudo test -f "$ROOT" && break; sleep 1; done
if sudo test -f "$ROOT"; then
  sudo cat "$ROOT" > "$DATA/hlava-ca.crt.tmp" && mv "$DATA/hlava-ca.crt.tmp" "$DATA/hlava-ca.crt"
  chmod 644 "$DATA/hlava-ca.crt"
else
  echo "   !!! koreňový certifikát Caddy sa nevytvoril (journalctl -u caddy)"
fi

echo "== heslo"
if ! .venv/bin/python - <<PY
import os; os.environ["HLAVA_DATA"]="$DATA"
from hlava_admin.core.db import DB
raise SystemExit(0 if DB().has_users() else 1)
PY
then
  echo "   !!! Heslo nie je nastavené: $APP/.venv/bin/python -m hlava_admin.cli set-password"
  echo "       (s HLAVA_DATA=$DATA)"
fi
echo "hotovo"
