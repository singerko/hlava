/*
  Animatronicka hlava – ovladanie cez seriovu linku
  ---------------------------------------------------
  Zaklad: projekt "ServoSmoothing" (James Bruton / XRobots) – rovnake
  rozsahy a vyhladzovanie, ale namiesto potenciometrov prijima prikazy.

  Zapojenie serv (strany pri pohlade na hlavu SPREDU):
    servo 1  D4   krk – otacanie        (MG996R / MG946R)
    servo 2  D5   krk – servo A         (MG996R / MG946R)
    servo 3  D6   krk – servo B         (MG996R / MG946R)
    servo 4  D7   prave oko do stran    (SG90)
    servo 5  D8   prave vieko           (SG90)
    servo 6  D9   lave vieko            (SG90)
    servo 7  D10  lave oko do stran     (SG90)

  Po zapnuti: vieka sa otvoria, oci idu do stredu. Serva KRKU sa samy
  NEZAPNU (kym je NECK_AUTO_START = false) – zapinas ich prikazom K.

  Seriova linka: 115200 Bd, kazdy prikaz na samostatnom riadku.
  V Serial Monitore nastav koniec riadka na "Newline".

  ---- Osi (hodnoty v percentach) ----
    Y   krk – otacanie            -100 .. 100
    N   krk – znizenie (0 = najvyssie | |, 100 = najnizsie / \)   0 .. 100
    T   krk – naklon: jedno servo ostane | a druhe sa natoci dovnutra (minus = druha strana)  -100 .. 100
    E   oci do stran              -100 .. 100
    L   obe vieka (0 = otvorene, 100 = zatvorene)   0 .. 100
    LL / LR  len lave / len prave vieko              0 .. 100

  ---- Prikazy ----
    Y 30 / N 20 / T -15 / E 50 / L 50 / LL 100 / LR 0   nastav os
    P y n t e l     vsetky osi naraz, napr.  P 20 10 0 35 0
    B / BL / BR     zmurkni oboma / lavym / pravym okom
    A               ukazka (oci, zmurkanie, prizmurenie, naklony, otacanie, reset)
                    – vypnute serva krku si zapne sama
    R               test otacania: Y -30, Y 30, stred, Y -100, Y 100, stred
    G               rozhliadnutie: oci sa pozru prve, hlava ich nasleduje, zmurknutie
                    (R aj G si zapnu servo otacania samy; zastavis ich lubovolnym prikazom)
    C               vsetko do stredu, zrusi rucne hodnoty U

  ---- Krk: zapinanie a testovanie po jednom ----
    K 1             zapni servo 1 (krk otacanie) – ide do svojho stredu
    K 2 / K 3       zapni servo krku A / B
    K 4             zapni vsetky tri serva krku
    K 0             vypni vsetky serva krku (prestanu dostavat signal)
    X 2             test: servo 2 sa 3x plynulo pohne sem a tam (+-100 us)
    X 2 200         to iste s vacsim rozsahom (max 300 us)
    U 2 1550        rucne nastav servo 1-7 na mikrosekundy (hladanie stredu)
    U 2 0           vrat servo 2 pod normalne riadenie

  ---- Ostatne ----
    S 100           rychlost pohybu v % (100 = ako u Brutona, 10..500)
    W 1000          bezpecnostny casovac v ms (0 = vypnute)
    D 1 / D 0       priebezny vypis polohy (pre Serial Plotter)
    ?               stav,   H  napoveda
  Odpoved: "OK", alebo "ERR ..." pri chybe.
*/

#include <Servo.h>

// ================= piny a priradenie =================
const uint8_t SERVO_PINS[7] = { 4, 5, 6, 7, 8, 9, 10 };
const char *const SERVO_NAMES[7] = {
  "krk otacanie", "krk A", "krk B", "prave oko", "prave vieko", "lave vieko", "lave oko"
};
const uint8_t IDX_YAW    = 0;   // servo 1, D4
const uint8_t IDX_NECK_A = 1;   // servo 2, D5
const uint8_t IDX_NECK_B = 2;   // servo 3, D6
const uint8_t IDX_EYE_R  = 3;   // servo 4, D7  prave oko
const uint8_t IDX_LID_R  = 4;   // servo 5, D8  prave vieko
const uint8_t IDX_LID_L  = 5;   // servo 6, D9  lave vieko
const uint8_t IDX_EYE_L  = 6;   // servo 7, D10 lave oko
const uint8_t START_ORDER[4] = { IDX_LID_R, IDX_LID_L, IDX_EYE_R, IDX_EYE_L };
const unsigned long START_DELAY_MS = 400;

