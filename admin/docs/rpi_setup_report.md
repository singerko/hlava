# Správa: konfigurácia Raspberry Pi 5 – animatronická hlava

| | |
|---|---|
| Dátum | 2026-12-08 |
| IP | 192.168.0.209 |
| Hostname | hlava |
| Používateľ | singerko |
| Model | Raspberry Pi 5 Model B Rev 1.0, 8 GB RAM, SD 29 GB (22 GB voľných) |
| OS | Debian GNU/Linux 13 (trixie), aarch64 |
| Kernel | 6.18.65+rpt-rpi-2712 |
| EEPROM | 2026-12-02 (aktualizované z 2025-12-08) |

## Fázy

| Fáza | Stav | Poznámka |
|---|---|---|
| 0. Prieskum | OK | Pi 5, 64-bit. Pripojené: Hailo-10H, kamera imx708. Arduino nepripojené. |
| 1. Systém | OK | full-upgrade (nič nové), EEPROM update + reštart, balíky nainštalované. Hostname a časové pásmo už boli nastavené z Imagera. |
| 2. Šetrenie SD | OK | journald v RAM (overené po reštarte: `/run/log/journal`). zram swap 2 GB a tmpfs `/tmp` už boli v OS, iba overené. |
| 3. Kamera | OK | imx708 rozpoznaná, fotka `rpicam-still --rotation 180` aj Picamera2 (`test_kamera.py`) OK. Kamera zatiaľ nie je v oku, preto je fotka s rotáciou 180° hore nohami. |
| 4. AI HAT+ 2 | OK | `hailo-h10-all` 5.1.1, `hailortcli`: HAILO10H, FW 5.1.1. YOLOv8 demo s kamerou rozpoznáva objekty. `pciex1_gen=3` netreba (podľa dokumentácie sa pre AI HAT+ 2 nastaví automaticky). |
| 5. Zvuk I2S | OK / PRESKOČENÉ | Overlay `googlevoicehat-soundcard` funguje, karta `sndrpigooglevoi` (play + capture, 48 kHz S32_LE stereo). `/etc/asound.conf` so softvol (`Hlava`, nastavené 30 %). `speaker-test` prebehol. Mikrofóny: nahrávka obsahuje ticho na oboch kanáloch. **Test PRESKOČENÝ – hardvér zrejme nepripojený.** |
| 6. Sériová linka | PRESKOČENÉ | Arduino nepripojené. Skupina `dialout` OK, udev pravidlo `/dev/hlava-arduino` vytvorené, `serial_test.py` pripravený (nespustený). arduino-cli neinštalované (vyžaduje súhlas). |
| 7. Projekt/Python | OK | `~/hlava` naklonované (fe595f0), venv so system-site-packages, `sounddevice` + `libportaudio2`. Importy picamera2, cv2, numpy, serial, sounddevice, hailo_platform OK. |
| 8. Ventilátor | OK | Počas AI dema 44 °C, `throttled=0x0`. |

## Blok v `/boot/firmware/config.txt`

```
# >>> hlava
# I2S zvuk: MAX98357A (DIN GPIO21) + 2x INMP441 (DOUT GPIO20), BCLK GPIO18, LRCLK GPIO19
dtoverlay=googlevoicehat-soundcard
# <<< hlava
```

## Zmenené súbory na Pi

| Súbor | Záloha |
|---|---|
| `/boot/firmware/config.txt` (pridaný blok) | `/boot/firmware/config.txt.bak-20261208-112316` |
| `/etc/systemd/journald.conf.d/hlava.conf` (nový) | – |
| `/etc/asound.conf` (nový) | – |
| `/etc/udev/rules.d/99-hlava.rules` (nový) | – |
| `/etc/sudoers.d/020_singerko-nopasswd` (nový, vytvoril používateľ; **dočasne**, len na vývoj a nasadenie) | – |
| `~/hlava/` (repozitár, `venv/`, `rpi/*.py`, `test/`) | – |
| `~/hlava/.git/info/exclude` (`test/`) | – |

Nainštalované balíky: `python3-picamera2 python3-opencv python3-numpy python3-serial i2c-tools dkms hailo-h10-all libportaudio2` (+ závislosti).

## Zistenia

- **sudo:** v `/etc/sudoers` bolo `NOPASSWD` pred `%sudo ALL`, takže vyhrávalo pravidlo s heslom. Opravené cez `/etc/sudoers.d/020_singerko-nopasswd`.
  Sudo bez hesla je **len dočasne, na vývoj a nasadenie** (deploy.sh a install_pi.sh volajú sudo cez SSH).
  Po dokončení vývoja sa tento súbor odstráni a sudo bude opäť pýtať heslo.
- **PipeWire** beží v používateľskej relácii a jeho predvolený výstup aj vstup je I2S karta. Kým PipeWire zariadenie drží, priamy ALSA prístup (`hlava_out`/`hlava_mic`) môže hlásiť „busy“ (PipeWire ho po pár sekundách nečinnosti uvoľní). Aplikácia by mala používať jednu z ciest: PipeWire/Pulse, alebo ALSA.
- Overlay `googlevoicehat-soundcard` používa **GPIO16 (pin 36)** ako SD_MODE zosilňovača. Ten nie je zapojený, ale GPIO16 nepoužívať na nič iné.
- Firmvér Arduina sa v repozitári volá `ovladanie_hlavy.ino` (nie `hlava.ino`).

## Čo ostáva po pripojení hardvéru

1. **Mikrofóny INMP441:**
   ```
   arecord -D hlava_mic -c 2 -r 48000 -f S32_LE -d 5 ~/hlava/test/mic.wav
   ~/hlava/venv/bin/python ~/hlava/rpi/test_mic.py
   ```
   Oba kanály musia mať > −70 dBFS.
2. **Reproduktor:** `amixer -c sndrpigooglevoi sset Hlava 30%`, potom `speaker-test -D hlava_out -c 2 -t sine -l 1`.
3. **Arduino:** pripojiť USB a overiť `ls -l /dev/hlava-arduino`. **Odpojiť napájanie serv**, až potom `~/hlava/venv/bin/python ~/hlava/rpi/serial_test.py [--center]`.
4. **Kamera v oku:** po montáži overiť, že fotka s `--rotation 180` je otočená správne.
5. Voliteľne (so súhlasom): `arduino-cli` + `arduino:avr` na nahrávanie `ovladanie_hlavy.ino`.
