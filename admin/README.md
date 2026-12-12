# Admin – webové rozhranie hlavy

Webové rozhranie animatronickej hlavy. Beží na Raspberry Pi 5 s AI HAT+ 2 (Hailo-10H) a otvára sa
v prehliadači v lokálnej sieti cez HTTPS. Ukazuje, čo hlava vidí a počuje, a stav Pi. Dá sa v ňom
s hlavou písať a ovládať jej pohyb (aj z chatu). Rozhranie je po slovensky.

![Prehľad – celá obrazovka 2560×1440](docs/admin_prehlad.webp)

> Hardvér, zapojenie a firmvér Arduina sú v [hlavnom README](../README.md). Program Arduina
> je [`../ovladanie_hlavy.ino`](../ovladanie_hlavy.ino).

## Obsah

- [Architektúra](#architektúra)
- [Stránka Prehľad](#stránka-prehľad)
- [Ďalšie stránky](#ďalšie-stránky)
- [Zdroje informácií (MCP)](#zdroje-informácií-mcp)
- [Internet cez OpenAI (GPT API)](#internet-cez-openai-gpt-api)
- [Scenár (video)](#scenár-video)
  - [Influencer režim a terminál](#influencer-režim-a-terminál)
- [Konfigurácia](#konfigurácia)
- [Inštalácia a nasadenie](#inštalácia-a-nasadenie)
- [Vývoj](#vývoj)
- [Štruktúra adresára](#štruktúra-adresára)

## Architektúra

```mermaid
flowchart LR
  B["Prehliadač<br/>(PC, mobil)"] -->|HTTPS :443| C[Caddy]
  C -->|127.0.0.1:8000| W["hlava-web<br/>FastAPI"]
  W -->|Unix socket<br/>/run/hlava/senses.sock| S["hlava-senses"]
  S --> CAM[Kamera v oku]
  S --> AUD[Mikrofóny, reproduktor]
  S --> H[Hailo-10H<br/>YOLO, VLM]
  S -->|USB 115200 Bd| A[Arduino → servá]
  W -->|API ako OpenAI| L["Jazykový model<br/>Pi / notebook / GPU server"]
  W -->|MCP, stdio| M["MCP servery<br/>počasie, …"]
  M -->|HTTPS| OM[Open-Meteo]
```

| Služba (systemd) | Úloha |
|---|---|
| `hlava-senses` | Jediný vlastník hardvéru: kamera, zvuk, Hailo, sériová linka do Arduina. Zbiera stav Pi. API na Unix sockete `/run/hlava/senses.sock`, udalosti cez WebSocket `/events`. |
| `hlava-web` | FastAPI na `127.0.0.1:8000`: prihlásenie, stránky, REST API, WebSocket `/ws/live` (stav, udalosti) a `/ws/chat`. Do senses sa pripája len vtedy, keď je otvorený aspoň jeden prehliadač. |
| `caddy` | HTTPS na porte 443 s lokálnou certifikačnou autoritou. Port 80 presmeruje na HTTPS. Koreňový certifikát sa dá stiahnuť z `/ca.crt`. |
| `hlava-llm` | Voliteľný lokálny jazykový model na CPU Pi (llama.cpp + Gemma 3 4B) na `127.0.0.1:8090`. |
| `hailo-ollama` | Voliteľný jazykový model na Hailo-10H (`127.0.0.1:11434`). |

Kód je rozdelený na:
- `hlava_admin/core`: spoločné veci (nastavenia, databáza SQLite, chat, pohyby z chatu, pripomienky,
  klient MCP `tools.py`),
- `hlava_admin/mcp_servers`: vlastné MCP servery (zdroje informácií),
- `hlava_admin/senses`: hardvér,
- `hlava_admin/web`: server, šablóny a JavaScript.

## Stránka Prehľad

Na obrazovke širokej aspoň 1800 px (napr. 2560×1440 na celú obrazovku, F11) sa všetko zmestí bez
posúvania. Toto rozloženie je určené na nahrávanie videa. Na užšej obrazovke sa boxy ukladajú pod
seba.

Hore vpravo je stav spojenia:
- `pripojené`: všetko je v poriadku.
- `senses nedostupné`: beží web, ale nie hardvérová služba.

Keď je Pi nedostupné alebo neprichádzajú nové údaje, karty zošednú. Karta Stav vtedy napíše, od kedy
sa to deje a z akého času sú posledné údaje.

### Kamera

Živý obraz z kamery v oku (MJPEG, 1280×720), otočený podľa nastavenia.
- **detekcia objektov:** rámčeky YOLOv8 z Hailo-10H. Naučené osoby a predmety sa ukazujú menom.
- **📸 Naučiť:** zmrazí snímok a otvorí učenie (pozri [Učenie](#učenie)).
- Kamera sa zapína a vypína v karte **Zariadenia**.

### Pohľad na hlavu

Obraz z kamery počítača, na ktorom je otvorený prehliadač. Kamera je nasmerovaná na hlavu, aby bolo
na videu vidieť, čo hlava naozaj robí. Obraz ostáva len v prehliadači, na Pi sa nič neposiela.
- Výber kamery (zobrazí sa, keď ich je viac). Pri prvom zapnutí sa uprednostní HDMI záznamová karta
  (napr. MiraBox).
- **zrkadliť:** zrkadlovo otočí obraz.
- **Zapnúť kameru / Vypnúť:** voľba sa pamätá v prehliadači a pri ďalšom otvorení sa kamera zapne
  sama.
- Vedľa je skutočné rozlíšenie a počet snímok (napr. `1280×720 · 30 fps`).

> [!NOTE]
> Box žiada 1280×720 pri 30 fps vo formáte MJPG. Pri USB 2.0 dáva nekomprimovaný YUYV len 5–10 fps.
> Pri 1080p60 Firefox cez PipeWire nestíhal a obraz zamŕzal. Na širokej obrazovke je box na výšku
> a obraz sa zo strán oreže bez skreslenia.

### Čo kamera vidí

Slovenský popis scény, ktorý sa obnovuje v nastavenom intervale.

| Ovládanie | Význam |
|---|---|
| zapnuté | popis scény beží |
| režim | **automaticky** = AI z obrazu, ak je k dispozícii, inak jazykový model nad detekciami, inak len zoznam; **AI z obrazu (VLM)** = Qwen2-VL na Hailo; **zoznam detekcií** = veta zo zoznamu YOLO bez ďalšieho modelu |
| každých N s | interval obnovy |
| 🗣 zdroj modelu | ktorý jazykový model píše po slovensky (Pi / notebook / GPU server) |
| Popíš teraz | popis hneď, mimo intervalu |
| ✎ Opraviť | oprava textu; ukladá sa ako vzor pre model (pozri [Učenie](#učenie)) |

Počas písania v chate sa popis scény pozastaví, lebo chat má prednosť.

### Zvuk

Oscilogramy mikrofónov (ľavý, pravý) a výstupu hlasu.
- **zdroj:** `mikrofóny` alebo `generátor (test)`.
- **hlasitosť:** softvérová hlasitosť výstupu.
- **▶ test:** krátky testovací tón.

### Zariadenia

Zapínanie kamery, oboch mikrofónov a reproduktora. Vypnuté zariadenie sa nespracúva: kamera je
zatvorená a Hailo nič nepočíta. Voľba prežije reštart.

### Stav

Dlaždice so stavom Pi a krátkou históriou:
- teplota CPU, vyťaženie CPU, load,
- RAM, napájanie (napätie 5 V, príkon, frekvencia), throttling,
- AI HAT+ 2 (teplota, firmvér, načítané modely),
- systém (IP, Wi-Fi, voľné miesto, uptime, kamera, zvuk, Arduino).

Farba dlaždice sa riadi [prahmi upozornení](#nastavenia-v-rozhraní-databáza). Teplota, load a ostatné
hodnoty sa zbierajú stále. S otvoreným prehliadačom každé 2 s, inak každých 10 s.

### Chat

Rozhovor s hlavou cez jazykový model. Odpoveď sa vypisuje priebežne.
- **nahlas:** odpoveď sa aj prečíta (Piper TTS). Hlas ide do reproduktora počítača alebo Pi podľa
  nastavenia.
- **+ Nový:** nový rozhovor. **História:** staršie rozhovory.
- **✎ pri odpovedi:** oprava slovenčiny, ktorá sa stane vzorom pre model.
- **Pripomienky:** napr. „o 10 minút mi povedz, že sú špagety uvarené“ alebo „pripomeň mi o 17:30
  tréning“.
- **Pohyb hlavy:** napr. „pozri vľavo hore“, „zažmurkaj“, „prižmúr oči“, „vycentruj sa“,
  „prikývni“, „rozhliadni sa“. Model z vety vyberie pohyby. Hlava sa začne hýbať hneď a pri správe
  sa ukáže 🤖 s popisom pohybu.
  - Smery sú z pohľadu človeka oproti hlave.
  - „vpravo dole“ = pravá noha krku pokrčená a ľavá vyrovnaná (náklon + pohľad dole).
- **Recept, postup, návod:** napr. „povedz mi dobrý recept na bolonské špagety“, „ako zapojiť servo
  do Arduina?“. Hlava vtedy neodpovedá stručne, ale celým postupom: suroviny s množstvami, očíslované
  kroky s časmi a varianty. Pod odpoveďou je 🔎 odkaz na vyhľadávanie (Google), kde nájdeš postupy
  s obrázkami. Je to len odkaz, Pi nič nesťahuje.
- **Dlhé odpovede sa nečítajú:** recept, postup, kód (napr. „napíš mi python kód, ktorý počíta faktoriál“)
  alebo dlhý zoznam sa ukáže v bloku na čítanie (kód s tlačidlom 📋 Kopírovať). Hlava nahlas povie len
  krátku vetu („Postup máš na obrazovke…“). Na požiadanie prečíta: „prečítaj mi suroviny“, „prečítaj mi
  recept / postup“, „prečítaj mi to“.
- **Navigácia krok po kroku:** po recepte či návode povedz „naviguj ma“ / „poďme na to“. Hlava povie, čo
  pripraviť, a potom vždy jeden krok. Ovládanie bez jazykového modelu (okamžité):
  - „mám“, „hotovo“, „ďalej“, „omáčka mi vrie, čo ďalej?“ – ďalší krok,
  - „zopakuj“, „krok späť“, „koniec“.
  - Otázky počas varenia ide modelu aj s celým postupom a aktuálnym krokom: „mám zemiaky, cibuľu,
    mlieko, čo ešte tam bolo?“, „nemám parmezán, čím ho nahradím?“, „mám len ementál, môžem ho použiť?“.
  - Postup sa ukladá do DB (tabuľka guide), takže recept na viac dní pokračuje aj na druhý deň, po
    reštarte či v novom rozhovore. Pri kroku s čakaním (cesto cez noc v chladničke) hlava povie, že stačí
    neskôr povedať „pokračujeme“. Po dlhšej prestávke („robím tú tortu, cesto už mám odležané“) model
    určí, kde pokračovať, alebo sa spýta („Máš už plnku, alebo ju ideme robiť?“).
  - Kroky hlava hovorí ako krátke pokyny („Daj variť zemiaky v šupke, asi 20 minút. Povedz, keď to budeš
    mať.“) – pri štarte navigácie ich model prepíše z receptu a určí aj názov receptu. Dlhý zoznam surovín
    ide po jednej; „mám všetko“ ho preskočí, „ideme na to“ prejde od surovín ku krokom.
  - Opis stavu („mám cesto a plnku, čo ďalej?“) môže preskočiť viac krokov – správny krok určí model.
  - **Suroviny po jednej:** „hovor mi suroviny postupne“ – hlava povie surovinu a čaká na „mám“.
    Pri „nemám“ navrhne náhradu a spýta sa, či máš niečo podobné. Ak nie, povie, či sa to dá uvariť aj bez
    nej (alebo že ju treba kúpiť). Chýbajúce suroviny a náhrady si pamätá aj pri ďalších krokoch.
  - **„pomalšie“** počas čítania surovín či receptu prepne na jednu položku / jeden krok s potvrdením.
    Novou správou sa dá hlave skočiť do reči – rozprávanie sa preruší (teraz z klávesnice, neskôr z hlasu).
  - **Odbočka počas varenia:** môžeš sa rozprávať o čomkoľvek (film, počasie). Recept počká: „ok“, „super“
    ho neposunú, posunie ho až „hotovo / mám / čo ďalej“, a „vráťme sa k receptu“ zopakuje aktuálny krok.
    Pri každej otázke počas navigácie model najprv určí, o čom je (predmet – pri „krystalový alebo
    práškový?“ z predošlej výmeny „cukor“) a či patrí k receptu. Ak áno, odpovie v téme receptu; ak nie
    (napr. elektródy na zváranie), odpovie v tej téme a recept počká.
  - **Viac receptov naraz** (torta cez noc + šalát): rozrobené postupy ostávajú. Ak sa po prestávke nedá
    určiť, o ktorý ide, hlava sa spýta „Ktorý recept teraz robíme: majonézový šalát (suroviny), alebo
    orechová torta (krok 4 z 9)?“. Stačí „ten šalát“, „tortu“, „ten prvý“.
- **Internet (hľadanie):** prepínač „internet“ v chate; hľadá sa len na výslovnú žiadosť („nájdi na
  internete…“, „zisti…“, „over, že…“, „over údaje“) cez OpenAI API. Bez nej hlava odpovie z toho, čo vie, a nič
  neposiela von. Podrobne vrátane získania kľúča a jeho uloženia na Pi:
  [Internet cez OpenAI (GPT API)](#internet-cez-openai-gpt-api).
- **Počasie:** napr. „aké bude dnes počasie?“, „aké bude počasie cez víkend v Paríži?“, „bude zajtra
  v Košiciach pršať?“, doplňujúce „a v nedeľu?“. Pri otázke sa ukáže 🌤 s miestom a hlava odpovie
  z aktuálnych údajov (pozri [Zdroje informácií](#zdroje-informácií-mcp)).
- **Rodina a škola:** napr. „aké sú dnešné rodinné aktivity?“, „zhrň mi dnešok“, „aký je stav Matka
  v škole?“, „má Katka nejaké úlohy?“. Ukáže sa 👪 a hlava zhrnie dnešný prehľad z rodinného dashboardu
  na NAS (pozri [Rodinný prehľad z NAS](#rodinný-prehľad-z-nas)).

### Pohyb hlavy

Ručné ovládanie serv cez Arduino. Obrázok vľavo ukazuje, v akej polohe by mala hlava byť: otočenie,
oči, náklon, sklon a viečka. Pri žmurknutí sa horné a dolné viečko stretnú v strede.

| Posuvník | Príkaz | Rozsah |
|---|---|---|
| otočenie | `Y` | −100 … 100 (≈ ±90°) |
| oči | `E` | −100 … 100 |
| náklon | `T` | −100 … 100 |
| sklon | `N` | 0 … 100 (100 = najhlbšie dole) |
| viečka | `L` | 0 … 100 (100 = zatvorené) |

- Smery sú z tvojho pohľadu (◀ = tvoja ľavá). Ak sa niektorá os hýbe naopak, zaškrtni pri nej ⇄.
  Voľba sa uloží do nastavení (`motion_flip`).
- **krk: zapnutý/vypnutý:** serva krku. Pri otočení sa krk zapne sám.
- Tlačidlá: **žmurk**, **◀ oko / oko ▶**, **rozhliadni**, **ukážka**, **stred**.
- **Príkaz a výpis:** ručný príkaz pre Arduino a jeho odpovede. Povolené sú len príkazy z tabuľky
  vo [firmvéri](../README.md#firmvér).

Viac osí naraz sa posiela jedným príkazom `P`, aby sa serva hýbali plynulo spolu.

## Ďalšie stránky

### Pripomienky
Čakajúce a prebehnuté pripomienky z chatu. Dajú sa zmazať, aj s duplicitami. Pripomienky prežijú
reštart. Ak bolo Pi v tom čase vypnuté, hlava sa ozve hneď po štarte.

### História
Zoznam rozhovorov a ich obsah. Dajú sa mazať.

### Učenie
- **Naučené osoby a predmety.**
  - Osoba sa rozpoznáva podľa tváre (SFace), predmet podľa vzhľadu výrezu (MobileNetV2).
  - Dá sa premenovať, zlúčiť (premenovaním na existujúce meno) alebo zabudnúť. Zlý príklad sa dá
    zmazať samostatne.
  - Prahy podobnosti: vyšší = prísnejšie.
  - Všetko ostáva na Pi v `~/projekt/hlava_admin_data/known/`.
- **Opravy slovenčiny.**
  - Opravy z popisu scény a z chatu. Najnovšie dostáva model ako vzor.
  - Export do JSONL na neskoršie dotrénovanie (LoRA).

### Nastavenia
Každá zmena sa uloží hneď a prežije reštart. Význam jednotlivých položiek je v tabuľke nižšie.

## Zdroje informácií (MCP)

Chat si vie sám zistiť aktuálne údaje z ďalších zdrojov. Každý zdroj je **MCP server**
([Model Context Protocol](https://modelcontextprotocol.io)):
- vlastný beží na Pi ako samostatný proces (stdio), podproces služby `hlava-web`,
- cudzí beží inde v domácej sieti a hlava sa naň pripája cez HTTP (Streamable HTTP).

Spojenie sa otvorí hneď so službou, teda aj samo po reštarte Pi. Keď spadne, pri ďalšej otázke sa
otvorí znova.

| Zdroj | Nástroj | Odkiaľ | Čo vie |
|---|---|---|---|
| Počasie | `predpoved(miesto, od, do)` | [Open-Meteo](https://open-meteo.com), bez kľúča | aktuálne počasie a predpoveď po dňoch na 16 dní, celý svet |
| Rodinný prehľad | `get_today_summary(child)` | rodinný dashboard na NAS, `http://192.168.0.35:8081/mcp` | dnešok: škola detí (absencie, úlohy, známky, DÚ, oznamy, rozvrh), kalendár na 3 dni, počasie |

**Ako prebehne otázka:**
1. **Predvýber podľa slov** (bez modelu): otázka bez slov ako počasie, prší, teplota, víkend… nečaká
   na nič navyše. Doplňujúca otázka („a zajtra?“, „a vo Viedni?“) dedí zdroj z predošlej otázky.
2. **Výber nástroja:** krátka otázka jazykovému modelu vráti JSON s nástrojom a argumentmi (miesto,
   kedy). Netreba natívne volanie nástrojov, takže to funguje aj s Gemmou.
   - Deň (dnes, zajtra, víkend, pondelok, budúci týždeň…) sa berie priamo z otázky a dátumy počíta
     kód. Malý model sa v kalendári mýlil.
   - Miesto model prevedie do 1. pádu (v Paríži → Paríž). Bez miesta sa použije **Domov**
     z Nastavení (predvolene Bratislava).
3. **Volanie nástroja** cez MCP. Výsledok ide k otázke ako blok `[Údaje …]` a model z neho odpovie.
   Keď zdroj zlyhá, hlava to povie a počasie si nevymýšľa.

**Nastavenia → Zdroje informácií (MCP):** domovské miesto, zapnutie a vypnutie každého zdroja,
tlačidlo **Otestovať** (zavolá nástroj pre domov a ukáže výsledok).

**Pridanie ďalšieho zdroja:**
1. Napíš MCP server, napr. `hlava_admin/mcp_servers/novy.py`. Vzor je `pocasie.py`:
   `MCPServer` + `@server.tool()` s popisom a typmi argumentov.
2. Pridaj ho do `REGISTRY` v [`hlava_admin/core/tools.py`](hlava_admin/core/tools.py): meno, popis,
   kľúčové slová (`hint`), príkaz na spustenie a ikonu.
   - Cudzí MCP server sa pridá rovnako, len s vlastným `command` a `args`. Server v sieti má namiesto
     nich `url` (MCP endpoint, Streamable HTTP).
3. Doplň predvolené zapnutie do `DEFAULT_SETTINGS["tools"]` v `core/config.py`.

Argumenty `od`/`do` (dátumy) majú dohodu: model namiesto nich povie `kedy` a dátumy dopočíta router.

### Rodinný prehľad z NAS

Rodinný dashboard na NAS (EduPage, kalendár, počasie) má MCP server na `http://192.168.0.35:8081/mcp`
bez prihlásenia, len v domácej sieti. Hlava z neho berie nástroj `get_today_summary` (prehľad dňa
v Markdowne). JSON nástroj `get_today_data` volá len pri pripojení, aby sa naučila mená detí.

- **Kedy sa použije:** otázka so slovami ako škola, úlohy, DÚ, známky, písomka, rozvrh, kalendár,
  oznam, chýbal, rodina, deti, prehľad, zhrň… alebo s menom dieťaťa (z dashboardu).
- **Jedno dieťa:** model vyberie `child`. Kód ho priradí k menu z dashboardu (prezývka `name`, napr. Maťko,
  alebo krstné meno z `full_name`) aj zo skloňovaného tvaru (Katky → Katka, Matko/Martinovi → Maťko).
  Neznáme meno znamená prehľad všetkých detí.
- **Len to, na čo sa pýtaš:** pri konkrétnej otázke dostane model len príslušnú časť prehľadu – pri
  známkach len známky, pri úlohách úlohy, pri rozvrhu/krúžku rozvrh, pri „chýbal?“ absencie. Kalendár
  a počasie len keď sa na ne pýtaš alebo pri všeobecnej otázke (`family_filter` v `core/tools.py`).
- **Odpoveď:** krátka a hovorená (najviac 5 viet), bez triedy dieťaťa (trieda sa z údajov vyhodí). Rodinný
  kalendár je spoločný. Známky povie slovom („Martin dostal jednotku z matematiky“, nie „9 z 9, čo je 1“).
  Dátumy hlava číta ako „štrnásteho decembra“ (aj z „14.12.“).
  - Konkrétna otázka („má Katka úlohy?“, „aký má rozvrh?“, „chýbal Matko?“): len odpoveď na ňu.
  - Všeobecná otázka („aké sú dnešné rodinné aktivity?“, „zhrň mi dnešok“) závisí od času:

| Kedy sa pýtaš | Čo hlava povie |
|---|---|
| ráno (4:00–12:00) | dnešné počasie a čo si obliecť, dnešok v kalendári (alebo najbližšia udalosť), čo deti majú priniesť alebo odovzdať, oznamy na dnes; úlohy a známky len s termínom dnes/zajtra |
| poobede (12–17) a večer | bez dnešného počasia: nové známky, úlohy s najbližším termínom, čo pripraviť alebo priniesť na najbližší pracovný deň („zajtra“, v piatok „v pondelok“), čo deti vtedy čaká (rozvrh, krúžok), nadchádzajúce udalosti z kalendára |
- **Iná adresa:** premenná prostredia `HLAVA_RODINA_MCP` pre službu `hlava-web`, napr.
  `Environment=HLAVA_RODINA_MCP=http://…:8081/mcp` v `systemctl edit hlava-web`.
- **Vypnutie:** Nastavenia → Zdroje informácií → Rodinný prehľad (NAS). Tlačidlo **Otestovať** ukáže
  celý dnešný prehľad.
- **Overenie z Pi:** `curl -s "http://192.168.0.35:8081/api/today?format=md" | head`
- Údaje ostávajú v domácej sieti (NAS → Pi → model na GPU), nič neodchádza na internet.
- Gemma 12B občas pridá aj školské oznamy, keď sa pýtaš len na úlohy.

## Internet cez OpenAI (GPT API)

Bežne odpovedá domáci model (Pi / notebook / GPU) zadarmo a nič neposiela von. Na internet ide hlava
**len na výslovnú žiadosť** a vtedy hľadá cez [OpenAI Responses API](https://developers.openai.com/api/docs/guides/tools-web-search)
s nástrojom `web_search`. OpenAI vyhľadá a zhrnie výsledok, hlava ho povie vlastnými slovami a pod
odpoveďou ukáže zdroje.

### Kedy hlava ide na internet

Treba zapnúť prepínač **internet** v chate a povedať jedno z:

| Povieš | Čo sa stane |
|---|---|
| „nájdi **na internete** …“, „pozri **na webe** …“, „… **online**“, „**vygoogli** …“ | vyhľadá |
| „**zisti** mi, kedy príde Avengers do kín“, „zisti aktuálny stav“ | vyhľadá (krátka otázka sa doplní podľa predošlej) |
| „**over, že** … / **over, či** …“ | overí tvrdenie – áno / nie / čiastočne a prečo |
| „**over údaje**“, „**over to**“ | overí poslednú odpoveď hlavy |

„Zisti počasie“ rieši zdroj počasia (Open-Meteo, zadarmo), pokiaľ nepovieš „na internete“. Bez týchto
slov hlava na internet nejde a ani to neponúka – odpovie z toho, čo vie.

### Čo odíde do OpenAI a koľko to stojí

- Odíde **len hľadaný dotaz** (krátky, zostavený domácim modelom), nie rozhovor, meno ani obraz z kamery.
  Odpoveď má v chate značku 🌐 – otázka odišla mimo domácej siete.
- Cena: **hľadanie asi $10 / 1000 volaní** (≈ 1 cent za otázku) + tokeny podľa modelu
  ([cenník](https://developers.openai.com/api/docs/pricing)).
- Model je v nastavení `openai_model`, predvolený **`gpt-5.4-mini`** – najlacnejší nezastaraný model,
  ktorý podporuje `web_search` (`gpt-5.4-nano` je lacnejší, ale označený ako zastaraný; `gpt-4.1-nano`
  web_search nepodporuje). Pri modeloch gpt-5 sa posiela nízka miera uvažovania (rýchlejšie, lacnejšie).
- Ak má účet „free daily usage on traffic shared with OpenAI“, dotazy môže OpenAI použiť na svoje účely
  (napr. tréning). Poplatok za samotné hľadanie bezplatný limit nepokrýva.

### Ako získať API kľúč

1. Prihlás sa na [platform.openai.com](https://platform.openai.com). Predplatné **ChatGPT Plus nestačí** –
   API sa platí zvlášť podľa použitia.
2. **Billing** (Settings → Organization → Billing): dobi kredit (stačí niekoľko dolárov). Bez kreditu
   API vracia chybu 429 `insufficient_quota`. Po dobití môže trvať pár minút, kým kľúč začne fungovať.
3. **Limits**: nastav mesačný strop útraty (napr. $5) – pre istotu, keby sa niečo zacyklilo.
4. Odporúčané: vytvor pre hlavu samostatný **projekt** a v ňom **API kľúč** (API keys → Create new secret
   key), ak sa dá, s právami len na Responses API. Pri strate ho zrušíš bez vplyvu na iné veci.
5. Kľúč si skopíruj – OpenAI ho ukáže len raz. **Nevkladaj ho do chatu s hlavou, do súborov projektu
   ani do gitu.**

### Ako dať kľúč na Pi a prepojiť s hlavou

Kľúč sa ukladá len do `secrets.env` v dátovom adresári na Pi (`~/projekt/hlava_admin_data/secrets.env`,
práva `600`, mimo repozitára). Do prehliadača ani do logov sa nevracia. Reštart netreba – aplikácia
súbor číta pri každej otázke.

**A) Cez webové rozhranie:** Nastavenia → **Internet** → pole „OpenAI API kľúč“ → **Uložiť kľúč** →
**Otestovať hľadanie**. Tam sa dá zmeniť aj model.

**B) Cez SSH** (keď je na Pi prístup len cez SSH) – kľúč sa pri písaní nezobrazí a neuloží sa do
histórie príkazov:

```bash
ssh singerko@192.168.0.209
cd ~/projekt/hlava_admin
.venv/bin/python -c "import getpass; from hlava_admin.core import config; config.write_secret('OPENAI_API_KEY', getpass.getpass('OpenAI kľúč: ').strip()); print('uložené')"
```

Test kľúča (bez hľadania, kľúč sa nevypíše):

```bash
.venv/bin/python -c "import httpx; from hlava_admin.core import config; k=config.read_secrets()['OPENAI_API_KEY']; r=httpx.post('https://api.openai.com/v1/responses', headers={'Authorization':'Bearer '+k}, json={'model':'gpt-5.4-mini','input':'Ahoj'}, timeout=60); print(r.status_code, r.json().get('error') or 'OK')"
```

Test hľadania (rovnako ako v chate):

```bash
.venv/bin/python -c "import asyncio; from hlava_admin.core import config, db, web; s=db.DB().get_settings(); r=asyncio.run(web.search_openai('kedy vyjde nový film Avengers', config.read_secrets()['OPENAI_API_KEY'], s['openai_model'], s['home_location'])); print(r['text']); print(r['sources'])"
```

Zapnutie internetu bez prehliadača (inak prepínač „internet“ v chate):

```bash
.venv/bin/python -c "from hlava_admin.core import db; db.DB().set_setting('internet', True); print('internet zapnutý')"
```

Zmazanie kľúča: v Nastaveniach uložiť prázdne pole, alebo
`config.write_secret('OPENAI_API_KEY', None)` rovnakým spôsobom ako vyššie.

### Chyby

| Hláška | Príčina | Riešenie |
|---|---|---|
| „OpenAI odmietlo kľúč“ (401) | neplatný alebo zrušený kľúč | vytvor nový a ulož ho znova |
| „na účte nie je kredit (insufficient_quota)“ (429) | prázdny kredit | dobi kredit v Billing, počkaj pár minút |
| „príliš veľa požiadaviek“ (429) | limit požiadaviek | chvíľu počkaj |
| „OpenAI vrátilo chybu 400/404: … model …“ | model neexistuje / nepodporuje web_search | zmeň `openai_model` v Nastaveniach → Internet |
| „hľadanie nie je nastavené“ | chýba kľúč | ulož `OPENAI_API_KEY` (alebo `BRAVE_API_KEY`) |

Bez kľúča OpenAI sa skúsi Brave Search API (ak je `BRAVE_API_KEY`); DuckDuckGo sa nepoužíva.
Kód: hľadanie `search_openai` v [`hlava_admin/core/web.py`](hlava_admin/core/web.py), výber kedy hľadať
(`STRONG_SEARCH`, `verify_claim`) v [`hlava_admin/core/chat.py`](hlava_admin/core/chat.py).

## Scenár (video)

Scenár je textový súbor, podľa ktorého hlava krok po kroku hovorí, hýbe sa, zapne kameru
a odpovedá na otázky (napr. na video, kde hlavná úloha je hlava). Každý krok počká, kým hlava dohovorí.
Ukážka: [`docs/scenar_priklad.txt`](docs/scenar_priklad.txt).

**Spustenie** – z konzoly na Pi; v prehliadači nič neprezrádza, že ide o scenár (žiadny panel,
otázky vyzerajú ako napísané používateľom „Ty:“, odpovede ako bežné odpovede modelu):
- **Na Pi** (cez SSH):
  ```bash
  cd ~/projekt/hlava_admin
  ./spusti_scenar < scenar.txt          # alebo ./spusti_scenar scenar.txt
  ./spusti_scenar --kontrola < scenar.txt   # len skontroluje a vypíše kroky, hlava nič nerobí
  ./spusti_scenar --bez-cakania scenar.txt  # kroky „čakaj“ preskočí
  ```
  - Keď je v prehliadači otvorený **Prehľad**, scenár sa hrá v ňom (chat, reč cez prehliadač) – tak sa
    dá natáčať obrazovka aj hlava. Konzola vypisuje priebeh a odpovede.
  - Prehliadač pustí zvuk až po kliknutí do stránky (aj po jej obnovení, napr. po nasadení). Pred
    spustením z konzoly preto **raz klikni do Prehľadu**; inak sa ukáže výzva 🔇 a reč sa nehrá.
  - Bez otvoreného prehliadača ide reč do reproduktora Pi (keď je zapojený); inak scenár počká čas na
    prečítanie a ide ďalej.
  - Krok `čakaj` potvrdíš **Enterom** v konzole alebo Enterom v chate prehliadača (nič sa neodošle).
    **Ctrl+C** scenár zastaví.
  - Prihlásenie netreba: skript si podpíše session kľúčom z dátového adresára (číta ho len vlastník).

**Kroky** (jeden na riadok, kľúčové slová aj bez diakritiky, `#` = poznámka):

| Krok | Čo urobí |
|---|---|
| `nový rozhovor` | čistý chat (starý ostane v Histórii); rozrobené recepty sa doň nepripletú |
| `povedz: Viem žmurknúť.` | hlava to povie a ukáže v chate |
| `povedz: Pozri! [pohyb: žmurkni]` | pohyb (alebo `[kamera: zapni]`) začne súčasne s rečou |
| `povedz: Ahoj! [gesto: žmurkni] Som Hlava.` | prirodzený pohyb počas reči **bez** zvýraznenia ovládača; v strede vety sa urobí, keď hlas dôjde približne tam (odhad ~0,07 s na znak), na konci textu tesne pred koncom skutočnej reči (podľa dĺžky zvuku, nie odhadu). Napr. `[gesto: pozri očami trochu doľava, pozri očami rovno]`, `[gesto: prikývni]`, `[gesto: pokrúť hlavou]` |
| `pohyb: nakloň hlavu doľava` | pohyb; viac naraz: `pozri vľavo, pozri vpravo, stred` |
| `kamera: zapni` / `kamera: vypni` | zapne/vypne kameru (Zariadenia) a obnoví obraz na Prehľade |
| `spýtaj sa: Aký je práve čas?` | otázka ako od prihláseného používateľa: postupne sa „napíše“ do poľa chatu, odošle sa a hlava odpovie ako v chate – čas, počasie, rodina, recept, navigácia |
| `ty: Mám všetko.` | to isté (napr. odpovede pri navigácii receptom) |
| `ukáž: kamera 3` | farebný (ružový, pulzujúci) štvorec nad prvkom Prehľadu na 3 s (bez čísla 2,5 s); vo vete súčasne s rečou: `povedz: … [ukáž: hlasitosť]` |
| `nastav: hlasitosť 60` / `nastav: detekcia zapni` | zvýrazní prvok a nastaví ho (posuvník sa plynulo posunie, prepínač sa prepne) – ako keby to urobil používateľ; aj vo vete `[nastav: …]` |
| `režim: influencer` / `režim: normálny` | prepne rozloženie Prehľadu (pozri [Influencer režim](#influencer-režim-a-terminál)) |
| `terminál: ls -la` | hlava napíše príkaz do terminálu na Pi (znak po znaku), Enter, a počká, kým výstup utíchne (najviac 20 s) |
| `píš: top` | napíše text do terminálu bez Enter (pri programoch, ktoré bežia stále – potom `kláves: enter`) |
| `kláves: q` / `kláves: ctrl+c` | kláves do terminálu: enter, tab, esc, backspace, hore, dole, vľavo, vpravo, pgup, pgdn, ctrl+písmeno, jeden znak |
| `plocha: spusti lxterminal` | spustí program na ploche Pi (zobrazí sa karta Plocha) |
| `plocha: klikni 400 300` | kurzor plynulo dôjde na X Y (ružový krúžok) a klikne; aj `dvojklik`, `pravý klik`, `presuň` |
| `plocha: píš text` / `plocha: kláves ctrl+alt+t` | písanie a klávesy na ploche (enter, tab, esc, šípky, f1–f12, ctrl/alt/shift/super+…) |
| `plocha: zavri lxterminal` / `plocha: zobraz` | zavrie okno programu (app_id) / len prepne na Plochu |
| `pauza: 2` | počká 2 s (najviac 120) |
| `pauza: pripomienka` | počká, kým hlava povie naplánovanú pripomienku (napr. po „o 30 sekúnd ma upozorni…“), najviac 2 min |
| `čakaj` | počká na Enter (v konzole alebo v chate prehliadača) |

**Pohyby bez modelu** (rýchlo a vždy rovnako): žmurkni (ľavým/pravým okom), prižmúr / zatvor / otvor oči,
nakloň hlavu doľava/doprava/rovno, pozri vľavo/vpravo/hore/dole (trochu/naplno), prikývni, pokrúť
hlavou, rozhliadni sa, ukážka, stred (vycentruj sa). Iný opis pohybu vyberie jazykový model ako v chate.
Strany sú z pohľadu hlavy. Keď ovládanie pohybu nie je pripojené, scenár pokračuje a ukáže ⚠.

**Prvky pre `ukáž:` a `nastav:`** (stačí začiatok mena, aj bez diakritiky): kamera (prepínač
v Zariadeniach), obraz kamery, detekcia, naučiť, pohľad na hlavu, čo kamera vidí, popíš teraz, model,
hlasitosť, zdroj zvuku, test, mikrofón 1, mikrofón 2, reproduktor, nahlas, internet, nový rozhovor,
história, pole (správa), odoslať, chat, zvuk, zariadenia, stav, pohyb, otočenie, oči, náklon, sklon,
viečka, žmurk, rozhliadni, ukážka, stred, krk; alebo priamo CSS selektor (`#volume`). Kroky `kamera:`
a `pohyb:` zvýraznia svoj prepínač / ovládač samy.

### Influencer režim a terminál

Tlačidlo **🎥 Influencer** v hlavičke Prehľadu (alebo krok scenára `režim: influencer`) prepne rozloženie
na video: vľavo veľký **terminál** hlavy, vpravo malá kamera a chat, pod terminálom pásik Zariadení
a v pravom dolnom rohu **pohľad na hlavu** ako „facecam“. Ostatné karty sa skryjú; ďalší klik vráti
bežný Prehľad. Prehliadač si režim pamätá.

- **Terminál** je jedna spoločná relácia `bash` na Pi pod používateľom služby (**singerko**) v jeho
  domovskom adresári – hlava pracuje so svojimi súbormi (neskôr napr. aj s Claude na vlastné
  vylepšenia). Všetky otvorené okná vidia to isté, po pripojení aj doterajší výpis.
- Písať doň môže **scenár** (`terminál:`, `píš:`, `kláves:`) aj **prihlásený používateľ** (klikni do
  terminálu a píš). Príkaz `exit` reláciu ukončí, ďalší vstup spustí novú.
- ⚠ Kto pozná heslo do adminu, má cez terminál shell pod singerko (s dočasným sudo bez hesla).
- **Plocha**: druhá záložka karty ukáže pracovnú plochu Pi (labwc, virtuálna obrazovka 1920×1080,
  HDMI netreba). Dá sa na ňu klikať a písať. Obraz dáva `wayvnc` len na `127.0.0.1:5901`
  (používateľská služba `hlava-wayvnc`), prehliadač ho dostáva cez `/ws/vnc` za prihlásením (noVNC) –
  žiadny nový port navonok. Scenár ovláda plochu cez `wlrctl` (myš) a `wtype` (klávesnica).
  Keď prejdeš myšou po Ploche, v hlavičke karty vidíš súradnice pre `plocha: klikni X Y`.
- Ukážka: [`influencer_scenar.txt`](influencer_scenar.txt) – hlava vysvetľuje deťom terminál.
- „Pohľad na hlavu“ (kamera počítača) zapni ešte v bežnom režime tlačidlom Zapnúť kameru; v
  influencer režime sa ukazuje len obraz.

## Konfigurácia

### Nastavenia v rozhraní (databáza)

Ukladajú sa do SQLite `hlava.db` v dátovom adresári. Predvolené hodnoty sú v
[`hlava_admin/core/config.py`](hlava_admin/core/config.py) (`DEFAULT_SETTINGS`) a overuje ich
[`hlava_admin/web/settings_schema.py`](hlava_admin/web/settings_schema.py).

| Kľúč | Predvolené | Kde | Význam |
|---|---|---|---|
| `head_name` | `Hlava` | Nastavenia | meno hlavy (pozná ho a zobrazuje sa v chate) |
| `user_name` | prázdne | Nastavenia | tvoje meno v chate (prázdne = „Ty“) |
| `system_prompt` | priateľská hlava, po slovensky, 2–3 vety | Nastavenia | základné zadanie pre jazykový model |
| `context_turns` | `10` | Nastavenia | koľko posledných výmen dostane model |
| `voice_output` | `browser` | Nastavenia | `browser` = reproduktor počítača, `pi` = zosilňovač Pi |
| `tts_voice` | `sk_SK-lili-medium` | Nastavenia | hlas Piper (súbory v `voices/`) |
| `volume` | `30` | Nastavenia, Zvuk | hlasitosť v % |
| `speech_rate` | `1.0` | Nastavenia | rýchlosť reči |
| `voice_pitch` | `1.0` | Nastavenia | výška hlasu 0,6–1,4 (menej = hlbší) |
| `osc_window_s` | `5` | Nastavenia | dĺžka oscilogramu v sekundách |
| `audio_source` | `mic` | Zvuk | `mic` = mikrofóny, `generator` = testovací signál |
| `speak` | `false` | Chat | odpovedať aj nahlas |
| `camera_rotation` | `180` | Nastavenia | `180` = kamera v oku (otočená), `0` = nenamontovaná |
| `detection` | `false` | Kamera | kresliť rámčeky detekcie |
| `recognition` | `true` | Učenie | rozpoznávať naučené osoby a predmety |
| `face_match` | `0.45` | Učenie | prah podobnosti tváre |
| `object_match` | `0.80` | Učenie | prah podobnosti predmetu |
| `scene_enabled` | `true` | Čo kamera vidí | popis scény zapnutý |
| `scene_engine` | `auto` | Čo kamera vidí | `auto`, `vlm`, `llm`, `basic` |
| `scene_interval_s` | `10` | Čo kamera vidí | interval popisu v sekundách |
| `llm_sources` | `pi`, `notebook`, `gpu` | Nastavenia | zdroje jazykového modelu: meno, adresa API (ako OpenAI) a model. Prázdna adresa = nenastavený. |
| `llm_source` | `pi` | Čo kamera vidí | aktívny zdroj |
| `llm_examples` | `6` | Učenie | koľko opráv dostane model ako vzor (0 = žiadne) |
| `motion_flip` | všetko `false` | Pohyb hlavy | os `Y`, `E`, `T`, `lids` sa posiela opačne |
| `home_location` | `Bratislava` | Nastavenia | domov – miesto pre otázky bez miesta (počasie) |
| `tools` | `{"pocasie": true, "rodina": true}` | Nastavenia | zapnuté zdroje informácií (MCP) |
| `internet` | `false` | Chat | čítanie odkazov a hľadanie na výslovnú žiadosť ([Internet cez OpenAI](#internet-cez-openai-gpt-api)) |
| `openai_model` | `gpt-5.4-mini` | Nastavenia → Internet | model OpenAI na hľadanie (musí podporovať `web_search`) |
| `thresholds` | pozri nižšie | Nastavenia | prahy upozornení v karte Stav |

Prahy upozornení (`thresholds`):

| Kľúč | Predvolené | Význam |
|---|---|---|
| `cpu_temp_warn` / `cpu_temp_crit` | 70 / 80 °C | teplota CPU – oranžová / červená |
| `hailo_temp_warn` / `hailo_temp_crit` | 75 / 90 °C | teplota Hailo – oranžová / červená |
| `load_warn` | 4.0 | load – oranžová |
| `ext5v_warn` | 4.8 V | napätie 5 V – varovanie pod |

Na Prehľade sa zapínajú aj zariadenia (`camera`, `mic0`, `mic1`, `speaker`). Pri prvom spustení je
zapnutá kamera a zvuk je vypnutý.

### Tajné údaje (`secrets.env`)

Súbor `secrets.env` v dátovom adresári (chmod 600) obsahuje riadky `KĽÚČ=hodnota`. Kľúče sa zadávajú
v Nastaveniach. Do prehliadača ani do logov sa nikdy nevracajú.

| Kľúč | Význam |
|---|---|
| `LLM_API_KEY_<ID>` | API kľúč zdroja jazykového modelu, napr. `LLM_API_KEY_GPU` |
| `OPENAI_API_KEY` | kľúč OpenAI API na hľadanie na internete ([návod](#ako-získať-api-kľúč)) |
| `BRAVE_API_KEY` | kľúč Brave Search API (záloha, ak nie je kľúč OpenAI) |

Heslo administrátora je v databáze ako hash. Kľúč na podpis prihlásenia je v `session.key`.

### Premenné prostredia

| Premenná | Predvolené | Význam |
|---|---|---|
| `HLAVA_DATA` | `~/projekt/hlava_admin_data` | dátový adresár: `hlava.db`, `secrets.env`, `session.key`, `voices/`, `known/`, modely |
| `HLAVA_SENSES_SOCK` | `/run/hlava/senses.sock` | Unix socket služby senses |
| `HLAVA_SIMULATE` | `0` | `1` = simulácia bez kamery, zvuku, Hailo a Arduina (vývoj na PC) |
| `HLAVA_HTTPS` | `0` | `1` = beží za HTTPS proxy, prihlasovacie cookie len cez HTTPS |

### Ovládanie hlavy (Arduino)

- Port: `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`, záloha `/dev/ttyUSB0` a `/dev/ttyACM0`,
  115200 Bd.
- `hlava-senses` drží port stále otvorený a pri výpadku sa každé 3 s pripája znova.
- Po otvorení vypína HUPCL, takže reštart služby Arduino neresetuje.
- Pred nahrávaním firmvéru treba zastaviť `hlava-senses`.

Vo firmvéri sú pre admin nastavené:
- `AUTO_DEMO_MS = 0`: po štarte sa nespúšťa ukážka,
- `NECK_AUTO_START = true`: krk sa zapne hneď,
- `NOD_RANGE = 900`: hlbší pohľad dole.

## Inštalácia a nasadenie

Nasadenie z PC na Pi spustí testy a skopíruje kód aj program Arduina. Potom spustí `install_pi.sh`
(závislosti, služby, Caddy) a reštartuje služby. Dáta na Pi (`~/projekt/hlava_admin_data`) ani
`.venv` nikdy neprepíše.

```bash
cd admin
./deploy/deploy.sh                 # -> singerko@192.168.0.209:~/projekt/hlava_admin/
./deploy/deploy.sh user@iná-adresa
```

> [!NOTE]
> Na Pi je počas vývoja dočasne zapnuté sudo bez hesla (`/etc/sudoers.d/020_singerko-nopasswd`),
> lebo `deploy.sh` a `install_pi.sh` volajú sudo cez SSH. Po dokončení vývoja sa odstráni
> a nasadenie si potom vyžiada heslo.

Prvé heslo administrátora (raz, na Pi):

```bash
cd ~/projekt/hlava_admin && HLAVA_DATA=~/projekt/hlava_admin_data .venv/bin/python -m hlava_admin.cli set-password
```

Nahratie firmvéru do Arduina (na Pi, po `deploy.sh`):

```bash
sudo systemctl stop hlava-senses
arduino-cli compile -b arduino:avr:uno ~/projekt/hlava_admin/arduino/ovladanie_hlavy
arduino-cli upload  -b arduino:avr:uno -p /dev/ttyUSB0 ~/projekt/hlava_admin/arduino/ovladanie_hlavy
sudo systemctl start hlava-senses
```

Postup konfigurácie Raspberry Pi je v [`rpi-setup.md`](rpi-setup.md).

## Vývoj

```bash
cd admin
uv venv .venv && uv pip install -r requirements-dev.txt
HLAVA_DATA=.devdata .venv/bin/python -m hlava_admin.cli set-password
./dev.sh                           # simulácia bez HW -> http://127.0.0.1:8000
.venv/bin/python -m pytest
```

## Štruktúra adresára

```
admin/
├── hlava_admin/
│   ├── core/        nastavenia, databáza, chat, pohyby z chatu, pripomienky, klient MCP (tools.py), scenár (scenario.py)
│   ├── mcp_servers/ MCP servery – zdroje informácií (pocasie.py)
│   ├── senses/      kamera, zvuk, Hailo, popis scény, učenie, Arduino (motion.py), stav Pi
│   └── web/         FastAPI, šablóny (templates/), JavaScript a CSS (static/)
├── deploy/          deploy.sh, install_pi.sh, služby systemd, Caddyfile
├── rpi/             pomocné skripty na Pi (udev, zvuk, testy kamery a mikrofónov)
├── tests/           testy (pytest)
├── docs/            obrázky, správy, ukážkový scenár (scenar_priklad.txt)
├── spusti_scenar    scenár z konzoly (hlava_admin/scenario_cli.py)
├── testovaci_scenar.txt, influencer_scenar.txt   ukážkové scenáre
```

## Stav etáp

- [x] E1 kostra, prihlásenie, dashboard, stav Pi + Hailo, zariadenia, nastavenia, systemd, nasadenie
- [x] E2 kamera (MJPEG) + detekcia YOLOv8 na Hailo-10H
- [x] E3 zvuk (ALSA full-duplex), oscilogramy, generátor, testovací tón
- [x] E3a popis scény „Čo kamera vidí“ (VLM na Hailo, slovenčina cez jazykový model)
- [x] E3b učenie osôb a predmetov
- [x] ovládanie hlavy z webu a z chatu, pohľad na hlavu z kamery počítača
- [x] zdroje informácií cez MCP – počasie (Open-Meteo), rodinný prehľad z NAS
- [x] scenár pre video (web aj konzola `spusti_scenar`)
- [~] E4 modely + chat (chat, história, opravy, pripomienky hotové; chýbajú adaptéry OpenAI/Anthropic)
- [~] E5 reč (Piper, nahlas cez prehliadač hotové; reproduktor Pi čaká na zapojenie)
- [ ] E6 rozpoznávanie reči
- [ ] E7 vlastný hlas
