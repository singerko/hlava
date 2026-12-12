#!/bin/bash
# Spustí jazykový model (Gemma 3 4B, llama.cpp) na tomto notebooku ako zdroj „Notebook“ pre hlavu.
# Model, binárky a API kľúč sú mimo repozitára v ~/.local/share/hlava-llm (pozri postup.txt).
# Zastavenie: Ctrl+C.
set -euo pipefail
D="$HOME/.local/share/hlava-llm"
PORT=8090

if [[ ! -x "$D/start.sh" ]]; then
  echo "Chýba $D/start.sh – model nie je na tomto počítači pripravený (postup.txt, sekcia LLM)." >&2
  exit 1
fi
if curl -s -m 2 "http://127.0.0.1:$PORT/health" >/dev/null; then
  echo "Model už beží na porte $PORT."
  exit 0
fi

IP=$(ip -4 route get 192.168.0.209 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
echo "Spúšťam Gemmu na http://${IP:-<ip-notebooku>}:$PORT/v1 (v Nastaveniach hlavy: zdroj Notebook)."
echo "Zastavenie: Ctrl+C"
# nižšia priorita: plocha a prehliadač dostanú CPU prednostne
exec nice -n 10 "$D/start.sh" "$@"