// true = serva krku sa zapnu hned po starte (az ked je krk nakalibrovany)
const bool NECK_AUTO_START = true;    // krk je nakalibrovany, zapina sa hned po starte

// po zapnuti pockaj a spusti ukazku A (0 = nespustat)
// 0 = ukazka sa po starte nespusti: hlavu ovlada Pi (admin) a otvorenie portu Arduino resetne
const unsigned long AUTO_DEMO_MS = 0;

// ================= kalibracia (mikrosekundy) =================
// --- krk ---  stredy najdi prikazom U (napr. U 1 1480) a zapis sem
const float YAW_CENTER    = 1500;   // hlava pozera rovno dopredu
const float YAW_RANGE     = 600;    // posun pri Y 100 (minus = opacny smer), max ~850 (mrtvy bod tiahla)
const float NECK_A_CENTER = 1500;   // ramienko zvislo | (krk najvyssie)
const float NECK_B_CENTER = 1500;
const float NOD_RANGE     = 900;    // posun pri N 100: serva proti sebe / \ (znizenie); povodne 400
                                    // (jedno servo dovnutra znesie 950 – pozri TILT_RANGE; N+T orezie US_MIN)
const float TILT_RANGE    = 950;    // posun jedneho serva dovnutra pri T 100 / T -100 (naklon)
// --- oci ---
const float EYE_R_CENTER = 1500, EYE_R_DIR = 1;
const float EYE_L_CENTER = 1500, EYE_L_DIR = 1;
const float EYE_RANGE    = 750;
// --- vieka (namerane) ---
const float LID_R_OPEN   = 1100, LID_R_CLOSED = 1550;
const float LID_L_OPEN   = 2000, LID_L_CLOSED = 1500;
const int   US_MIN = 550, US_MAX = 2450;   // ochrana serv

// ================= pohyb =================
const unsigned long LOOP_MS = 5;
const float ALPHA_MOVE = 0.02;   // krk a oci (filter ako u Brutona)
const float ALPHA_LIDS = 0.05;   // vieka
// zmurknutie: rychly rozbeh, spomalenie pred zatvorenim aj otvorenim
const unsigned long BLINK_CLOSE_MS = 110;
const unsigned long BLINK_HOLD_MS  = 40;
const unsigned long BLINK_OPEN_MS  = 200;
const float BLINK_EASE = 3.0;
// test serva (X): plynuly pohyb sem a tam
const int TEST_DELTA_DEFAULT = 100;
const unsigned long TEST_PERIOD_MS = 1500;
const uint8_t TEST_CYCLES = 3;

// ================= ukazka (prikaz A) =================
struct SeqStep { const char *cmd; uint16_t waitMs; };
const SeqStep SEQ_DEMO[] = {
  { "E -100", 1100 },  // pozri na jednu stranu
  { "B",       700 },  // zmurkni
  { "E 100",  1500 },  // pozri na druhu stranu
  { "B",       700 },  // zmurkni
  { "E 0",    1100 },  // pozri do stredu
  { "L 50",   1000 },  // prizmur oci
  { "B",       800 },  // zmurkni
  { "L 0",     600 },  // otvor oci
  // 1. kolo naklonov: oci pozeraju dole (k nizsiemu oku)
  { "E 70",      0 },
  { "T 100",  2000 },  // nakloni hlavu na jednu stranu
  { "B",       800 },  // zmurkni
  { "E -70",     0 },
  { "T -100", 2500 },  // nakloni hlavu na druhu stranu
  { "B",       800 },  // zmurkni
  { "E 0",       0 },
  { "T 0",    1500 },  // hlava rovno
  // 2. kolo naklonov: oci pozeraju hore (k vyssiemu oku) a hlava sa
  // zaroven otoci tym istym smerom, ako keby sa chcela pozriet viac do boku
  // (ak sa otaca opacne, vymen znamienka pri Y 100 / Y -100 v tomto kole)
  { "E -70",     0 },
  { "Y -100",    0 },
  { "T 100",  2000 },  // nakloni a otoci hlavu na jednu stranu
  { "B",       800 },  // zmurkni
  { "E 70",      0 },
  { "Y 100",     0 },
  { "T -100", 2800 },  // nakloni a otoci hlavu na druhu stranu
  { "B",       800 },  // zmurkni
  { "E 0",       0 },
  { "Y 0",       0 },
  { "T 0",    1500 },  // hlava rovno
  // otacanie: oci sa pozru prve, hlava ich nasleduje
  { "E -80",   300 },
  { "Y -100", 1200 },  // otoc hlavu na jednu stranu
  { "E 0",     900 },  // oci dobehnu do stredu
  { "B",       800 },  // zmurkni
  { "E 80",    300 },
  { "Y 100",  1800 },  // otoc hlavu na druhu stranu
  { "E 0",     900 },
  { "B",       800 },  // zmurkni
  { "C",         0 },  // vsetko do stredu, vieka otvorit
};
const uint8_t SEQ_DEMO_LEN = sizeof(SEQ_DEMO) / sizeof(SEQ_DEMO[0]);

