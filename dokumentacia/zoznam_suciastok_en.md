# Bill of materials (BOM)

Animatronic head based on James Bruton's ServoSmoothing project, extended with a camera in the eye, a Raspberry Pi 5 with AI HAT+ 2, audio and a new base.
Wiring: see [schema_zapojenia_en.png](schema_zapojenia_en.png).

## Electronics – servo control

| Qty | Part | Notes |
|---|---|---|
| 1 | Arduino UNO (CH340 clone) | firmware `hlava.ino`, serial 115200 Bd |
| 1 | Sensor Shield V5 for Arduino UNO | servos on D4–D10, PWR jumper removed (servos powered from the terminal) |
| 3 | MG996R servo (or MG946R) | D4 head yaw, D5 neck A, D6 neck B |
| 4 | SG90 servo | D7 right eye, D8 right eyelid, D9 left eyelid, D10 left eye |
| 1 | Electrolytic capacitor 2200 µF / 16 V (e.g. Hitano EXR 13×21, RM5) | at the servo power terminal, [GME](https://www.gme.sk/v/1489490/hitano-ce-2200u-16vit-hit-exr-13x21-rm5-bulk-elektrolyticky-kondenzator) |
| 2 | USB-A female socket on a small board with screw holes | in the base wall, 5 V for the servos |
| 1 | USB-A ↔ USB-B cable | Arduino ↔ Raspberry Pi |
| – | Servo power wire (e.g. silicone 0.5–0.75 mm²) | from the USB-A sockets to the shield terminal |
| 1 | Power bank or 5 V adapter, 3 A or more | servo power |

## Electronics – Raspberry Pi, camera, audio

| Qty | Part | Notes |
|---|---|---|
| 1 | Raspberry Pi 5 | |
| 1 | Raspberry Pi AI HAT+ 2 | object recognition |
| 1 | Official Raspberry Pi 27 W USB-C power supply | separate supply for the Pi |
| 1 | microSD card (32 GB or more) | |
| 1 | Raspberry Pi Camera Module 3 (standard lens) | inside the eye, image rotated 180° (`--rotation 180`) |
| 1 | Pi 5 camera FFC, 22→15 pin, 500 mm | CAM0, routed through the eye, neck and head yaw |
| 1 | Arducam B0091 CSI-to-HDMI extension (optional, later) | backup if the FFC wears out; then also a shorter 200 mm FFC |
| 1 | MAX98357A I2S amplifier | GPIO18/19/21 |
| 1 | HIBOX3070-K speaker (70×30×15 mm box) | in the base, sound exits through the front wall window |
| 2 | INMP441 I2S MEMS microphone | GPIO18/19/20, one L/R to GND, the other to 3.3 V (sound direction) |
| 1 | 40×40 mm fan, 5 V | blows sideways onto the Pi, powered from pins 4 and 6 |
| 1 | ReSpeaker XMOS XVF3800 USB 4-Mic Array (optional, later) | turning the head toward the speaker; the base is prepared for it, [RPishop](https://rpishop.cz/687739/respeaker-xmos-xvf3800-usb-4-mic-array-vcetne-pouzdra/) |
| – | Dupont wires F-F | audio, microphones, fan |

## Mechanical parts and fasteners

| Qty | Part | Notes |
|---|---|---|
| 1 | 608 bearing (8×22×7 mm) | head yaw axis in the base |
| 1 | M8 bolt + nut | head yaw axis; with the gears 15 mm longer than in the original project |
| 2 | M2×5 self-tapping screw | camera in the pupil |
| 3 | M3×12 screw (optional) | secures the head gear to baseUpper |
| 2–4 | M2 screw (optional) | servo horn in the servo gear |
| – | M3 screws per the original project | remaining head parts per Bruton's build |
| – | Epoxy / CA glue | head gear, servo horn in the gear |

## 3D printed parts

Original parts come from [XRobots/ServoSmoothing](https://github.com/XRobots/ServoSmoothing). Modified and new parts:

| File | Description |
|---|---|
| `podstavec_spodny.stl` | base under the head: Raspberry Pi, Arduino, speaker, microphones, fan, USB-A sockets |
| `usb_drziak.stl` | USB-A socket holder in the base wall |
| `spodna_doska.stl` | XVF3800 bed (print only once you have the board) |
| `ocna_gula_kamera.stl` (v8) | eyeball with a camera pocket, open at the back |
| `zrenicka_kamera.stl` (v7) | pupil with a seat for Camera Module 3 |
| `koleso_hlava.stl` | 46-tooth gear, glued under baseUpper |
| `koleso_servo.stl` | 54-tooth gear on the yaw servo horn |
| `sablona_vrtania.stl` | drilling template for the base |

All new parts print without supports.
