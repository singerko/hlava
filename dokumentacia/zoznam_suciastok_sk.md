# Zoznam súčiastok (BOM)

Animatronická hlava podľa projektu ServoSmoothing (James Bruton), doplnená o kameru v oku, Raspberry Pi 5 s AI HAT+ 2, zvuk a nový podstavec.
Zapojenie je na obrázku [schema_zapojenia_sk.png](schema_zapojenia_sk.png).

## Elektronika – riadenie serv

| Ks | Súčiastka | Poznámka |
|---|---|---|
| 1 | Arduino UNO (klon s CH340) | firmware `hlava.ino`, sériová linka 115200 Bd |
| 1 | Sensor Shield V5 pre Arduino UNO | servá na D4–D10, vybratá prepojka PWR (servá sa napájajú zo svorkovnice) |
| 3 | Servo MG996R (alebo MG946R) | D4 otáčanie hlavy, D5 krk A, D6 krk B |
| 4 | Servo SG90 | D7 pravé oko, D8 pravé viečko, D9 ľavé viečko, D10 ľavé oko |
| 1 | Elektrolytický kondenzátor 2200 µF / 16 V (napr. Hitano EXR 13×21, RM5) | pri svorkovnici napájania serv, [GME](https://www.gme.sk/v/1489490/hitano-ce-2200u-16vit-hit-exr-13x21-rm5-bulk-elektrolyticky-kondenzator) |
| 2 | USB-A zásuvka na doštičke s dierami na skrutky | v stene podstavca, 5 V pre servá |
| 1 | Kábel USB-A ↔ USB-B | Arduino ↔ Raspberry Pi |
| – | Káble na napájanie serv (napr. silikónový kábel 0,5–0,75 mm²) | z USB-A zásuviek do svorkovnice shieldu |
| 1 | Powerbanka alebo adaptér 5 V, aspoň 3 A | napájanie serv |

## Elektronika – Raspberry Pi, kamera, zvuk

| Ks | Súčiastka | Poznámka |
|---|---|---|
| 1 | Raspberry Pi 5 | |
| 1 | Raspberry Pi AI HAT+ 2 | rozpoznávanie objektov |
| 1 | Oficiálny zdroj Raspberry Pi 27 W USB-C | samostatné napájanie Pi |
| 1 | Karta microSD (32 GB a viac) | |
| 1 | Raspberry Pi Camera Module 3 (štandardný objektív) | v pravom/ľavom oku, obraz otočený o 180° (`--rotation 180`) |
| 1 | Plochý kábel kamery pre Pi 5, 22→15 pin, 500 mm | CAM0, vedený cez oko, krk a otáčanie hlavy |
| 1 | Arducam B0091 – predĺženie CSI cez HDMI (voliteľne, neskôr) | záloha, ak by sa pásik pri pohybe opotreboval; potom aj kratší pásik 200 mm |
| 1 | MAX98357A – I2S zosilňovač | GPIO18/19/21 |
| 1 | Reproduktor HIBOX3070-K (box 70×30×15 mm) | uložený v podstavci, zvuk ide cez okno v prednej stene |
| 2 | INMP441 – I2S MEMS mikrofón | GPIO18/19/20, jeden L/R na GND, druhý na 3,3 V (smer zvuku) |
| 1 | Ventilátor 40×40 mm, 5 V | fúka z boku na Raspberry Pi, napájanie z pinov 4 a 6 |
| 1 | ReSpeaker XMOS XVF3800 USB 4-Mic Array (voliteľne, neskôr) | otáčanie hlavy k hovoriacemu; podstavec je naň pripravený, [RPishop](https://rpishop.cz/687739/respeaker-xmos-xvf3800-usb-4-mic-array-vcetne-pouzdra/) |
| – | Dupont káble F-F | zvuk, mikrofóny, ventilátor |

## Mechanika a spojovací materiál

| Ks | Súčiastka | Poznámka |
|---|---|---|
| 1 | Ložisko 608 (8×22×7 mm) | os otáčania hlavy v základni |
| 1 | Skrutka M8 + matica | os otáčania hlavy; s ozubenými kolesami o 15 mm dlhšia ako v pôvodnom projekte |
| 2 | Skrutka M2×5 (samorezná) | kamera v zreničke |
| 3 | Skrutka M3×12 (voliteľne) | poistenie kolesa hlavy na baseUpper |
| 2–4 | Skrutka M2 (voliteľne) | páka serva v kolese serva |
| – | Skrutky M3 podľa pôvodného projektu | ostatné diely hlavy podľa Brutonovho návodu |
| – | Epoxid / sekundové lepidlo | koleso hlavy, páka serva v kolese |

## 3D tlačené diely

Pôvodné diely sú z projektu [XRobots/ServoSmoothing](https://github.com/XRobots/ServoSmoothing). Upravené a nové diely:

| Súbor | Popis |
|---|---|
| `podstavec_spodny.stl` | podstavec pod hlavu: Raspberry Pi, Arduino, reproduktor, mikrofóny, ventilátor, USB-A zásuvky |
| `usb_drziak.stl` | držiak USB-A zásuviek v stene podstavca |
| `spodna_doska.stl` | lôžko pre XVF3800 (tlačiť až keď ho budeš mať) |
| `ocna_gula_kamera.stl` (v8) | očná guľa s kapsou pre kameru, zozadu otvorená |
| `zrenicka_kamera.stl` (v7) | zrenička s lôžkom pre Camera Module 3 |
| `koleso_hlava.stl` | ozubené koleso 46 z, lepí sa zospodu na baseUpper |
| `koleso_servo.stl` | ozubené koleso 54 z, na páku serva otáčania |
| `sablona_vrtania.stl` | šablóna na vyvŕtanie dier do základne |

Všetky nové diely sa dajú tlačiť bez podpôr.