// ================= test otacania hlavy (prikaz R) =================
const SeqStep SEQ_YAW[] = {
  { "Y -30",  1500 },  // malo na jednu stranu
  { "Y 30",   2000 },  // malo na druhu stranu
  { "Y 0",    1500 },  // stred
  { "Y -100", 2000 },  // naplno na jednu stranu
  { "Y 100",  3000 },  // naplno na druhu stranu
  { "C",         0 },  // stred
};
const uint8_t SEQ_YAW_LEN = sizeof(SEQ_YAW) / sizeof(SEQ_YAW[0]);

// ================= rozhliadnutie (prikaz G) =================
const SeqStep SEQ_LOOK[] = {
  { "E -80",   300 },
  { "Y -100", 1200 },
  { "E 0",    1500 },  // pozri sa na jednu stranu
  { "B",       700 },
  { "E 80",    300 },
  { "Y 100",  1800 },
  { "E 0",    1500 },  // pozri sa na druhu stranu
  { "B",       700 },
  { "C",         0 },
};
const uint8_t SEQ_LOOK_LEN = sizeof(SEQ_LOOK) / sizeof(SEQ_LOOK[0]);

// ================= stav =================
enum { AX_YAW, AX_NOD, AX_TILT, AX_EYES, AX_LID_R, AX_LID_L, AX_COUNT };
const char *const AX_NAMES[AX_COUNT] = { "Y", "N", "T", "E", "LR", "LL" };
const uint8_t SIDE_R = 0, SIDE_L = 1;

Servo servos[7];
bool  armed[7];              // servo dostava signal
float target[AX_COUNT];
float smooth[AX_COUNT];
int   overrideUs[7];
float speedPct = 100;
unsigned long watchdogMs = 0, lastCmdMs = 0, lastDebugMs = 0, lastLoopMs = 0;
bool  watchdogFired = false, debugStream = false;

bool  blinking[2] = { false, false };
unsigned long blinkStartMs[2] = { 0, 0 };
float blinkFrom[2] = { 0, 0 }, blinkReturn[2] = { 0, 0 };

int8_t testServo = -1;
int    testDelta = TEST_DELTA_DEFAULT;
unsigned long testStartMs = 0;

int8_t seqIdx = -1;
unsigned long seqNextMs = 0;
const SeqStep *seqSteps = SEQ_DEMO;
uint8_t seqLen = SEQ_DEMO_LEN;

char    lineBuf[64];
uint8_t lineLen = 0;

// ================= pomocne funkcie =================
bool isLid(uint8_t a)  { return a == AX_LID_R || a == AX_LID_L; }
float axisMin(uint8_t a) { return (isLid(a) || a == AX_NOD) ? 0 : -100; }
int clampUs(float us) { return (int)constrain(us, (float)US_MIN, (float)US_MAX); }

void setTarget(uint8_t a, float v) {
  target[a] = constrain(v, axisMin(a), 100.0f);
  if (isLid(a)) blinking[a - AX_LID_R] = false;
}

