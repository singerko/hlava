# CLAUDE.md – Animatronická hlava

Projekt: animatronická hlava podľa **ServoSmoothing** od Jamesa Brutona (github.com/XRobots/ServoSmoothing), rozšírená o:
- riadenie cez sériovú linku z Arduina,
- kameru v oku,
- Raspberry Pi 5 + AI HAT+ 2,
- zvuk (reproduktor + mikrofóny),
- nový 3D tlačený podstavec,
- ozubené kolesá na otáčanie hlavy.

## Ako so mnou pracovať
- **Odpovedaj po slovensky.** Kód, komentáre a názvy súborov sú po slovensky bez diakritiky.
- Nakupujem na **gme.sk, laskakit.cz, rpishop.cz**. Odkazy na súčiastky hľadaj tam.
- Tlačím na FDM tlačiarni a diely musia byť **tlačiteľné bez podpôr**:
  - 45° strechy namiesto vodorovných mostov,
  - kvapkové (teardrop) otvory,
  - kužeľové stropy kapes.
- Pred novou tlačou vždy povedz, **ktoré diely treba pretlačiť** a ktoré ostávajú. Ideálne navrhni úpravu existujúceho dielu (zrezať, prilepiť) namiesto pretlače.
- Rozmery kupovaných dielov over z oficiálnej dokumentácie alebo STEP modelu. Nehádaj. Pri Camera Module 3 sa odhad už raz ukázal ako zlý.
- Každú zmenu CAD skontroluj na kolízie (trimesh + manifold3d). Pri pohyblivých dieloch skontroluj aj **cestu montáže**, nielen konečnú polohu. Do očnej gule sa raz kvôli tomu nedala vložiť zrenička.

## Hardvér

### Servá – Arduino UNO (CH340) + Sensor Shield V5
| Pin | Servo | Funkcia |
|---|---|---|
| D4 | MG996R | otáčanie hlavy (yaw) – cez ozubené kolesá 54:46 |
| D5 | MG996R | krk A |
| D6 | MG996R | krk B |
| D7 | SG90 | pravé oko do strán |
| D8 | SG90 | pravé viečko |
| D9 | SG90 | ľavé viečko |
| D10 | SG90 | ľavé oko do strán |

Strany „pravé/ľavé“ platia pri pohľade na hlavu **spredu**.

### Napájanie
- **Servá:** 5 V z powerbanky cez 2× USB-A zásuvku v stene podstavca do svorkovnice Sensor Shieldu.
  - **Prepojka PWR na shielde je vybratá**, servá sa nenapájajú z Arduina.
  - Pri svorkovnici je kondenzátor 2200 µF / 16 V, prispájkovaný alebo na krátkych vodičoch (nie zastrčený vo svorkovnici).
- **Raspberry Pi 5:** vlastný oficiálny zdroj USB-C 27 W.
- **Spoločná zem:** Pi a Arduino sú prepojené cez USB kábel. Ten nesie aj sériovú linku, 115200 Bd.

### Raspberry Pi 5 + AI HAT+ 2
- **Kamera:** Camera Module 3 (štandardný objektív) na CAM0, plochý kábel 22→15 pin, 500 mm.
  - Záloha: Arducam B0091 (CSI cez HDMI), je objednaný.
  - Kamera je v oku **otočená o 180°** (kábel ide hore). Obraz sa otáča v snímači: `rpicam-* --rotation 180`, Picamera2 `Transform(hflip=1, vflip=1)`. AI HAT tak dostáva obraz už správne otočený.
- **Zvuk (štandardné I2S piny, fyzické čísla pinov):**
  - pin 12 = GPIO18 BCLK
  - pin 35 = GPIO19 LRCLK
  - pin 38 = GPIO20 DIN (mikrofóny)
  - pin 40 = GPIO21 DOUT (zosilňovač)
- **Zosilňovač:** MAX98357A + reproduktor HIBOX3070-K. Box je skutočne asi **73** × 30 × 15 mm vrátane úšok, nie 70 mm. Je priskrutkovaný na prednú stenu podstavca, medzi boxom a stenou je penové tesnenie.
- **Mikrofóny:** 2× INMP441. Jeden má L/R na GND (ľavý kanál), druhý na 3,3 V (pravý kanál). Slúžia na zistenie smeru zvuku.
- **Ventilátor:** 40×40 mm, 5 V, na pinoch 4 (5 V) a 6 (GND).
- **Neskôr:** ReSpeaker XVF3800 (USB, 4 mikrofóny) na otáčanie k hovoriacemu. Podstavec je naň pripravený a lôžko je v `spodna_doska.*`. **Netlačiť, kým XVF3800 nebude doma.**

### Čo ešte nie je hotové
- Konfigurácia zvuku na Pi (overlay pre MAX98357 + INMP441).
- Softvér na smer zvuku (DOA).
- Rozpoznávanie objektov na AI HAT a prepojenie s Arduinom.

