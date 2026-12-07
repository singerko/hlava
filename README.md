# Animatronická hlava s AI

<p align="center">
  <img src="dokumentacia/hlava_iso_predok.png" alt="Animatronická hlava – pohľad 3/4 spredu" width="480">
</p>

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

## Hardvér (v skratke)

- **Servá:** Arduino UNO (CH340) + Sensor Shield V5, 3× MG996R (otáčanie, krk A/B),
  4× SG90 (oči do strán a viečka). Napájanie serv z powerbanky 5 V cez svorkovnicu.
- **AI a periférie:** Raspberry Pi 5 + AI HAT+ 2, Camera Module 3 v oku,
  zosilňovač MAX98357A + reproduktor, 2× mikrofón INMP441, ventilátor 40 mm.
- **Prepojenie:** Pi a Arduino cez USB (sériová linka + spoločná zem).

Celý zoznam súčiastok nájdeš v [`dokumentacia/zoznam_suciastok_sk.md`](dokumentacia/zoznam_suciastok_sk.md)
([EN](dokumentacia/zoznam_suciastok_en.md)) a schému zapojenia v
[`dokumentacia/schema_zapojenia_sk.svg`](dokumentacia/schema_zapojenia_sk.svg).

## Firmvér

Firmvér pre Arduino je v [`ovladanie_hlavy.ino`](ovladanie_hlavy.ino). Vychádza
z Brutonovho exponenciálneho vyhladzovania, ale namiesto potenciometrov prijíma
príkazy po sériovej linke (osi `Y`/`N`/`T`/`E`/`L`, príkazy `P`, `B`, `C`, `S`,
`D`, `A`…). Podrobnosti sú v [`CLAUDE.md`](CLAUDE.md).

## Štruktúra repozitára

```
.
├── ovladanie_hlavy.ino   firmvér pre Arduino UNO
├── CLAUDE.md             úplný technický popis projektu
├── dokumentacia/         BOM, schémy zapojenia, prehľadové obrázky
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