void computeUs(int us[7]) {
  float nod  = smooth[AX_NOD]  / 100.0f * NOD_RANGE;
  float tilt = smooth[AX_TILT] / 100.0f * TILT_RANGE;
  float eye  = smooth[AX_EYES] / 100.0f * EYE_RANGE;
  float lidR = smooth[AX_LID_R] / 100.0f;
  float lidL = smooth[AX_LID_L] / 100.0f;
  us[IDX_YAW]    = clampUs(YAW_CENTER + smooth[AX_YAW] / 100.0f * YAW_RANGE);
  // kazde servo dviha jednu stranu hlavy:  | | = najvyssie,  / \ = obe strany dole (N)
  // T > 0: servo A sa natoci dovnutra (/), servo B ostane zvislo (|)
  // T < 0: servo B sa natoci dovnutra (\), servo A ostane zvislo (|)
  // serva sa vzdy tocia len dovnutra, nikdy von
  float downA = nod + (tilt > 0 ?  tilt : 0);
  float downB = nod + (tilt < 0 ? -tilt : 0);
  us[IDX_NECK_A] = clampUs(NECK_A_CENTER - downA);
  us[IDX_NECK_B] = clampUs(NECK_B_CENTER + downB);
  us[IDX_EYE_R]  = clampUs(EYE_R_CENTER + EYE_R_DIR * eye);
  us[IDX_LID_R]  = clampUs(LID_R_OPEN + (LID_R_CLOSED - LID_R_OPEN) * lidR);
  us[IDX_LID_L]  = clampUs(LID_L_OPEN + (LID_L_CLOSED - LID_L_OPEN) * lidL);
  us[IDX_EYE_L]  = clampUs(EYE_L_CENTER + EYE_L_DIR * eye);
}

int outputUs(uint8_t i, const int us[7], unsigned long now) {
  int base = overrideUs[i] ? overrideUs[i] : us[i];
  if (testServo == (int8_t)i) {
    float ph = 2.0f * PI * (float)((now - testStartMs) % TEST_PERIOD_MS) / TEST_PERIOD_MS;
    return clampUs(base + testDelta * sin(ph));
  }
  return base;
}

void armServo(uint8_t i) {
  int us[7];
  computeUs(us);
  if (!armed[i]) { servos[i].attach(SERVO_PINS[i]); armed[i] = true; }
  servos[i].writeMicroseconds(overrideUs[i] ? overrideUs[i] : us[i]);
}

void disarmServo(uint8_t i) {
  if (testServo == (int8_t)i) testServo = -1;
  if (armed[i]) { servos[i].detach(); armed[i] = false; }
}

void writeServos(unsigned long now) {
  int us[7];
  computeUs(us);
  for (uint8_t i = 0; i < 7; i++)
    if (armed[i]) servos[i].writeMicroseconds(outputUs(i, us, now));
}

void centerAll() {
  for (uint8_t a = 0; a < AX_COUNT; a++) target[a] = 0;
  blinking[SIDE_R] = blinking[SIDE_L] = false;
}

// ---------------- zmurkanie ----------------
void startBlink(uint8_t side) {
  uint8_t a = AX_LID_R + side;
  if (!blinking[side]) blinkReturn[side] = target[a];
  blinkFrom[side] = smooth[a];
  blinkStartMs[side] = millis();
  blinking[side] = true;
}

float easeOut(float x) {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  return 1.0f - pow(1.0f - x, BLINK_EASE);
}

bool blinkPosition(uint8_t side, unsigned long now, float &pos) {
  unsigned long t = now - blinkStartMs[side];
  if (t < BLINK_CLOSE_MS) { pos = blinkFrom[side] + (100.0f - blinkFrom[side]) * easeOut((float)t / BLINK_CLOSE_MS); return true; }
  t -= BLINK_CLOSE_MS;
  if (t < BLINK_HOLD_MS) { pos = 100; return true; }
  t -= BLINK_HOLD_MS;
  if (t < BLINK_OPEN_MS) { pos = 100.0f + (blinkReturn[side] - 100.0f) * easeOut((float)t / BLINK_OPEN_MS); return true; }
  pos = blinkReturn[side];
  return false;
}

// ---------------- vypisy ----------------
void printHelp() {
  Serial.println(F("Osi: Y/N/T/E <-100..100>, L/LL/LR <0..100>, P y n t e l"));
  Serial.println(F("Oci: B/BL/BR zmurk, A ukazka, C stred"));
  Serial.println(F("Otacanie: Y -100..100, R test otacania, G rozhliadnutie, X 1 / U 1 us"));
  Serial.println(F("Krk: K 1|2|3 zapni servo, K 4 vsetky, K 0 vypni, X n [us] test, U n us"));
  Serial.println(F("Ine: S rychlost, W casovac, D 0|1 vypis, ? stav"));
}