## Firmvér `hlava.ino` (Arduino)
- Vychádza z Brutonovho ServoSmoothing: exponenciálne vyhladzovanie, smyčka 5 ms. Namiesto potenciometrov prijíma príkazy po sériovej linke (115200 Bd, koniec riadka Newline).
- **Osi:**
  - `Y` otáčanie −100..100
  - `N` zníženie krku 0..100
  - `T` náklon −100..100
  - `E` oči −100..100
  - `L` / `LL` / `LR` viečka 0..100
- **Príkazy:**
  - `P y n t e l` – všetky osi naraz
  - `B` / `BL` / `BR` – žmurknutie
  - `C` – všetko do stredu
  - `S` – rýchlosť
  - `W` – watchdog
  - `D` – výpis polohy
  - `?` – stav, `H` – nápoveda
  - `K 0..4` – zapnutie a vypnutie serv krku. `K 0` zastaví aj bežiacu sekvenciu.
  - `X n [us]` – test serva
  - `U n us` – ručné nastavenie v µs
  - `A` – demo, `R` – test otáčania, `G` – rozhliadnutie. Všetky tri si potrebné servá zapnú samy.
- **Demo `A`:**
  - Spustí sa samo 3 s po zapnutí (`AUTO_DEMO_MS = 3000`).
  - Postup: oči, žmurkanie a prižmúrenie → náklony s očami dole → náklony s očami hore a hlava sa otočí opačne ako náklon → rozhliadnutie → `C`.
  - Pri plnom rozsahu otáčania je demo prudké. Pri testoch zvážte `AUTO_DEMO_MS = 0`, alebo dočasne menší `YAW_RANGE`.
- **Mixovanie krku (paralelogram):** dopredu sa hlava nakláňať nedá, krk sa iba znižuje.
  ```
  downA = nod + max(tilt, 0);   A = NECK_A_CENTER - downA
  downB = nod + max(-tilt, 0);  B = NECK_B_CENTER + downB
  ```
- **Kalibrácia (µs):**

  | Konštanta | Hodnota |
  |---|---|
  | `YAW_CENTER` | 1500 |
  | `YAW_RANGE` | **−850** |
  | `NECK_A_CENTER` / `NECK_B_CENTER` | 1500 |
  | `NOD_RANGE` | 400 |
  | `TILT_RANGE` | 950 |
  | `EYE_RANGE` | 750 |
  | Viečko pravé (otvorené / zatvorené) | 1100 / 1550 |
  | Viečko ľavé (otvorené / zatvorené) | 2000 / 1500 |
  | Ochrana serv (`US_MIN`..`US_MAX`) | 550..2450 |
  | `NECK_AUTO_START` | `false` |

  `YAW_RANGE` je −850, lebo s ozubenými kolesami Y 100 ≈ hlava 90° a kolesá točia hlavu opačne ako servo. S pôvodným tiahlom bolo 600.

## CAD
- **Nástroje:**
  - OpenSCAD (`.scad`) a CadQuery (`.py`). Výsledky z oboch musia byť zhodné; porovnávaj objemový rozdiel cez manifold3d, musí byť pod ~0,5 %.
  - Rendery PNG z OpenSCADu cez `xvfb-run -a openscad ...`.
- **Súradnice:** pôvodný `head.stp` od Brutona, v mm. **Z ide hore, predok hlavy je −Y.**
  - Os otáčania hlavy (skrutka M8 + ložisko 608): (−3, 60.1).
  - Hriadeľ serva otáčania: (−30, 130.8). Vrch skrinky serva je z = −50.
  - Základňa (`base`, diel 33): z −91..−48, stĺpik r25 končí na z −48.
  - `baseUpper` (diel 30) mala pôvodne spodok na z −46. **S ozubením je zdvihnutá o 15 mm, spodok je na −31.** Krk a hlava sú teda o 15 mm vyššie.
  - Podstavec je pod základňou: z −161..−91, obrys je rovnaký ako `base`.
- **Úskalia, ktoré sa už stali:**
  - `cq.Solid.makeSphere(r, c)` vytvorí **iba polguľu**. Treba pridať `angleDegrees1=-90`.
  - Lokálna sústava oka musí byť pravotočivá (X = P × A, riadky [X, P, A]), inak sa STL exportuje zrkadlovo.
  - Booleovské operácie v OCC na oku trvajú aj viac ako 10 minút. Kolízie radšej kontroluj na sieťach (trimesh + manifold3d).
  - Ak CadQuery tessellácia nie je vodotesná, pomôže `OCP.ShapeFix.ShapeFix_Shape` pred tesseláciou.

