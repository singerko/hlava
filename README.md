# Animatronická hlava s AI

<p align="center">
  <a href="https://youtu.be/IWueo5GqL9w">
    <img src="dokumentacia/video_nahlad.png" alt="Video – animatronická hlava v akcii" width="480">
  </a>
  <br>
  🎥 <a href="https://youtu.be/IWueo5GqL9w"><b>Pozri video – aktuálna verzia</b></a>
</p>

Animatronická hlava, ktorá sa pohybuje, pozerá sa kamerou a je pripravená na
rozpoznávanie objektov a určenie smeru zvuku. Vychádza z projektu
[**ServoSmoothing** od Jamesa Brutona (XRobots)](https://github.com/XRobots/ServoSmoothing)
a rozširuje ho o umelú inteligenciu a o vlastné mechanické a softvérové úpravy
pre moje ciele.

> **Poznámka k vývoju:** Ako vstup som zobral existujúci projekt a postupne ho
> rozširujem o AI (Raspberry Pi 5 + AI HAT+ 2, kamera, zvuk) a o zmeny, ktoré
> potrebujem — napríklad **otáčanie hlavy v rozsahu ±90°** cez ozubené kolesá.

## Čo je oproti pôvodnému projektu nové

| Oblasť | Pôvodný ServoSmoothing | Táto hlava |
|---|---|---|
| Riadenie serv | potenciometre | príkazy po sériovej linke z Raspberry Pi (115200 Bd) |
| Otáčanie hlavy | tiahlo serva, malý rozsah | **ozubené kolesá 54:46, rozsah ±90°** (hlava ±90° ≈ servo ±77°) |
| Oko | plné oko | **kamera Camera Module 3 priamo v oku** |
| Výpočty / AI | — | Raspberry Pi 5 + AI HAT+ 2 (rozpoznávanie objektov) |
| Ovládanie | — | [webové rozhranie](admin/README.md) s kamerou, chatom a ovládaním pohybu |
| Zvuk | — | reproduktor (MAX98357A) + 2× mikrofón INMP441 na smer zvuku |
| Podstavec | — | nový 3D tlačený podstavec na všetku elektroniku |

## Ciele projektu

- Otočiť hlavu k rozpoznanému objektu alebo k zdroju zvuku.
- Sledovať scénu kamerou v oku a rozpoznávať objekty na AI HAT.
- Reagovať zvukom a prirodzeným pohybom očí, viečok, krku a náklonu.

## Pohľady

| Spredu | Z boku | 3/4 zozadu |
|---|---|---|
| ![Spredu](dokumentacia/hlava_predok.png) | ![Z boku](dokumentacia/hlava_bok.png) | ![3/4 zozadu](dokumentacia/hlava_iso_zadok.png) |

Prehľadový list so všetkými pohľadmi je v
[`dokumentacia/hlava_pohlady.png`](dokumentacia/hlava_pohlady.png).

## Hardvér a zapojenie

Raspberry Pi 5 rozhoduje, kam sa hlava pozrie, podľa kamery v oku a dvoch mikrofónov.
Arduino UNO so Sensor Shieldom podľa jeho príkazov plynulo hýbe 7 servami. Servá majú
samostatné napájanie z powerbanky cez USB-A zásuvky v podstavci; s Arduinom a Pi ich
spája len zem.

> Revízia 2 (december 2026): namiesto letovacej dosky je Sensor Shield V5, napájanie serv
> ide cez 2× USB-A v stene podstavca, Pi má vlastný zdroj USB-C 27 W, kamera je v oku,
> otáčanie hlavy ozubenými kolesami 54:46 (±90°), reproduktor HIBOX3070-K, ventilátor 40 mm.

### Schéma zapojenia

![Schéma zapojenia – revízia 2](dokumentacia/schema_zapojenia.webp)

> [!WARNING]
> **+5 V serv nikdy nespájaj s 5V pinom Arduina ani Raspberry Pi.** Na Sensor Shielde
> musí byť vybratá prepojka **PWR (SEL)**, inak by powerbanka napájala aj Arduino a servá
> by sa pri rozbehu mohli napájať z USB Raspberry Pi. Spoločná je len zem, a tú
> zabezpečuje Sensor Shield a USB kábel.

### Raspberry Pi 5 – GPIO a konektory

| Pin | Funkcia | Kam |
|---|---|---|
| 1 | 3V3 | VDD oboch INMP441 + L/R pravého mikrofónu |
| 2 | 5V | VIN MAX98357A |
| 4 | 5V | ventilátor + |
| 6 / 9 / 39 | GND | GND mikrofónov, L/R ľavého mikrofónu, GND zosilňovača |
| 14 | GND | ventilátor − |
| 12 | GPIO18 · BCLK | SCK oboch mikrofónov, BCLK zosilňovača |
| 35 | GPIO19 · LRCLK | WS oboch mikrofónov, LRC zosilňovača |
| 38 | GPIO20 · DIN | SD oboch mikrofónov (spoločná linka) |
| 40 | GPIO21 · DOUT | DIN zosilňovača |
| 36 | GPIO16 | SD zosilňovača (zapína ho ovládač) |
| CAM/DISP 0 | MIPI 22-pin | Camera Module 3 (kábel 22→15 pin, 500 mm) |
| PCIe | FFC | AI HAT+ 2 |
| USB-A | USB | Arduino UNO (sériová linka) |
| USB-C | napájanie | oficiálny zdroj 27 W |

GPIO lišta prechádza stohovacím konektorom AI HAT+ 2. Pin GAIN zosilňovača ostáva
nezapojený (zosilnenie 9 dB).

### Sensor Shield V5 → servá

| Pin | Servo | Typ |
|---|---|---|
| D4 | otáčanie hlavy (servo v základni, ozubenie 54:46) | MG996R |
| D5 | krk – servo A | MG996R |
| D6 | krk – servo B | MG996R |
| D7 | pravé oko do strán | SG90 |
| D8 | pravé viečko | SG90 |
| D9 | ľavé viečko | SG90 |
| D10 | ľavé oko do strán | SG90 |

Strany platia pri pohľade na hlavu spredu. Krk A a B tvoria paralelogram: rovnaký pohyb
oboch hlavu znižuje, keď sa pohne len jedno, hlava sa nakloní do strany. Dopredu sa hlava
nakláňať nedá.

Kábel serva sa zapája do trojpinovej lišty shieldu v poradí **G · V · S**
(hnedý · červený · oranžový), na dlhšiu vzdialenosť cez predlžovacie káble.

### Napájanie serv cez Sensor Shield

- Z USB-A zásuviek v stene podstavca vedú len **+5 V (VBUS) a GND** na svorkovnicu
  SERVO PWR Sensor Shieldu. Vodič aspoň 0,5 mm² (AWG 20). Dátové vodiče USB ostanú voľné.
- Prepojku **PWR (SEL)** na shielde vyber. Servá sa potom napájajú len zo svorkovnice,
  Arduino z USB.
- Kondenzátor **2200 µF / 16 V** prispájkuj priamo na vývody svorkovnice zospodu shieldu
  alebo na krátke vodiče pri nej, nie do svorkovnice spolu s vodičmi. Pozor na polaritu
  (pásik = mínus).

### Napájanie – prúdy

| Vetva | Zdroj | Bežne | Špička | Poznámka |
|---|---|---|---|---|
| RPi 5 + AI HAT+ 2 + kamera | oficiálny zdroj USB-C 27 W | ≈ 1,2–1,8 A | ≈ 2,5 A | Pri prenosnej ukážke powerbanka s USB-C PD 5 V / 5 A. Pri 5 V / 3 A Pi obmedzí USB porty na 600 mA, pre Arduino to stačí. |
| MAX98357A + reproduktor | pin 2 RPi (5V) | ≈ 0,1 A | ≈ 0,4 A | Hlasitosť nastav v ALSA, nie na maximum. |
| Ventilátor 40 mm | pin 4 RPi (5V) | ≈ 0,1 A | 0,15 A | Beží stále. |
| Arduino UNO | USB z RPi | ≈ 0,05 A | 0,05 A | Servá z neho nenapájaj. |
| 2× INMP441 | pin 1 RPi (3V3) | < 5 mA | < 5 mA | |
| 3× MG996R | powerbanka → USB-A → shield | 0,3–1,5 A | až 2,5 A / kus | Pohyb je vyhladený, súčasné zabrzdenie všetkých troch nečakaj. |
| 4× SG90 | powerbanka → USB-A → shield | 0,1–0,5 A | ≈ 0,7 A / kus | |

- **Powerbanka pre servá:** výstup aspoň 5 V / 3 A. Dve zásuvky v podstavci môžeš napojiť
  z dvoch portov, aby sa prúd rozdelil.
- **Automatické vypnutie:** veľa powerbaniek vypne výstup, keď z neho tečie málo prúdu.
  Stojace servá berú len desiatky mA. Vyber model s režimom nízkeho prúdu, alebo pri
  statickej výstave použi sieťový adaptér 5 V / 5 A.
- **Reštart Arduina pri pohybe krku** znamená, že servá ťahajú prúd cez Arduino.
  Skontroluj, či je prepojka PWR naozaj vybratá.

### Spracovanie obrazu a zvuku

```mermaid
flowchart LR
  CAM["Camera Module 3 v oku"] -->|CSI| P2["Picamera2 / rpicam"]
  P2 -->|PCIe| H["Hailo-10H<br>detekcia osôb a tvárí, póza"]
  H --> T["Výber cieľa + sledovanie"]
  MIC["2× INMP441 · I2S stereo 48 kHz"] --> V["Detekcia reči VAD"]
  V --> D["GCC-PHAT → smer zvuku"]
  T --> F["Rozhodovanie: kam sa pozrieť"]
  D --> F
  F -->|USB sériová linka| A["Arduino: ovladanie_hlavy.ino, vyhladzovanie"]
  A -->|PWM D4–D10| S["7 serv"]
  F --> TTS["Hlas a zvuky (Piper TTS)"] --> AMP["MAX98357A → reproduktor"]
```

**Obraz**

- Nainštaluj Raspberry Pi OS 64-bit, potom `sudo apt install dkms` a
  `sudo apt install hailo-h10-all`. Balík `hailo-all` je pre starší AI HAT+ a nesmie byť
  nainštalovaný súčasne. Postup si pred inštaláciou over v aktuálnej dokumentácii
  Raspberry Pi.
- Kamera je v oku hore nohami, obraz sa otáča v snímači: `--rotation 180` v rpicam,
  `Transform(hflip=1, vflip=1)` v Picamera2. AI HAT tak dostáva správne otočený obraz.
- Rýchly test kamery a NPU:
  `rpicam-hello -t 0 --rotation 180 --post-process-file /usr/share/rpi-camera-assets/hailo_yolov8_pose.json`
- V Pythone (Picamera2 + príklady z hailo-apps) vyber cieľ a jeho odchýlku od stredu
  obrazu preveď na pohyb: oči (`E`) reagujú hneď, hlava (`Y`) dobieha pomaly. Kamera sa
  otáča s okom, takže stačí udržiavať odchýlku pri nule.

**Zvuk**

- Do `/boot/firmware/config.txt` pridaj `dtoverlay=googlevoicehat-soundcard`. Jedna
  zvuková karta tak obslúži stereo mikrofóny (záznam) aj MAX98357A (prehrávanie),
  zosilňovač zapína cez GPIO16.
- Záznam 2 kanálov, 48 kHz. VAD (napr. webrtcvad) spustí meranie smeru len pri reči.
- Smer: GCC-PHAT medzi L a R dá oneskorenie τ a uhol θ = asin(c·τ / d), kde d je
  vzdialenosť mikrofónov (≈ 0,095 m) a c = 343 m/s.
- Dva mikrofóny nerozlíšia zvuk spredu a zozadu. Sú v podstavci, ktorý sa neotáča, takže
  uhol je voči stojanu: hlavu otoč tým smerom, potom ťahá kamera.
- Počas vlastného hovorenia a pohybu serv meranie smeru vypni. Mikrofóny počujú
  reproduktor, ventilátor aj servá. Neskôr ich môže nahradiť ReSpeaker XVF3800
  so 4 mikrofónmi.

### Súčiastky

**Elektronika – riadenie serv**

| Ks | Položka | Kde | Na čo |
|---|---|---|---|
| 1 | Arduino UNO R3 klon (CH340) | GME | riadenie serv; pozor: má mini USB |
| 1 | Sensor Shield V5 pre Arduino UNO | ľubovoľný | lišty pre servá a svorkovnica napájania |
| 3 | Servo MG996R 180° | GME | otáčanie hlavy, krk A, krk B |
| 4 | Micro servo 9 g (SG90) | GME | oči a viečka |
| 1 | Kondenzátor Hitano EXR 2200 µF / 16 V | GME | na svorkovnicu napájania serv |
| 2 | USB-A zásuvka na doštičke s dierami na skrutky | GME / LaskaKit | vstup napájania serv v stene podstavca |
| 7 | Predlžovací kábel serva JR M/F, 30–50 cm | LaskaKit | servá z hlavy do podstavca |
| 1 | Kábel USB-A → mini USB, krátky (≈ 30 cm) | ľubovoľný | RPi → Arduino |
| — | Vodič 0,5–0,75 mm² červený/čierny, zmršťovacie bužírky | GME | USB-A zásuvky → svorkovnica |
| 1 | Powerbanka alebo adaptér 5 V ≥ 3 A s USB-A výstupom, režim nízkeho prúdu | ľubovoľná | napájanie serv |

**Elektronika – Raspberry Pi, kamera, zvuk**

| Ks | Položka | Kde | Na čo |
|---|---|---|---|
| 1 | Raspberry Pi 5 | RPishop / LaskaKit | hlavný počítač |
| 1 | Raspberry Pi AI HAT+ 2 (Hailo-10H) | RPishop | rozpoznávanie objektov |
| 1 | Oficiálny zdroj Raspberry Pi 27 W USB-C | RPishop | napájanie Pi |
| 1 | microSD SanDisk Extreme 64 GB, A2 | Alza | systém; na začiatok poslúži aj 32 GB |
| 1 | Raspberry Pi Camera Module 3 (štandardný objektív) | RPishop | kamera v oku |
| 1 | Kábel kamery pre RPi 5, 22→15 pin, 500 mm | RPishop | trasa cez oko, krk a otáčanie hlavy |
| 1 | Arducam B0091 – predĺženie CSI cez HDMI (voliteľne) | — | záloha, ak by sa pásik pri pohybe opotreboval; k nemu kratší pásik 200 mm |
| 2 | INMP441 – I2S MEMS mikrofón | LaskaKit | smer zvuku |
| 1 | MAX98357 – I2S mono zosilňovač 3 W | LaskaKit | zvukový výstup (RPi 5 nemá analógový zvuk) |
| 1 | Reproduktor HIBOX3070-K (box ≈ 73 × 30 × 15 mm s úškami) | — | v podstavci, priskrutkovaný na prednú stenu |
| 1 | Ventilátor 40 × 40 mm, 5 V | GME / LaskaKit | chladenie Pi z boku |
| 1 | Dupont vodiče F-F 40 ks | GME | GPIO → mikrofóny, zosilňovač, ventilátor |
| 1 | ReSpeaker XMOS XVF3800 USB 4-Mic Array (voliteľne, neskôr) | RPishop | presnejšie otáčanie k hovoriacemu; podstavec je naň pripravený |

**Mechanika a spojovací materiál**

| Ks | Položka | Na čo |
|---|---|---|
| 1 | Ložisko 608 (8 × 22 × 7 mm) | os otáčania hlavy |
| 1 | Skrutka M8 + matica, o 15 mm dlhšia ako v pôvodnom projekte | os otáčania; koleso hlavy zdvihne krk o 15 mm |
| 2 | Samorezná skrutka M2 × 5 | kamera v zreničke |
| 3 + 2–4 | Skrutky M3 × 12 a M2 (voliteľne) | poistenie kolesa hlavy · páka serva v kolese serva |
| 2 | Samorezná skrutka 2,2 × 6,5 alebo M2,5 × 6 (najviac 6 mm do steny) | reproduktor na prednú stenu podstavca |
| — | Samorezné skrutky do plastu 3 × 16, M2,5 × 6, M3 × 6 | podstavec, Raspberry Pi, Arduino |
| — | Penové tesnenie na okná/dvere (do 4 mm), epoxid, tavné lepidlo | reproduktor, koleso hlavy, páka serva, mikrofóny |

**3D tlačené diely (navyše k pôvodným dielom Jamesa Brutona)**

| Súbor | Popis |
|---|---|
| `podstavec_spodny.stl` | podstavec pod hlavu: Pi, Arduino, reproduktor, mikrofóny, ventilátor, USB-A zásuvky (v9: šachta pre box do 74 mm) |
| `usb_drziak.stl` | držiak USB-A zásuviek v stene podstavca |
| `ocna_gula_kamera.stl` | očná guľa v8, kapsa pre kameru zozadu otvorená |
| `zrenicka_kamera.stl` | zrenička v7 s lôžkom pre Camera Module 3 |
| `koleso_hlava.stl` · `koleso_servo.stl` | ozubené kolesá 46 a 54 zubov na otáčanie hlavy o ±90° |
| `sablona_vrtania.stl` | šablóna na vŕtanie dier do základne |
| `spodna_doska.stl` | lôžko pre XVF3800 (tlačiť, až keď ho budeš mať) |

Všetky nové diely sa tlačia bez podpôr. Ceny ani skladovosť v obchodoch nie sú overené.
Starší zoznam súčiastok je aj v [`dokumentacia/zoznam_suciastok_sk.md`](dokumentacia/zoznam_suciastok_sk.md)
([EN](dokumentacia/zoznam_suciastok_en.md)).

## Firmvér

Firmvér pre Arduino je v [`ovladanie_hlavy.ino`](ovladanie_hlavy.ino). Vychádza
z Brutonovho exponenciálneho vyhladzovania, ale namiesto potenciometrov prijíma
príkazy po sériovej linke. Podrobnosti sú v [`CLAUDE.md`](CLAUDE.md).

Sériová linka **115200 Bd**, každý príkaz na samostatnom riadku (koniec riadka `\n`).
Arduino odpovedá `OK` alebo `ERR …`.

| Príkaz | Význam | Rozsah |
|---|---|---|
| `Y 30` | otáčanie hlavy (`Y 100` ≈ 90°) | −100 … 100 |
| `N 20` | zníženie krku (0 = najvyššie) | 0 … 100 |
| `T -15` | náklon hlavy do strany | −100 … 100 |
| `E 50` | oči do strán | −100 … 100 |
| `L` / `LL` / `LR` | obe / ľavé / pravé viečko (0 = otvorené) | 0 … 100 |
| `P y n t e l` | všetky osi naraz, napr. `P 20 10 0 35 0` | |
| `B` / `BL` / `BR` | žmurknutie oboma / ľavým / pravým okom | |
| `C` | všetko do stredu | |
| `K 0…4` | zapnutie a vypnutie serv krku; `K 0` zastaví aj bežiacu sekvenciu | |
| `A` / `R` / `G` | ukážka / test otáčania / rozhliadnutie | |
| `S 100` · `W 1000` | rýchlosť v % · bezpečnostný časovač v ms (bez príkazov sa hlava vráti do stredu) | |
| `?` · `H` | stav · nápoveda | |

Nastavenie pre ovládanie z Pi (konštanty na začiatku firmvéru):

| Konštanta | Hodnota | Význam |
|---|---|---|
| `AUTO_DEMO_MS` | `0` | po štarte sa nespúšťa ukážka `A`. Otvorenie sériového portu Arduino reštartuje; pri inej hodnote by sa po každom pripojení Pi hlava rozbehla o ±90°. |
| `NECK_AUTO_START` | `true` | serva krku sa zapnú hneď po štarte (stred) |
| `NOD_RANGE` | `900` | rozsah sklonu pri `N 100` (pôvodne 400). Pohľad dole je tak dvakrát hlbší. |

## Webové rozhranie (admin)

![Webové rozhranie – Prehľad](admin/docs/admin_prehlad.webp)

Raspberry Pi poskytuje webové rozhranie v lokálnej sieti (HTTPS):
- živý obraz z kamery v oku s detekciou objektov na Hailo-10H,
- slovenský popis scény,
- oscilogramy mikrofónov,
- stav Pi a AI HAT,
- chat s hlavou (jazykový model, reč, pripomienky),
- ovládanie pohybu hlavy posuvníkmi alebo vetou v chate („pozri vľavo hore“, „zažmurkaj“).

Kód, popis jednotlivých častí stránky a konfigurácie sú v
**[`admin/README.md`](admin/README.md)**.

## Štruktúra repozitára

```
.
├── ovladanie_hlavy.ino   firmvér pre Arduino UNO
├── admin/                webové rozhranie na Raspberry Pi (pozri admin/README.md)
├── CLAUDE.md             úplný technický popis projektu
├── dokumentacia/         schéma zapojenia, BOM, prehľadové obrázky
├── komponenty/           fotky použitých komponentov
├── evolucia/             vývoj riešenia (napr. pôvodné tiahlo otáčania)
└── stl/                  3D tlačené diely (hlava, oko s kamerou, podstavec…)
```

> Rozpracované diely na otáčanie hlavy (`stl_otacanie_hlavy/`) zatiaľ nie sú
> súčasťou repozitára.

## Pôvod a licencia

Projekt stavia na [XRobots/ServoSmoothing](https://github.com/XRobots/ServoSmoothing)
od Jamesa Brutona, ktorý ho aktuálne šíri pod licenciou
[**MIT**](https://github.com/XRobots/ServoSmoothing/blob/main/LICENSE). Pôvodné
CAD diely a firmvér patria jemu. Moje úpravy a doplnky (otáčanie ozubenými
kolesami, oko s kamerou, podstavec, riadenie po sériovej linke, AI) sú v tomto
repozitári a šírim ich **tiež pod licenciou [MIT](LICENSE)**.