void printStatus() {
  int us[7];
  computeUs(us);
  Serial.print(F("ciel  "));
  for (uint8_t a = 0; a < AX_COUNT; a++) { Serial.print(AX_NAMES[a]); Serial.print('='); Serial.print(target[a], 0); Serial.print(' '); }
  Serial.println();
  for (uint8_t i = 0; i < 7; i++) {
    Serial.print(F("  servo ")); Serial.print(i + 1); Serial.print(F(" D")); Serial.print(SERVO_PINS[i]);
    Serial.print(' '); Serial.print(SERVO_NAMES[i]); Serial.print(F(": "));
    if (!armed[i]) { Serial.println(F("vypnute")); continue; }
    Serial.print(overrideUs[i] ? overrideUs[i] : us[i]); Serial.print(F(" us"));
    if (overrideUs[i]) Serial.print(F(" (rucne U)"));
    Serial.println();
  }
  Serial.print(F("rychlost=")); Serial.print(speedPct, 0);
  Serial.print(F("% casovac=")); Serial.print(watchdogMs); Serial.println(F(" ms"));
}

void warnIfOff(uint8_t i) {
  if (!armed[i]) { Serial.print(F("pozor: servo ")); Serial.print(i + 1); Serial.println(F(" je vypnute (K n)")); }
}

// ---------------- prikazy ----------------
uint8_t parseNumbers(char *s, float *out, uint8_t maxN) {
  uint8_t n = 0;
  char *tok = strtok(s, " ,;\t");
  while (tok && n < maxN) {
    char *end;
    out[n] = strtod(tok, &end);
    if (end == tok) return 255;
    n++;
    tok = strtok(NULL, " ,;\t");
  }
  return n;
}

bool servoNumOk(float v) { return v >= 1 && v <= 7; }