### Oko s kamerou (`oko_kamera.py`)
- Kamera je v oku na strane +X (pri pohľade spredu vpravo).
- **Sústava oka:** stred C = (55.0, 15.78, 78.82), os pohľadu A = (0.342, −0.908, 0.243), hore P = (0, 0.259, 0.966). R gule je 35.
- **Camera Module 3 podľa oficiálneho STEP (RP-008154):**
  - Doska 25 × 23.86 × 0.75 mm.
  - Objektív je 9.46 mm od okraja s konektorom a 14.4 mm od protiľahlého okraja.
  - Diery Ø2.2 sú 2.0 a 14.5 mm od okraja oproti konektoru.
  - Puzdro 10.8 × 10.8 mm, vrch 4.81 mm nad doskou. Objektív končí 6.91 mm nad doskou.
- **Zrenička v7:**
  - Kamera je pripevnená 2× skrutkou M2×5 v dierach pri objektíve.
  - Pred objektívom je kužeľ s polovičným uhlom 42°.
  - Na zadnej strane príruby je šípka „kábel hore“.
- **Očná guľa v8:**
  - Kapsa r19.8 je zozadu otvorená (`D_POCKET0 = 6.5`).
  - Blok so spodným čapom otáčania a dierou pre tiahlo ostáva **bez zmeny**.
  - Pásik vedie kanál a vodiaca platnička na osi otáčania.
- **Postup montáže:**
  1. Vlož samotnú zreničku: naležato, šošovkou hore, ponad blok, postaviť a zasunúť dopredu.
  2. Vlož kameru s pripojeným pásikom a priskrutkuj ju zozadu.
  3. Až potom nasaď guľu na držiak.
- **Pásik:**
  - Ohýbať iba cez plochú stranu. Na postavenie na hranu použi ohyb pod 45°.
  - Nechaj voľné slučky pri oku (±90°), pri krku a pri otáčaní hlavy.

### Otáčanie hlavy ozubenými kolesami (`ozubenie.py`)
- **Kolesá:**
  - Koleso hlavy: 46 zubov, 15 mm vysoké. Je prilepené zospodu na `baseUpper` a slúži zároveň ako podložka.
  - Koleso serva: 54 zubov, 9 mm. Je nasadené na pôvodnú páku serva (páka vlepená do vybrania).
- **Parametre ozubenia:**
  - Modul 1.5136, uhol záberu 20°, osová vzdialenosť 75.68 mm.
  - Vôľa 0.25 mm na roztečnej kružnici, 0.3·m na päte zuba.
- **Rozsah:**
  - Hlava sa otočí 54/46 = 1,17× viac ako servo. Hlava ±90° zodpovedá servu ±77°.
  - Overené: kolesá do seba zapadajú bez zadrhnutia v celom rozsahu a pri otočení ±95° nie je žiadna kolízia.
- **Montáž:** skrutka osi M8 musí byť o 15 mm dlhšia. Staré tiahlo (diel 38) je odstránené.
- Koleso serva trčí asi 2 cm za zadný okraj základne.

### Podstavec (`podstavec.scad` / `podstavec.py`, verzia v9)
- **Čo obsahuje:**
  - RPi 5: x[6, 62], y[59, 144].
  - Arduino UNO.
  - Šachta reproduktora (`BOX_L = 73.5`, okno s mriežkou `MOUTH_X = [-30, 24]`).
  - Mikrofóny v púzdrach na bočných stenách (y = 134).
  - Ventilátor 40 mm (`FAN_X 34`, `FAN_Y0 44`, `FAN_Z 26`).
  - Bočné vetracie okná.
  - Výrez pre USB-A s držiakom (`usb_drziak.*`).
- **Skrutky:**
  - `TAB_SCREWS [[-64.5,100],[58.5,118],[-64.5,56],[58,52]]` – mimo vetracích okien.
  - `BLOCK_SCREWS [[-36,14],[30,14]]` – zvislé, cez predný blok. **Pozor:** skrutky reproduktora v prednej stene smú ísť najviac 5–6 mm hlboko.
- **Šablóna na vŕtanie (`sablona_vrtania.*`):** 0.8 mm hrubá, 6 dier Ø2, na vyvŕtanie dier do základne pre podložku RPi a Arduina.

## Dokumentácia
- Schéma zapojenia: `schema_zapojenia_sk|en.png/.svg`.
- Zoznam súčiastok: `BOM_sk.md`, `BOM_en.md`.
- Rendery: `hlava_pohlady.png` a jednotlivé pohľady `hlava_*.png`. Vytvárajú sa z `hlava.scad`, ktorý skladá STL dielov z `head.stp` spolu s upravenými dielmi.

## Stav vytlačených dielov
| Diel | Stav |
|---|---|
| Brutonova hlava | vytlačená a poskladaná |
| Podstavec | vytlačený (verzia pre box 70 mm); bočné zarážky reproduktora sa odstraňujú, reproduktor sa priskrutkuje na prednú stenu |
| Očná guľa v8 + zrenička v7 | na tlač |
| Ozubené kolesá | na tlač |