void handleLine(char *line, bool fromSeq = false) {
  while (*line == ' ') line++;
  if (*line == 0) return;
  char cmd = toupper(*line);
  if (!fromSeq && seqIdx >= 0 && cmd != '?' && cmd != 'A' && cmd != 'R' && cmd != 'G') { seqIdx = -1; Serial.println(F("ukazka zastavena")); }

  int8_t side = -1;
  char *args = line + 1;
  if (cmd == 'L' || cmd == 'B') {
    char c2 = toupper(line[1]);
    if (c2 == 'L') { side = SIDE_L; args = line + 2; }
    else if (c2 == 'R') { side = SIDE_R; args = line + 2; }
  }
  float v[5];
  uint8_t n = parseNumbers(args, v, 5);
  if (n == 255) { Serial.println(F("ERR cislo")); return; }
  bool ok = true;

  switch (cmd) {
    case 'Y':
      if (n != 1) { ok = false; break; }
      setTarget(AX_YAW, v[0]); if (!fromSeq) warnIfOff(IDX_YAW);
      break;
    case 'N': case 'T':
      if (n != 1) { ok = false; break; }
      setTarget(cmd == 'N' ? AX_NOD : AX_TILT, v[0]);
      if (!fromSeq) { warnIfOff(IDX_NECK_A); warnIfOff(IDX_NECK_B); }
      break;
    case 'E':
      if (n != 1) { ok = false; break; }
      setTarget(AX_EYES, v[0]);
      break;
    case 'L':
      if (n != 1) { ok = false; break; }
      if (side != SIDE_L) setTarget(AX_LID_R, v[0]);
      if (side != SIDE_R) setTarget(AX_LID_L, v[0]);
      break;
    case 'P':
      if (n != 5) { ok = false; break; }
      setTarget(AX_YAW, v[0]); setTarget(AX_NOD, v[1]); setTarget(AX_TILT, v[2]);
      setTarget(AX_EYES, v[3]); setTarget(AX_LID_R, v[4]); setTarget(AX_LID_L, v[4]);
      break;
    case 'B':
      if (side != SIDE_L) startBlink(SIDE_R);
      if (side != SIDE_R) startBlink(SIDE_L);
      break;
    case 'A': case 'R': case 'G':
      // sekvencie potrebuju krk – vypnute serva krku zapni (do stredu)
      if (!armed[IDX_YAW])    { char k1[] = "K 1"; handleLine(k1, true); delay(START_DELAY_MS); }
      if (cmd == 'A') {
        if (!armed[IDX_NECK_A]) { char k2[] = "K 2"; handleLine(k2, true); delay(START_DELAY_MS); }
        if (!armed[IDX_NECK_B]) { char k3[] = "K 3"; handleLine(k3, true); delay(START_DELAY_MS); }
      }
      if (cmd == 'A')      { seqSteps = SEQ_DEMO; seqLen = SEQ_DEMO_LEN; }
      else if (cmd == 'R') { seqSteps = SEQ_YAW;  seqLen = SEQ_YAW_LEN; }
      else                 { seqSteps = SEQ_LOOK; seqLen = SEQ_LOOK_LEN; }
      seqIdx = 0; seqNextMs = millis();
      Serial.println(cmd == 'A' ? F("ukazka start") : cmd == 'R' ? F("test otacania start") : F("rozhliadnutie start"));
      break;
    case 'C':
      centerAll();
      for (uint8_t i = 0; i < 7; i++) overrideUs[i] = 0;
      testServo = -1;
      break;
    case 'K': {
      if (n != 1 || v[0] < 0 || v[0] > 4) { ok = false; break; }
      int k = (int)v[0];
      if (k == 0) {
        seqIdx = -1;
        disarmServo(IDX_YAW); disarmServo(IDX_NECK_A); disarmServo(IDX_NECK_B);
        Serial.println(F("serva krku vypnute"));
      } else {
        const uint8_t which[3] = { IDX_YAW, IDX_NECK_A, IDX_NECK_B };
        // vypnute serva sa vzdy zapnu v strede (nie na starom cieli)
        if (!armed[IDX_YAW] && (k == 1 || k == 4)) target[AX_YAW] = smooth[AX_YAW] = 0;
        if (!armed[IDX_NECK_A] && !armed[IDX_NECK_B]) {
          target[AX_NOD] = smooth[AX_NOD] = 0;
          target[AX_TILT] = smooth[AX_TILT] = 0;
        }
        for (uint8_t j = 0; j < 3; j++) {
          if (k != 4 && k != j + 1) continue;
          uint8_t i = which[j];
          int us[7]; computeUs(us);
          armServo(i);
          Serial.print(F("zapnute servo ")); Serial.print(i + 1); Serial.print(F(" (")); Serial.print(SERVO_NAMES[i]);
          Serial.print(F(") = ")); Serial.print(overrideUs[i] ? overrideUs[i] : us[i]); Serial.println(F(" us"));
          if (k == 4) delay(START_DELAY_MS);
        }
      }
      break;
    }
    case 'X': {
      if (n < 1 || !servoNumOk(v[0])) { ok = false; break; }
      uint8_t i = (uint8_t)v[0] - 1;
      if (!armed[i]) { Serial.println(F("ERR servo je vypnute, najprv K n")); return; }
      testDelta = (n >= 2) ? constrain((int)v[1], 10, 300) : TEST_DELTA_DEFAULT;
      testServo = i; testStartMs = millis();
      Serial.print(F("test serva ")); Serial.print(i + 1); Serial.print(F(" +-")); Serial.print(testDelta); Serial.println(F(" us"));
      break;
    }
    case 'U': {
      if (n != 2 || !servoNumOk(v[0])) { ok = false; break; }
      uint8_t i = (uint8_t)v[0] - 1;
      if (!armed[i]) { Serial.println(F("ERR servo je vypnute, najprv K n")); return; }
      overrideUs[i] = (v[1] == 0) ? 0 : clampUs(v[1]);
      break;
    }
    case 'S':
      if (n != 1) { ok = false; break; }
      speedPct = constrain(v[0], 10.0f, 500.0f);
      break;
    case 'W':
      if (n != 1 || v[0] < 0) { ok = false; break; }
      watchdogMs = (unsigned long)v[0];
      break;
    case 'D':
      if (n != 1) { ok = false; break; }
      debugStream = v[0] != 0;
      break;
    case '?': printStatus(); return;
    case 'H': printHelp(); return;
    default:
      Serial.println(F("ERR neznamy prikaz (H = napoveda)"));
      return;
  }
  if (!ok) { Serial.println(F("ERR parametre")); return; }
  lastCmdMs = millis();
  watchdogFired = false;
  if (!fromSeq) Serial.println(F("OK"));
}

void runSequence(unsigned long now) {
  if (seqIdx < 0 || (long)(now - seqNextMs) < 0) return;
  const SeqStep &st = seqSteps[seqIdx];
  char buf[16];
  strncpy(buf, st.cmd, sizeof(buf) - 1);
  buf[sizeof(buf) - 1] = 0;
  Serial.print(F("  ukazka: ")); Serial.println(st.cmd);
  handleLine(buf, true);
  seqNextMs = now + st.waitMs;
  if (++seqIdx >= seqLen) { seqIdx = -1; Serial.println(F("hotovo")); }
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      lineBuf[lineLen] = 0;
      if (lineLen) handleLine(lineBuf);
      lineLen = 0;
    } else if (lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    } else {
      lineLen = 0;
      Serial.println(F("ERR dlhy riadok"));
    }
  }
}

// ================= setup a loop =================
void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < 7; i++) { armed[i] = false; overrideUs[i] = 0; }
  centerAll();
  for (uint8_t a = 0; a < AX_COUNT; a++) smooth[a] = 0;

  Serial.println(F("Inicializacia: vieka otvorit, oci do stredu..."));
  int us[7];
  computeUs(us);
  for (uint8_t k = 0; k < 4; k++) {
    uint8_t i = START_ORDER[k];
    armServo(i);
    Serial.print(F("  servo ")); Serial.print(i + 1); Serial.print(F(" (")); Serial.print(SERVO_NAMES[i]);
    Serial.print(F(") = ")); Serial.print(us[i]); Serial.println(F(" us"));
    delay(START_DELAY_MS);
  }
  if (NECK_AUTO_START) {
    const uint8_t neck[3] = { IDX_YAW, IDX_NECK_A, IDX_NECK_B };
    for (uint8_t k = 0; k < 3; k++) { armServo(neck[k]); delay(START_DELAY_MS); }
    Serial.println(F("  krk zapnuty"));
  } else {
    Serial.println(F("  krk je vypnuty - zapni ho prikazom K 1 / K 2 / K 3 alebo K 4"));
  }
  lastCmdMs = lastLoopMs = millis();
  Serial.println(F("READY animatronicka hlava"));
  printHelp();

  // automaticka ukazka po zapnuti (zrusis ju lubovolnym prikazom, napr. C)
  if (AUTO_DEMO_MS > 0) {
    char a[] = "A";
    handleLine(a, true);
    seqNextMs = millis() + AUTO_DEMO_MS;
    Serial.print(F("ukazka A sa spusti o ")); Serial.print(AUTO_DEMO_MS / 1000); Serial.println(F(" s"));
  }
}

void loop() {
  readSerial();

  unsigned long now = millis();
  if (now - lastLoopMs < LOOP_MS) return;
  lastLoopMs = now;

  runSequence(now);

  if (testServo >= 0 && now - testStartMs >= TEST_PERIOD_MS * TEST_CYCLES) {
    testServo = -1;
    Serial.println(F("test hotovy"));
  }

  if (watchdogMs && !watchdogFired && now - lastCmdMs > watchdogMs) {
    centerAll();
    watchdogFired = true;
    Serial.println(F("CASOVAC: ziadny prikaz, navrat do stredu"));
  }

  float k = speedPct / 100.0f;
  for (uint8_t a = 0; a < AX_COUNT; a++) {
    if (isLid(a) && blinking[a - AX_LID_R]) {
      uint8_t sd = a - AX_LID_R;
      float pos;
      if (!blinkPosition(sd, now, pos)) { blinking[sd] = false; target[a] = blinkReturn[sd]; }
      smooth[a] = pos;
      continue;
    }
    float alpha = (isLid(a) ? ALPHA_LIDS : ALPHA_MOVE) * k;
    if (alpha > 1) alpha = 1;
    smooth[a] = target[a] * alpha + smooth[a] * (1 - alpha);
  }

  writeServos(now);

  if (debugStream && now - lastDebugMs >= 50) {
    lastDebugMs = now;
    for (uint8_t a = 0; a < AX_COUNT; a++) {
      Serial.print(smooth[a], 1);
      Serial.print(a < AX_COUNT - 1 ? ',' : '\n');
    }
  }
}
