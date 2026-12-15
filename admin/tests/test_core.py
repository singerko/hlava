import pytest

from hlava_admin.core import config
from hlava_admin.core.auth import hash_password, verify_password
from hlava_admin.core.db import DB
from hlava_admin.senses.sysstat import levels, parse_clock, parse_pmic, parse_throttled, parse_wireless
from hlava_admin.web.settings_schema import SettingError, validate

PMIC = """\
     3V7_WL_SW_A current(0)=0.00000000A
   VDD_CORE_A current(7)=1.48238000A
     3V7_WL_SW_V volt(8)=3.69720000V
   VDD_CORE_V volt(15)=0.89826530V
     EXT5V_V volt(24)=5.04778000V
"""


def test_password_roundtrip():
    h = hash_password("tajneheslo")
    assert verify_password("tajneheslo", h)
    assert not verify_password("zle", h)
    assert not verify_password("x", None)
    assert not verify_password("x", "nezmysel")


def test_settings_persist_and_merge(tmp_path):
    db = DB(tmp_path / "t.db")
    s = db.get_settings()
    assert s["volume"] == config.DEFAULT_SETTINGS["volume"]
    db.set_setting("volume", 55)
    db.set_setting("thresholds", {"cpu_temp_warn": 65})
    db.close()
    db2 = DB(tmp_path / "t.db")  # „reštart“
    s2 = db2.get_settings()
    assert s2["volume"] == 55
    assert s2["thresholds"]["cpu_temp_warn"] == 65
    assert s2["thresholds"]["cpu_temp_crit"] == config.DEFAULT_SETTINGS["thresholds"]["cpu_temp_crit"]
    with pytest.raises(KeyError):
        db2.set_setting("neexistuje", 1)


def test_devices_defaults_and_persist(tmp_path):
    db = DB(tmp_path / "t.db")
    d = db.get_devices()
    assert d["camera"]["enabled"] is True and d["mic0"]["enabled"] is False
    db.set_device_enabled("mic0", True)
    db.set_device_error("mic0", "chyba")
    db.close()
    d2 = DB(tmp_path / "t.db").get_devices()
    assert d2["mic0"]["enabled"] is True and d2["mic0"]["last_error"] == "chyba"


def test_parsers():
    assert parse_throttled("throttled=0x0")["now"] == []
    t = parse_throttled("throttled=0x50005")
    assert t["now"] == ["podpätie", "throttling"]
    assert t["since_boot"] == ["podpätie", "throttling"]
    p = parse_pmic(PMIC)
    assert p["ext5v"] == pytest.approx(5.048, abs=1e-3)
    assert p["watts"] == pytest.approx(1.48238 * 0.8982653, abs=0.01)
    assert parse_clock("frequency(0)=2400000000") == 2400
    wl = "Inter-| sta-|\n face | tus |\n wlan0: 0000   60.  -50.  -256 0 0 0 0 0 0\n"
    assert parse_wireless(wl) == -50


def test_levels():
    th = config.DEFAULT_SETTINGS["thresholds"]
    lv, alerts = levels({"cpu_temp": 82, "throttled": {"now": []}, "load": [1, 1, 1],
                         "power": {"ext5v": 4.7}, "hailo": {"temp": [50, 51]}}, th)
    assert lv["cpu_temp"] == "crit" and lv["ext5v"] == "warn" and lv["hailo_temp"] == "ok"
    assert len(alerts) == 2


def test_validate():
    assert validate("volume", 40) == 40
    assert validate("camera_rotation", 0) == 0
    with pytest.raises(SettingError):
        validate("camera_rotation", 90)
    with pytest.raises(SettingError):
        validate("volume", 101)
    with pytest.raises(SettingError):
        validate("detection", "áno")
    assert validate("thresholds", {"load_warn": 3}) == {"load_warn": 3.0}
    assert validate("camera_focus", -1) == -1.0          # auto
    assert validate("camera_focus", -0.3) == -1.0
    assert validate("camera_focus", 2.345) == 2.35
    with pytest.raises(SettingError):
        validate("camera_focus", 20)
    with pytest.raises(SettingError):
        validate("thresholds", {"zly": 1})


def test_parse_nms():
    import numpy as np

    from hlava_admin.senses.camera import LABELS_SK, parse_nms

    assert len(LABELS_SK) == 80
    out = [np.zeros((0, 5), np.float32) for _ in range(80)]
    out[0] = np.array([[0.1, 0.2, 0.5, 0.6, 0.9], [0.0, 0.0, 0.1, 0.1, 0.2]], np.float32)
    out[16] = np.array([[0.5, 0.5, 0.9, 0.8, 0.6]], np.float32)
    items = parse_nms(out)
    assert [i["label"] for i in items] == ["osoba", "pes"]
    x, y, w, h = items[0]["box"]
    assert (x, y) == (0.2, 0.1) and abs(w - 0.4) < 1e-4 and abs(h - 0.4) < 1e-4


def test_audio_meter_and_playback(monkeypatch):
    import time

    import numpy as np

    from hlava_admin.core import config as cfg
    from hlava_admin.senses import audio as A

    m = A.Meter()
    for _ in range(A.POINTS_PER_MSG):
        m.add(np.full(A.BLOCK, 0.5, np.float32))
    assert m.ready()
    d = m.take()
    assert d["rms_db"] == pytest.approx(-6.0, abs=0.1) and not d["clip"] and len(d["min"]) == 5

    monkeypatch.setattr(cfg, "SIMULATE", True)
    au = A.Audio(on_speaking=lambda v: None)
    au.subscribers = 1
    with pytest.raises(RuntimeError):
        au.play(np.zeros(10))           # reproduktor vypnutý
    au.set_volume(100)
    au.set_mic("mic0", True)            # generátor (simulácia)
    au.set_speaker(True)
    au.test_tone(0.3)
    time.sleep(0.4)
    d = au.drain()
    au.close()
    assert d and "mic0" in d["sources"] and "mic1" not in d["sources"]   # vypnutý kanál sa nespracúva
    assert "out" in d["sources"] and max(d["sources"]["out"]["max"]) > 0.1


def test_scene_basic_description():
    from hlava_admin.senses.scene import basic_description, detections_for_llm, where

    assert where([0.0, 0, 0.2, 1]) == "vľavo" and where([0.4, 0, 0.2, 1]) == "v strede" and where([0.8, 0, 0.2, 1]) == "vpravo"
    items = [
        {"label": "osoba", "score": 0.9, "box": [0.0, 0, 0.3, 1]},
        {"label": "váza", "score": 0.7, "box": [0.5, 0, 0.1, 0.2]},
        {"label": "váza", "score": 0.6, "box": [0.7, 0, 0.1, 0.2]},
    ]
    assert basic_description(items) == "V zábere je: 2× váza, osoba (vľavo)."
    assert basic_description([]).startswith("Nevidím")
    assert "- váza: 2× (v strede, vpravo)" in detections_for_llm(items)


def test_trim_sentences():
    from hlava_admin.senses.scene import trim_sentences
    assert trim_sentences("A man sits. A plant is green. There is a box. The squ") == "A man sits. A plant is green."
    assert trim_sentences("no dot here") == "no dot here"


def test_known_store_forget_rename_merge(tmp_path):
    import numpy as np
    from hlava_admin.core.db import DB
    from hlava_admin.senses.known import KnownStore, LearnError, Recognizer

    store = KnownStore(DB(tmp_path / "k.db"), tmp_path / "known")
    v = np.ones(128, np.float32) / np.sqrt(128)
    a = store.add_example("Martin", "person", "face", None, v, b"jpg")
    store.add_example("martin", "person", "face", None, v, b"jpg")        # rovnaké meno, iná veľkosť písmen
    b = store.add_example("Mato", "person", "face", None, v, b"jpg")
    assert [i["name"] for i in store.list()] == ["Martin", "Mato"]
    assert store.list(q="art")[0]["n"] == 2
    try:
        store.add_example("Martin", "object", "object", 41, np.ones(1280, np.float32), b"x")
        raise AssertionError("mal zlyhať")
    except LearnError:
        pass
    assert store.rename(b["item_id"], "MARTIN") == {"merged_into": a["item_id"]}   # zlúčenie
    assert store.list()[0]["n"] == 3 and store.count() == 1
    ex = store.list()[0]["examples"]
    for e in ex[:-1]:
        assert store.delete_example(e["id"])
    assert store.count() == 1
    assert store.delete_example(ex[-1]["id"]) and store.count() == 0       # posledný príklad = zabudnutie
    assert not (tmp_path / "known" / str(a["item_id"])).exists()
    # rozpoznávač: zabudnuté meno sa prestane používať
    c = store.add_example("Hrnček", "object", "object", 41, np.ones(1280, np.float32) / np.sqrt(1280), b"x")
    r = Recognizer(store, None)
    r._refresh()
    assert r._names[c["item_id"]][0] == "Hrnček"
    store.forget(c["item_id"])
    r._refresh()
    assert r._names == {} and not r.active()


def test_iou_crop():
    import numpy as np
    from hlava_admin.senses.known import crop, iou
    assert iou([0, 0, 0.5, 0.5], [0, 0, 0.5, 0.5]) == 1.0
    assert iou([0, 0, 0.1, 0.1], [0.5, 0.5, 0.1, 0.1]) == 0.0
    img = np.zeros((100, 200, 3), np.uint8)
    c, off = crop(img, [0.5, 0.5, 0.25, 0.5])
    assert c.shape[:2] == (50, 50) and off == (100, 50)


def test_secrets_and_llm_url(tmp_path, monkeypatch):
    import os
    from hlava_admin.core import config
    from hlava_admin.web.settings_schema import SettingError, validate
    monkeypatch.setattr(config, "SECRETS_PATH", tmp_path / "secrets.env")
    config.write_secret("LLM_API_KEY_GPU", "abc=1")
    assert config.read_secrets() == {"LLM_API_KEY_GPU": "abc=1"}
    assert oct(os.stat(config.SECRETS_PATH).st_mode & 0o777) == "0o600"
    config.write_secret("LLM_API_KEY_GPU", None)
    assert config.read_secrets() == {}
    assert validate("llm_sources", {"notebook": {"url": " http://192.168.0.22:8090/v1/ "}}) == \
        {"notebook": {"url": "http://192.168.0.22:8090/v1"}}
    assert validate("llm_sources", {"gpu": {"url": ""}}) == {"gpu": {"url": ""}}
    for bad in ("ftp://x", "192.168.0.5", "http://a b"):
        try:
            validate("llm_sources", {"notebook": {"url": bad}}); raise AssertionError(bad)
        except SettingError:
            pass
    try:
        validate("llm_source", "mars"); raise AssertionError("mars")
    except SettingError:
        pass
    config.write_secret("LLM_API_KEY_NOTEBOOK", "k1")
    s = {"llm_source": "notebook", "llm_sources": {"notebook": {"url": "http://n/v1", "model": "g"}}}
    assert config.llm_target(s) == ("http://n/v1", "g", "k1")


def test_corrections_examples(tmp_path):
    from hlava_admin.core.db import DB
    db = DB(tmp_path / "c.db")
    a = db.add_correction("scene", "EN1", "zlé1", "dobré1", "gemma")
    db.add_correction("scene", "", "zlé2", "dobré2", None)          # bez zdroja -> nie ako vzor
    c = db.add_correction("scene", "EN3", "zlé3", "dobré3", "gemma")
    assert [e["id"] for e in db.prompt_examples("scene", 5)] == [a, c]   # od najstaršej
    assert [e["id"] for e in db.prompt_examples("scene", 1)] == [c]
    db.set_correction_prompt(c, False)
    assert [e["id"] for e in db.prompt_examples("scene", 5)] == [a]
    assert len(db.list_corrections(q="dobré")) == 3 and db.delete_correction(a)


def test_chat_build_messages():
    from hlava_admin.core.chat import build_messages
    hist = [{"role": "user", "text": "Ahoj"}, {"role": "assistant", "text": "Ahoj, ako sa máš?"},
            {"role": "user", "text": "bez odpovede"}]
    scene = {"text": "Vidím muža pri rastline.", "translated": True, "text_en": "A man.",
             "known_visible": ["Martin"]}
    m = build_messages("Si Hlava.", hist, "Kto je pred tebou?", scene, turns=10)
    assert m[0]["role"] == "system" and "Martin" in m[-1]["content"] and "rastline" in m[-1]["content"]
    assert "Martin" not in m[0]["content"]          # meniaci sa kontext nie je v systéme (cache)
    assert [x["role"] for x in m] == ["system", "user", "assistant", "user"]
    assert m[-1]["content"].startswith("bez odpovede\n[Čas:") and "[Kamera:" in m[-1]["content"] and m[-1]["content"].endswith("Kto je pred tebou?")   # dve otázky za sebou spojené
    # orezanie kontextu: 1 výmena + nová otázka, začína sa otázkou
    m = build_messages("S", hist[:2] * 3, "Q", None, turns=1)
    assert [x["role"] for x in m] == ["system", "user", "assistant", "user"]
    # chybný popis scény sa do kontextu nedáva
    assert "[Kamera:" not in build_messages("S", [], "Q", {"text": "x", "error": "zlyhal"})[-1]["content"]


def test_llm_is_external():
    from hlava_admin.core.llm import is_external
    assert not is_external("http://127.0.0.1:8090/v1")
    assert not is_external("http://192.168.0.22:8090/v1")
    assert not is_external("http://hlava.local:8090/v1")
    assert is_external("https://api.openai.com/v1")
    assert is_external("http://8.8.8.8/v1")


def test_chat_history_db(tmp_path):
    db = DB(tmp_path / "h.db")
    c = db.current_conversation()
    assert db.new_conversation() == c            # prázdny rozhovor sa nezakladá znova
    db.add_message(c, "user", "Čo vidíš?")
    db.add_message(c, "assistant", "Vidím teba.", model="gemma", latency_ms=1200)
    assert [m["role"] for m in db.messages(c)] == ["user", "assistant"]
    assert db.messages(c, limit=1)[0]["role"] == "assistant"
    c2 = db.new_conversation()
    assert c2 != c and DB(tmp_path / "h.db").current_conversation() == c2    # prežije reštart
    items = db.list_conversations()
    assert [i["id"] for i in items] == [c] and items[0]["title"] == "Čo vidíš?" and items[0]["n"] == 2
    assert db.list_conversations("teba")[0]["id"] == c and not db.list_conversations("nič")
    assert db.delete_conversation(c) and not db.messages(c) and not db.delete_conversation(c)


def test_chat_examples_in_prompt():
    from hlava_admin.core.chat import build_messages
    ex = [{"source": "Čo vidíš?", "corrected": "Vidím muža v bielom svetríku."}]
    m = build_messages("Si Hlava.", [], "Čo vidíš teraz?", None, examples=ex)
    assert "bielom svetríku" in m[0]["content"] and len(m) == 2


def test_chat_names_and_validation():
    from hlava_admin.core.chat import build_messages
    m = build_messages("Prompt.", [], "Ako sa voláš?", None, head_name="Robo", user_name="Martin")
    assert "meno je Robo" in m[0]["content"] and "Martin" in m[0]["content"]
    assert validate("head_name", "  Robo   Hlava ") == "Robo Hlava"
    with pytest.raises(SettingError):
        validate("head_name", " ")
    assert validate("user_name", "") == ""



def test_chat_camera_off_and_stale():
    from hlava_admin.core.chat import scene_context
    sc = {"text": "Vidím muža.", "translated": True, "text_en": "A man.", "known_visible": ["Martin"]}
    off = scene_context({**sc, "camera_on": False})
    assert "vypnutá" in off and "muža" not in off and "Martin" not in off
    assert scene_context({**sc, "camera_on": True, "age_s": 20}).startswith("Práve vidíš")
    assert scene_context({**sc, "camera_on": True, "age_s": 600}).startswith("Pred 10 min")


def test_image_quality_states():
    import numpy as np
    from hlava_admin.senses.scene import image_quality
    from hlava_admin.core.chat import scene_context
    rng = np.random.default_rng(0)
    assert image_quality(np.zeros((90, 160, 3), np.uint8))["state"] == "covered"
    assert image_quality(np.full((90, 160, 3), 255, np.uint8))["state"] == "overexposed"
    assert image_quality(np.full((90, 160, 3), 128, np.uint8))["state"] == "flat"
    noise = rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)
    assert image_quality(noise)["state"] == "ok"
    ctx = scene_context({"text": "Vidím muža.", "camera_on": True, "image": image_quality(np.zeros((90, 160, 3), np.uint8))})
    assert "zakrytá" in ctx and "muža" not in ctx


def test_chat_strips_repeated_intro():
    from hlava_admin.core.chat import build_messages, strip_intro
    assert strip_intro("Volám sa Hlava. 2 + 7 je 9.", "Hlava") == "2 + 7 je 9."
    assert strip_intro("Som Hlava, rada pomôžem.", "Hlava") == "Rada pomôžem."
    assert strip_intro("Hlavné mesto je Bratislava.", "Hlava") == "Hlavné mesto je Bratislava."
    hist = [{"role": "user", "text": "kto si?"}, {"role": "assistant", "text": "Som Hlava, robotická hlava."},
            {"role": "user", "text": "koľko je 2+7?"}, {"role": "assistant", "text": "Volám sa Hlava. Deväť."}]
    m = build_messages("S", hist, "Q", head_name="Hlava")
    assert m[2]["content"].startswith("Som Hlava") and m[4]["content"] == "Deväť."


def test_chat_time_in_context():
    from datetime import datetime
    from hlava_admin.core.chat import build_messages, now_text
    assert now_text(datetime(2026, 12, 10, 9, 5)) == "štvrtok 10. decembra 2026, 9:05"
    m = build_messages("S", [], "Koľko je hodín?", None, now=datetime(2026, 12, 10, 9, 5))
    assert "[Čas: štvrtok 10. decembra 2026, 9:05]" in m[-1]["content"]


def test_reminders_parse_and_hide():
    from datetime import datetime
    from hlava_admin.core.chat import extract_reminders, fill_time, visible_text
    t = 'Dobre. <pripomienka sekundy="60">Práve nastalo: {čas}</pripomienka>'
    assert extract_reminders(t) == ("Dobre.", [(60, "Práve nastalo: {čas}")])
    assert all("<" not in visible_text(t[:i]) for i in range(len(t) + 1))
    assert visible_text("3 < 5 a 6 > 2") == "3 < 5 a 6 > 2"
    assert extract_reminders("Bez značky.") == ("Bez značky.", [])
    assert fill_time("Je {čas}.", datetime(2026, 1, 1, 9, 7)) == "Je 9:07."


def test_wants_reminder():
    from hlava_admin.core.chat import wants_reminder
    assert wants_reminder("o 5 minút mi povedz, že špagety sú dovarené")
    assert wants_reminder("pripomeň mi to neskôr")
    assert wants_reminder("o minutu mi povedz cas")
    assert not wants_reminder("koľko je 5 + 5?")
    assert not wants_reminder("aká omáčka je najlepšia?")


def test_failed_reminders_pruned_from_context():
    from hlava_admin.core.chat import build_messages
    hist = [{"role": "user", "text": "o 20 sekúnd mi povedz ahoj"}, {"role": "assistant", "text": "Dobre, počkám."},
            {"role": "user", "text": "o minútu mi povedz čau"},
            {"role": "assistant", "text": 'Dobre. <pripomienka sekundy="60">Čau</pripomienka>'}]
    m = build_messages("S", hist, "Q")
    assert "počkám" not in str(m[1:]) and "pripomienka sekundy" in str(m[1:]) and len(m) == 4


def test_reminder_absolute_time():
    from datetime import datetime
    from hlava_admin.core.chat import extract_reminders, wants_reminder
    now = datetime(2026, 12, 10, 12, 4, 30)
    assert extract_reminders('Dobre. <pripomienka cas="12:06">Choď na obed.</pripomienka>', now)[1] == [(90, "Je {čas}, choď na obed.")]
    assert extract_reminders('<pripomienka cas="8:00">Vstávaj</pripomienka>', now)[1][0][0] == 71730   # zajtra ráno (19 h 55 min 30 s)
    assert extract_reminders('<pripomienka cas="25:00">x</pripomienka>', now)[1] == []
    assert wants_reminder("povedz mi o 12:06 že mám ísť na obed") and wants_reminder("zobuď ma o tretej")


def test_reminders_persist(tmp_path):
    db = DB(tmp_path / "r.db")
    rid = db.add_reminder(1000.0, "Obed")
    assert [r["text"] for r in DB(tmp_path / "r.db").pending_reminders()] == ["Obed"]   # po reštarte
    db.finish_reminder(rid)
    assert db.pending_reminders() == []


def test_reminder_duplicates_and_delete(tmp_path):
    db = DB(tmp_path / "d.db")
    a = db.add_reminder(1000.0, "Choď na obed")
    b = db.add_reminder(1030.0, "choď  na obed")       # rovnaký text, o 30 s
    c = db.add_reminder(5000.0, "Choď na obed")         # iný čas – nie duplicita
    assert db.duplicate_reminders() == [b]
    assert db.delete_reminder(b) and not db.delete_reminder(b)
    assert [r["id"] for r in db.list_reminders()["pending"]] == [a, c]


def test_reminder_says_time():
    from hlava_admin.core.chat import elapsed_text, extract_reminders, fill_time
    from datetime import datetime
    assert elapsed_text(20) == "Prešlo 20 sekúnd" and elapsed_text(60) == "Prešla minúta"
    assert elapsed_text(180) == "Prešli 3 minúty" and elapsed_text(5400) == "Prešla hodina a 30 minút"
    r = extract_reminders('Dobre. <pripomienka sekundy="20">Skontroluj špagety.</pripomienka>')[1]
    assert r == [(20, "Prešlo 20 sekúnd, skontroluj špagety.")]
    r = extract_reminders('<pripomienka cas="12:10">Choď na obed.</pripomienka>', datetime(2026, 1, 1, 12, 0))[1]
    assert fill_time(r[0][1], datetime(2026, 1, 1, 12, 10)) == "Je 12:10, choď na obed."


def test_camera_only_for_visual_questions():
    from hlava_admin.core.chat import asks_visual, build_messages, strip_camera
    off = {"camera_on": False}
    assert "[Kamera:" in build_messages("S", [], "Čo vidíš?", off)[-1]["content"]
    assert "[Kamera:" in build_messages("S", [], "Kto je pri tebe?", off)[-1]["content"]
    q = "Ak by si si mala vybrať, implementovala by si najprv zrak, sluch alebo zvukový výstup?"
    assert "[Kamera:" not in build_messages("S", [], q, off)[-1]["content"]
    assert not asks_visual("aký režim je v Číne?") and not asks_visual("koľko je hodín?")
    assert asks_visual("aký mám sveter? aká je jeho farba") and asks_visual("vidis ma?")
    assert strip_camera("Kamera je vypnutá, takže nevidím nič. Zvolila by som zvukový výstup.") == \
        "Zvolila by som zvukový výstup."
    hist = [{"role": "user", "text": "aký režim je v Číne?"},
            {"role": "assistant", "text": "Prepáč, keďže je vypnutá moja kamera, neviem. Čína je štát."}]
    assert "kamera" not in build_messages("S", hist, "Q")[2]["content"]


def test_web_helpers(tmp_path):
    from hlava_admin.core import web
    from hlava_admin.core.chat import build_messages, refers_back, web_off_context
    assert web.find_url("o čom je tu? https://www.sme.sk/a/b-c.") == "https://www.sme.sk/a/b-c"
    assert web.find_url("bez odkazu") is None
    t, body = web.html_to_text("<html><title>T</title><nav>Menu položka jedna dva tri štyri päť</nav><article>"
                               "<h1>Nadpis článku je tu</h1><p>" + "Prvý odstavec textu. " * 30 + "</p>"
                               "<script>alert(1)</script></article></html>")
    assert t == "T" and body.startswith("Nadpis článku je tu") and "Menu" not in body and "alert" not in body
    with pytest.raises(web.WebError):
        web._public_host("127.0.0.1")
    with pytest.raises(web.WebError):
        web._public_host("192.168.0.209")
    assert web.ASKS_SEARCH.search("nájdi mi na internete recept") and not web.ASKS_SEARCH.search("koľko je hodín")
    assert refers_back("vráť mi prvý odstavec článku")
    m = build_messages("S", [], "o čom je https://x.sk/a", web=web_off_context("obsah odkazu"))
    assert "internet máš teraz vypnutý" in m[-1]["content"] and "Internet …" in m[0]["content"]
    db = DB(tmp_path / "w.db")
    c = db.current_conversation()
    mid = db.add_message(c, "assistant", "x", sources=[{"url": "https://a.sk", "title": "A"}])
    assert '"https://a.sk"' in db.get_message(mid)["sources"]


def test_search_fallback_query():
    from hlava_admin.core.chat import STRONG_SEARCH, fallback_query
    q = "najdi mi na internete dobry recept na spagety a vrat mi postup"
    assert STRONG_SEARCH.search(q) and fallback_query(q) == "dobry recept na spagety"
    assert not STRONG_SEARCH.search("máš prístup na internet?")


def test_brave_search_parse(monkeypatch):
    import asyncio
    import httpx
    from hlava_admin.core import web
    data = {"web": {"results": [{"title": "Recept <strong>špagety</strong>", "url": "https://a.sk/r",
                                 "description": "Uvar <strong>cestoviny</strong>.", "extra_snippets": ["Suroviny: 400 g"]},
                                {"title": "zlé", "url": "javascript:x", "description": ""}]}}
    seen = {}

    def handler(req):
        seen["key"] = req.headers.get("x-subscription-token")
        return httpx.Response(200, json=data)
    real = httpx.AsyncClient
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    res = asyncio.run(web.search("špagety", key="K123"))
    assert seen["key"] == "K123"
    assert res == [{"url": "https://a.sk/r", "title": "Recept špagety", "snippet": "Uvar cestoviny. Suroviny: 400 g"}]


def test_meta_blocks_hidden():
    from hlava_admin.core.chat import build_messages, extract_reminders, visible_text
    t = "Ahoj! Ako sa máš? [Kamera: Vidím obytnú miestnosť s pohovkou.]"
    assert extract_reminders(t)[0] == "Ahoj! Ako sa máš?"
    assert all("[" not in visible_text(t[:i]) and "Vidím" not in visible_text(t[:i]) for i in range(len(t) + 1))
    assert visible_text("Pole [1, 2] je ok") == "Pole [1, 2] je ok"
    hist = [{"role": "user", "text": "ahoj"}, {"role": "assistant", "text": t}]
    assert "Kamera" not in build_messages("S", hist, "Q")[2]["content"]


def test_stray_bracket_removed():
    from hlava_admin.core.chat import build_messages, extract_reminders, visible_text
    assert extract_reminders("Je 14:46.]")[0] == "Je 14:46."
    assert visible_text("Je to 131.]") == "Je to 131."
    assert visible_text("Pole [1, 2] je ok") == "Pole [1, 2] je ok"
    hist = [{"role": "user", "text": "ahoj"},
            {"role": "assistant", "text": "Ahoj, som Hlava. [Kamera: Vidím obytnú miestnosť s pohovkou a stolom.]"},
            {"role": "user", "text": "5+5"}, {"role": "assistant", "text": "Je to 10.]"}]
    m = build_messages("S", hist, "Q")
    assert "]" not in m[2]["content"] and m[4]["content"] == "Je to 10."


def test_answer_only_meta_block():
    from hlava_admin.core.chat import build_messages, extract_reminders
    t = "[Kamera: Vidím prázdnu miestnosť. Nemám informácie o polohe Maťka.]"
    assert extract_reminders(t)[0] == "Vidím prázdnu miestnosť. Nemám informácie o polohe Maťka."
    hist = [{"role": "user", "text": "kde je Maťko?"}, {"role": "assistant", "text": t},
            {"role": "user", "text": "5+5"}, {"role": "assistant", "text": "10."}]
    m = build_messages("S", hist, "Q")
    assert [x["role"] for x in m] == ["system", "user", "assistant", "user"] and "Maťk" not in str(m)


def test_correction_updates_history(tmp_path):
    db = DB(tmp_path / "c.db")
    c = db.current_conversation()
    db.add_message(c, "user", "čo robí Martin?")
    a = db.add_message(c, "assistant", "Martin grca.")
    db.add_message(c, "user", "a teraz?")
    b = db.add_message(c, "assistant", 'Martin grca. <pripomienka sekundy="60">x</pripomienka>')
    assert db.correct_answers(a, "Martin grca.", "Martin grcá.") == 2
    assert db.get_message(a)["text"] == "Martin grcá."
    assert db.get_message(b)["text"].startswith("Martin grcá. <pripomienka")


def test_motion_commands_and_parsing():
    from hlava_admin.senses.motion import Motion, valid_cmd
    for c in ["Y 30", "Y -100", "N 20", "T -15", "E 50", "L 50", "LL 100", "LR 0", "P 20 10 0 35 0", "B", "BL",
              "BR", "A", "G", "R", "C", "?", "H", "K 0", "K 4", "S 100", "W 1000", "D 1", "X 2 200", "U 2 1550"]:
        assert valid_cmd(c), c
    for c in ["Y", "Y 30; K 0", "Z 1", "K 5", "U 8 1500", "", "P 1 2 3"]:
        assert not valid_cmd(c), c
    m = Motion()
    for line in ["Inicializacia: vieka otvorit, oci do stredu...", "READY animatronicka hlava",
                 "zapnute servo 1 (krk otacanie) = 1500 us", "ciel  Y=30 N=0 T=-15 E=0 LR=0 LL=0",
                 "  servo 2 D5 krk A: 1500 us", "  servo 3 D6 krk B: vypnute"]:
        m._line(line)
    assert m.ready and m.neck == [True, True, False] and m.targets["Y"] == 30 and m.targets["T"] == -15
    m._track("P 1 2 3 4 50")
    assert m.targets["LL"] == 50 and m.targets["E"] == 4
    m._line("serva krku vypnute")
    assert m.neck == [False, False, False]
    assert m.send("Y 10")["ok"] is False                     # nepripojené


def test_chat_moves_mapping():
    from hlava_admin.core import moves
    nf = {"Y": False, "E": False, "T": False, "lids": False}
    a = [{"typ": "pozri", "vodorovne": "vlavo", "zvisle": "hore", "miera": "normalne"}]
    # ľavá hlavy = pravá človeka (kladná hodnota vo widgete) -> bez ⇄ Arduino dostane zápornú; jeden P príkaz
    assert moves.to_commands(a, nf) == [("P -40 0 100 -60 {L}", 1.0)]        # vľavo hore = pravá noha ako vpravo dole
    assert moves.to_commands(a, {**nf, "Y": True, "E": True}) == [("P 40 0 100 60 {L}", 1.0)]
    assert moves.to_commands([{"typ": "pozri", "vodorovne": "vpravo", "zvisle": "dole"}], nf) == [("P 40 0 100 60 {L}", 1.0)]
    assert moves.to_commands([{"typ": "pozri", "vodorovne": "vpravo", "zvisle": "hore"}], nf) == [("P 40 0 -100 60 {L}", 1.0)]
    assert moves.to_commands([{"typ": "pozri", "vodorovne": "stred", "zvisle": "dole"}], nf) == [("P 0 100 0 0 {L}", 1.0)]
    assert moves.to_commands([{"typ": "zmurkni", "oko": "lave"}], nf) == [("BR", 0.5)]
    assert moves.to_commands([{"typ": "zmurkni", "oko": "lave"}], {**nf, "lids": True}) == [("BL", 0.5)]
    assert moves.to_commands([{"typ": "vieka", "stav": "prizmur"}, {"typ": "stred"}], nf) == [("L 55", 0.4), ("C", 0.3)]
    assert all(moves.to_commands([{"typ": t}], nf) for t in ("prikyvni", "pokrut", "rozhliadni"))
    assert moves.parse_actions('```json\n{"akcie": [{"typ": "stred"}]}\n```') == [{"typ": "stred"}]
    assert moves.parse_actions("nič") == [] and moves.to_commands([{"typ": "lietaj"}], nf) == []
    assert moves.wants_motion("pozri vľavo hore") and not moves.wants_motion("koľko je hodín?")
    from hlava_admin.senses.motion import valid_cmd
    for t in ("pozri", "zmurkni", "vieka", "naklon", "prikyvni", "pokrut", "stred", "rozhliadni", "ukazka"):
        for c, _ in moves.to_commands([{"typ": t, "vodorovne": "vpravo", "zvisle": "dole", "smer": "vlavo"}], nf):
            assert valid_cmd(c.replace("{L}", "0")), c


# ---------- zdroje informácií (MCP): počasie ----------
def test_tools_candidates_and_followup():
    from hlava_admin.core import tools
    on = {"pocasie": True}
    assert tools.candidates("aké bude dnes počasie?", [], on) == ["pocasie"]
    assert tools.candidates("Bude cez víkend v Paríži pršať?", [], on) == ["pocasie"]
    assert tools.candidates("koľko je 5+19?", [], on) == []
    assert tools.candidates("aké bude počasie?", [], {"pocasie": False}) == []
    hist = [{"role": "user", "text": "aké je počasie v Bratislave?"}, {"role": "assistant", "text": "Jasno."}]
    assert tools.candidates("a zajtra?", hist, on) == ["pocasie"]
    assert tools.candidates("a v Košiciach?", hist, on) == ["pocasie"]
    assert tools.candidates("kto si?", hist, on) == []


def test_tools_plan_parse_and_when():
    from datetime import date, datetime
    from hlava_admin.core import tools
    fri = date(2026, 12, 11)                       # piatok
    t = {"name": "predpoved", "description": "počasie",
         "schema": {"properties": {"miesto": {}, "od": {}, "do": {}}}}
    avail = [("pocasie", t)]
    assert tools.parse_plan('{"nastroj": "pocasie.predpoved", "argumenty": {"miesto": "Paríž", '
                            '"kedy": "vikend", "zle": 1}}', avail, fri) == \
        ("pocasie", "predpoved", {"miesto": "Paríž", "od": "2026-12-12", "do": "2026-12-13"})
    assert tools.parse_plan('```json\n{"nastroj": "predpoved", "argumenty": {"kedy": "dnes"}}\n```', avail, fri) == \
        ("pocasie", "predpoved", {})
    assert tools.parse_plan('{"nastroj": "predpoved", "argumenty": {"od": "2030-01-01", "kedy": "zajtra"}}',
                            avail, fri)[2] == {"od": "2026-12-12", "do": "2026-12-12"}
    # deň z otázky má prednosť pred modelom (malý model dal na „víkend“ len sobotu)
    assert tools.parse_plan('{"nastroj": "predpoved", "argumenty": {"miesto": "Paríž", "kedy": "sobota"}}', avail,
                            fri, question="aké bude počasie cez víkend v Paríži?")[2]["do"] == "2026-12-13"
    assert tools.parse_plan('{"nastroj": "predpoved", "argumenty": {"kedy": "zajtra"}}', avail, fri,
                            question="a vo Viedni?")[2] == {"od": "2026-12-12", "do": "2026-12-12"}
    w = tools.when_from_text
    assert w("bude cez víkend pršať?") == "vikend" and w("a pozajtra?") == "pozajtra"
    assert w("budúci týždeň v Prahe") == "buduci_tyzden" and w("v pondelok") == "pondelok"
    assert w("aká je teraz teplota") == "dnes" and w("a vo Viedni?") is None
    assert tools.parse_plan('{"nastroj": null}', avail) is None
    assert tools.parse_plan("neviem", avail) is None
    assert tools.parse_plan('{"nastroj": "iny.nastroj", "argumenty": {}}', avail) is None
    r = lambda w, d=fri: tools.resolve_when(w, d)   # noqa: E731
    assert r("dnes") is None and r("") is None and r("hocikedy") is None
    assert r("pozajtra") == (date(2026, 12, 13),) * 2
    assert r("víkend") == (date(2026, 12, 12), date(2026, 12, 13))
    assert r("vikend", date(2026, 12, 12)) == (date(2026, 12, 12), date(2026, 12, 13))   # v sobotu tento
    assert r("vikend", date(2026, 12, 13)) == (date(2026, 12, 13),) * 2                  # v nedeľu len dnes
    assert r("pondelok") == (date(2026, 12, 14),) * 2 and r("piatok") == (fri, fri)
    assert r("nedeľa") == (date(2026, 12, 13),) * 2
    assert r("buduci_tyzden") == (date(2026, 12, 14), date(2026, 12, 20))
    assert r("tento_tyzden") == (fri, date(2026, 12, 13))
    assert r("2026-12-24") == (date(2026, 12, 24),) * 2
    msgs = tools.plan_messages("počasie cez víkend v Paríži", [], avail, "Bratislava", datetime(2026, 12, 11, 9))
    c = msgs[0]["content"]
    assert "Bratislava" in c and "pocasie.predpoved" in c and "kedy" in c and "Dnes je piatok" in c
    assert "od" not in c.split("argumenty:")[1].split(")")[0]


def test_weather_format_and_ranges():
    from datetime import date
    from hlava_admin.mcp_servers import pocasie as p
    today = date(2026, 12, 11)
    assert p.day_range(None, None, today) == (today, today)
    assert p.day_range("2026-12-13", "2026-12-12", today) == (date(2026, 12, 12), date(2026, 12, 13))
    assert p.day_range("zajtra", None, today) == (date(2026, 12, 12),) * 2
    with pytest.raises(p.WeatherError):
        p.day_range("2026-12-01", None, today)
    with pytest.raises(p.WeatherError):
        p.day_range("2027-02-01", None, today)
    with pytest.raises(p.WeatherError):
        p.day_range("budúci rok", None, today)
    data = {"current": {"time": "2026-12-11T12:45", "temperature_2m": 5.4, "apparent_temperature": -0.6,
                        "weather_code": 1, "wind_speed_10m": 23.8, "relative_humidity_2m": 58, "precipitation": 0},
            "daily": {"time": ["2026-12-11", "2026-12-12", "2026-12-13"], "weather_code": [61, 3, 71],
                      "temperature_2m_min": [2.1, -1.2, -3], "temperature_2m_max": [8, 4.4, 0.2],
                      "precipitation_sum": [5.6, 0, 1.25], "precipitation_probability_max": [100, 10, 60],
                      "wind_speed_10m_max": [32, 10, 12]}}
    place = {"name": "Bratislava", "admin1": "Bratislavský", "country": "Slovensko"}
    txt = p.format_forecast(place, data, today, today, today)
    assert "Miesto: Bratislava, Bratislavský, Slovensko." in txt
    assert "Teraz (12:45): 5 °C (pocitovo −1 °C), prevažne jasno" in txt
    assert "piatok 11. 12. (dnes): slabý dážď, 2 až 8 °C, zrážky 5,6 mm (pravdepodobnosť 100 %)" in txt
    assert "sobota" not in txt
    wk = p.format_forecast(place, data, date(2026, 12, 12), date(2026, 12, 13), today)
    assert "Teraz" not in wk and "sobota 12. 12. (zajtra): zamračené, −1 až 4 °C" in wk
    assert "nedeľa 13. 12. (pozajtra): slabé sneženie" in wk and "zrážky 1,2 mm" in wk
    assert p.describe(999) == "neznáme počasie" and p.describe(None) == "neznáme počasie"


def test_tools_settings_validation():
    assert validate("tools", {"pocasie": False}) == {"pocasie": False}
    assert validate("home_location", "  Banská   Bystrica ") == "Banská Bystrica"
    for k, v in (("tools", {"nic": True}), ("tools", {"pocasie": "ano"}), ("home_location", ""),
                 ("home_location", "x" * 81)):
        with pytest.raises(SettingError):
            validate(k, v)


def test_mcp_weather_server_lists_tool():
    """Skutočné spustenie MCP servera (stdio) a zoznam nástrojov – bez siete."""
    import asyncio
    from hlava_admin.core import tools

    async def run():
        hub = tools.Hub()
        try:
            return await hub.tools("pocasie")
        finally:
            await hub.close()
    tl = asyncio.run(run())
    assert [t["name"] for t in tl] == ["predpoved"]
    assert {"miesto", "od", "do"} <= set(tl[0]["schema"]["properties"])


def test_detail_answers_and_search_link():
    from urllib.parse import unquote_plus
    from hlava_admin.core import chat as c
    for q in ("povedz mi dobrý recept na bolonské špagety", "ako sa uvarí guláš?", "ako zapojiť servo do Arduina?",
              "daj mi postup na výmenu žiarovky", "ako upiecť chlieb"):
        assert c.wants_detail(q), q
    for q in ("koľko je 3+4?", "aké bude počasie?", "kto si?", "ako sa máš?"):
        assert not c.wants_detail(q), q
    link = c.search_link("povedz mi dobrý recept na bolonské špagety")
    assert link["kind"] == "search" and link["url"].startswith("https://www.google.com/search?q=")
    assert unquote_plus(link["url"].split("q=")[1]) == "recept bolonské špagety"
    assert unquote_plus(c.search_link("ako zapojiť servo do Arduina?")["url"].split("q=")[1]) == \
        "zapojiť servo do Arduina postup"
    hint = c.detail_hint("recept na guláš")
    assert hint.startswith("[Pokyn:") and "suroviny" in hint and "neplatí" in hint
    assert "suroviny" not in c.detail_hint("ako zapojiť servo")
    assert c.strip_meta(hint + " Text odpovede") .strip() == "Text odpovede"
    msgs = c.build_messages("Odpovedaj stručne.", [], "recept na guláš", detail=hint)
    assert hint in msgs[-1]["content"] and msgs[-1]["content"].endswith("recept na guláš")


def test_guide_navigation():
    from hlava_admin.core import guide as g
    recipe = ("Suroviny:\n\n- špagety 250 g\n- **cibuľa** 1 ks\n- paradajky 400 g\n\nPostup:\n\n"
              "1. Cibuľu nakrájaj a orestuj 5 minút.\n2. Pridaj paradajky a duś 30 minút.\n"
              "3. Špagety var 10–12 minút al dente, sceď a premiešaj s olejom.\n\nTipy:\n\n"
              "1. Pridaj bazalku.\n- Parmezán na posypanie.")
    items, steps = g.parse_steps(recipe)
    assert items == ["špagety 250 g", "cibuľa 1 ks", "paradajky 400 g"]
    assert steps == ["Cibuľu nakrájaj a orestuj 5 minút.", "Pridaj paradajky a duś 30 minút.",
                     "Špagety var 10–12 minút al dente, sceď a premiešaj s olejom."]
    hist = [{"role": "user", "text": "recept"}, {"role": "assistant", "text": recipe},
            {"role": "user", "text": "díky"}, {"role": "assistant", "text": "Nemáš za čo."}]
    assert g.find_plan(hist) == ("recept", items, steps) and g.find_plan(hist[2:]) is None
    hist2 = [{"role": "user", "text": "povedz mi dobrý recept na bolonské špagety"}] + hist[1:2]
    assert g.find_plan(hist2)[0] == "bolonské špagety"
    flat = " ".join(recipe.split())                    # staršie odpovede uložené v jednom riadku
    assert g.parse_steps(flat) == (items, steps)
    from hlava_admin.core.chat import extract_reminders
    kept = extract_reminders(recipe + " [Čas: piatok]")[0]   # odstránenie bloku nesmie zliať riadky
    assert kept.count("\n") >= 8 and g.parse_steps(kept) == (items, steps)
    c = g.control
    assert c("poďme na to, naviguj ma", None) == "start" and c("aké je počasie?", None) is None
    gd = g.Guide(items, steps)
    t = gd.begin()
    assert "postup má 3 kroky" in t and "Najprv si priprav: špagety 250 g, cibuľa 1 ks" in t
    for q in ("mám", "hotovo", "Mám to.", "ok", "a ďalej?", "pokračuj", "čo ďalej?"):
        assert c(q, gd) == "next", q
    for q in ("omáčka mi vrie, čo ďalej?", "mám cesto a plnku. čo ďalej"):   # opis stavu – krok určí model
        assert c(q, gd) == "position", q
    for q in ("mám zemiaky, cibuľu, mlieko. Čo ešte tam bolo?", "mám zemiaky, čo ešte?", "koľko soli tam dám?",
              "čím nahradím víno?", "nemám paradajky, čo teraz?", "nemám parmezán, môžem použiť nejakú náhradu?",
              "mám len ementál, viem ho použiť?"):
        assert c(q, gd) is None, q
    assert c("zopakuj", gd) == "repeat" and c("krok späť", gd) == "back" and c("koniec", gd) == "stop"
    assert gd.next().startswith("Začnime: Cibuľu")
    assert gd.next().startswith("Pridaj paradajky") and gd.back().startswith("Začnime: Cibuľu")
    gd.next()
    assert gd.next().startswith("A posledný krok: ") and not gd.done
    assert gd.next().startswith("Hotovo") and gd.done
    assert c("mám", gd) is None                       # po konci už „mám“ nie je povel
    gd2 = g.Guide(items, steps)
    gd2.begin(); gd2.next(); gd2.next()
    ctx = g.context(gd2)
    assert "pri kroku 2 z 3" in ctx and "2. Pridaj paradajky a duś 30 minút.  <- TERAZ" in ctx
    assert "Suroviny/pomôcky: špagety 250 g; cibuľa 1 ks; paradajky 400 g" in ctx and "bazalku" not in ctx
    from hlava_admin.core.chat import strip_meta
    assert strip_meta(ctx + " Odpoveď").strip() == "Odpoveď"
    assert g.Guide([], ["a", "b", "c", "d", "e"]).begin().startswith("Dobre, poďme na to, postup má 5 krokov. Začnime: a.")


def test_guide_multiday_resume(tmp_path):
    import time
    from hlava_admin.core import guide as g
    from hlava_admin.core.db import DB
    steps = ["Uplet cesto a zabaľ ho do fólie.", "Nechaj cesto cez noc v chladničke.", "Uvar plnku a nechaj vychladnúť.",
             "Upeč korpus 25 minút pri 180 °C.", "Natri korpus plnkou."]
    gd = g.Guide(["múka 300 g", "maslo 200 g"], steps, title="orechová torta")
    gd.begin(); gd.next()
    t = gd.next()
    assert t.startswith("Nechaj cesto cez noc") and "povedz pokračujeme" in t   # čakací krok
    # uloženie a návrat na druhý deň (aj po reštarte, v inom rozhovore)
    db = DB(tmp_path / "t.db")
    gd.id = db.save_guide({"title": gd.title, "items": gd.items, "steps": gd.steps})
    db.update_guide(gd.id, gd.i)
    back = g.Guide.from_row(db.active_guide())
    assert (back.title, back.i, back.steps, back.awaiting) == ("orechová torta", 1, steps, False)
    later = back.updated + 20 * 3600
    c = g.control
    assert c("robím tú orechovú tortu a cesto už mám odležané", back, later) == "position"
    assert c("hotovo", back, later) == "position"              # po noci nie slepo ďalší krok
    assert c("hotovo", back, back.updated + 60) == "next"
    assert c("pokračujeme", back, later) == "position"
    assert c("koľko cukru do plnky?", back, later) is None
    msgs = g.position_messages(back, "cesto už mám odležané")
    assert "3. Uvar plnku" in msgs[0]["content"] and "Naposledy bol pri kroku 2" in msgs[0]["content"]
    assert g.parse_position('{"krok": 3, "otazka": null}', back) == (2, None)
    assert g.parse_position('{"krok": null, "otazka": "Máš už plnku, alebo ju ideme robiť?"}', back) == \
        (None, "Máš už plnku, alebo ju ideme robiť?")
    assert g.parse_position('{"krok": 99}', back) == (None, None) and g.parse_position("neviem", back) == (None, None)
    # hlava sa spýtala -> ďalšia veta je odpoveď (ide modelu), „koniec“ stále funguje
    db.update_guide(back.id, back.i, awaiting=True, question="Máš už plnku, alebo ju ideme robiť?")
    asked = g.Guide.from_row(db.active_guide())
    assert asked.awaiting and c("ideme ju robiť", asked) == "position" and c("koniec", asked) == "stop"
    assert "Hlava sa spýtala: Máš už plnku" in g.position_messages(asked, "ideme ju robiť")[1]["content"]
    asked.i = 2
    assert g.resume_text(asked).startswith("Dobre, pokračujeme: orechová torta. Uvar plnku")
    # nový recept starý neukončí (torta cez noc + šalát); aktívny je naposledy použitý
    nid = db.save_guide({"title": "majonézový šalát", "items": ["zemiaky"], "steps": ["a", "b"]})
    assert db.active_guide()["id"] == nid and [r["id"] for r in db.open_guides()] == [nid, back.id]
    db.update_guide(nid, 1, done=True)
    assert db.active_guide()["id"] == back.id
    db.update_guide(back.id, 1, done=True)
    assert db.active_guide() is None and db.open_guides() == []


def test_guide_slow_and_which_recipe():
    from hlava_admin.core import guide as g
    c = g.control
    torta = g.Guide(["múka"], ["a", "b", "c", "d"], title="orechová torta", i=3, id=1)
    salat = g.Guide(["zemiaky", "majonéza"], ["x", "y"], title="majonézový šalát", i=-1, id=2)
    assert c("pomalšie", None) == "slow" and c("pomalšie prosím", torta) == "slow" and c("spomaľ", salat) == "slow"
    assert g.slow_target([{"role": "assistant", "text": "🔊 Čítam suroviny."}]) == "items"
    assert g.slow_target([{"role": "assistant", "text": "🔊 Čítam postup (5 krokov)."}]) == "steps"
    assert g.slow_target([{"role": "assistant", "text": "Suroviny:\n- a\n- b\nPostup:\n1. x\n2. y"}]) == "items"
    assert salat.begin_items(slow=True) == ("Dobre, pomalšie. Po každej surovine mi potvrď, že ju máš. "
                                            "Prvá: zemiaky. Máš?")
    both = [salat, torta]
    assert g.pick_guide("robím tú tortu", both) is torta and g.pick_guide("ešte tortu", both) is torta
    assert g.pick_guide("už majonézový šalát", both) is salat and g.pick_guide("ten druhý", both) is torta
    assert g.pick_guide("neviem", both) is None
    salat.i = -2
    assert g.choose_question(both) == ("Ktorý recept teraz robíme: majonézový šalát (suroviny), "
                                       "alebo orechová torta (krok 4 z 4)?")


def test_written_answers_and_read_aloud():
    from hlava_admin.core import chat, guide as g
    assert chat.wants_detail("napíš mi python kód, ktorý počíta faktoriál") and chat.wants_code("python kód")
    assert "```" in chat.detail_hint("python kód na faktoriál") and chat.search_link("python kód na faktoriál") is None
    assert chat.search_link("recept na guláš")["kind"] == "search"
    assert not chat.wants_detail("aké je počasie?") and not chat.is_written("Dnes bude slnečno, 5 stupňov.")
    code = "Tu je kód:\n```python\ndef f(n):\n    return 1 if n < 2 else n * f(n - 1)\n```\nSpusti ho."
    recipe = "Suroviny:\n- múka 300 g\n- vajce 2 ks\n\nPostup:\n1. Zmiešaj.\n2. Upeč 20 minút."
    assert chat.is_written(code) and chat.is_written(recipe)
    assert chat.spoken_hint(code).startswith("Kód máš na obrazovke") and chat.spoken_hint(recipe) == g.SPOKEN_HINT
    r = g.read_request
    assert r("prečítaj mi suroviny") == "items" and r("prečítaj mi recept") == "steps" and r("prečítaj mi to") == "all"
    assert r("povedz mi to nahlas") == "all" and r("aké suroviny tam boli?") is None
    hist = [{"role": "assistant", "text": recipe, "model": "m"}, {"role": "user", "text": "naviguj ma"},
            {"role": "assistant", "text": "Dobre, poďme na to…\nKrok 1\nKrok 2\nKrok 3", "model": "navigácia"}]
    assert g.read_text(hist, "items") == ("Čítam suroviny.", "Suroviny: múka 300 g, vajce 2 ks.")
    assert g.read_text(hist, "steps")[1] == "Krok 1: Zmiešaj. Krok 2: Upeč 20 minút."
    note, txt = g.read_text([{"role": "assistant", "text": code}], "all")
    assert "```" not in txt and "def f(n)" in txt
    assert g.read_text([{"role": "assistant", "text": code}], "items") is None
    assert g.read_text([{"role": "assistant", "text": "Krátko."}], "all") is None


def test_guide_items_one_by_one():
    from hlava_admin.core import guide as g
    items = ["maslo 50 g", "olivový olej", "parmezán na posypanie"]
    gd = g.Guide(items, ["Rozpusti maslo.", "Posyp parmezánom."], title="špagety")
    c = g.control
    assert c("hovor mi suroviny postupne", None) == "items" and c("ingrediencie po jednej", gd) == "items"
    t = gd.begin_items()
    assert "je ich 3" in t and t.endswith("Prvá: maslo 50 g. Máš?") and gd.item_k == 0
    assert c("mám", gd) == "next" and c("áno", gd) == "next"
    assert gd.next() == "Ďalej: olivový olej. Máš?"
    assert c("zopakuj", gd) == "repeat" and c("späť", gd) == "back" and c("koniec", gd) == "stop"
    gd.next()
    assert gd.say() == "A posledná: parmezán na posypanie. Máš?"
    for q in ("nemám", "nie", "nemám parmezán", "mám len ementál"):
        assert c(q, gd) == "item_reply", q
    assert c("aký parmezán je najlepší?", gd) is None             # otázka ide bežne modelu
    msgs = g.item_messages(gd, "nemám")
    assert "teraz nemá: parmezán na posypanie" in msgs[0]["content"]
    gd.awaiting, gd.question = True, "Môžeš použiť grana padano. Máš niečo podobné?"
    assert c("nemám nič také", gd) == "item_reply" and c("ďalej?", gd) == "next"
    assert "Hlava povedala: Môžeš použiť grana padano" in g.item_messages(gd, "nemám nič také")[1]["content"]
    assert g.parse_item_reply('{"odpoved": "Dá sa aj bez neho.", "vyriesene": true, "poznamka": "parmezán: bez"}') \
        == ("Dá sa aj bez neho.", True, "parmezán: bez")
    assert g.parse_item_reply('{"odpoved": "Máš grana padano?", "vyriesene": false}')[1] is False
    assert g.parse_item_reply("Dá sa vynechať.") == ("Dá sa vynechať.", True, "")
    gd.notes = ["parmezán: bez neho"]
    t = gd.next()
    assert t.startswith("Suroviny máme prejdené. Chýba: parmezán.") and gd.i == -1 and not gd.awaiting
    assert gd.next().startswith("Začnime: Rozpusti maslo.")
    assert "Zmeny surovín: parmezán: bez neho" in g.context(gd)


def test_guide_clarify_confused_question():
    from hlava_admin.core import guide as g
    gd = g.Guide(["soľ", "čierne korenie mleté", "petržlen"], ["Uvar.", "Podávaj."], title="šalát", i=-3)
    for q in ("co ci mam?", "čo či mám?", "čo mám?", "čo myslíš?", "ako prosím?", "nerozumiem", "čo?", "hm?"):
        assert g.control(q, gd) == "clarify", q
    assert g.clarify(gd) == "Pýtam sa, či máš doma: čierne korenie mleté. Povedz mám, alebo nemám."
    for q in ("čo mám robiť", "aký parmezán je najlepší?", "čo ešte tam bolo?", "mám"):
        assert g.control(q, gd) != "clarify", q
    assert "hlava sa spýtala na: čierne korenie mleté" in g.context(gd) and "Ďalej: …" in g.context(gd)
    gd.i = 0
    assert g.clarify(gd).startswith("Teraz je krok 1: Uvar.")


def test_guide_spoken_steps_and_go():
    from hlava_admin.core import guide as g
    steps = ["Zemiaky umyjeme a uvaríme v šupke do mäkka, asi 20 minút.", "Vajcia uvaríme natvrdo 10 minút."]
    msgs = g.spoken_messages("mam majonezu, co spravim", ["zemiaky", "vajcia"], steps)
    assert "presne 2 položiek" in msgs[0]["content"] and "2. Vajcia" in msgs[1]["content"]
    ok = '{"nazov": "majonézový šalát", "kroky": ["Daj variť zemiaky v šupke, asi 20 minút.", "2. Uvar vajcia natvrdo, 10 minút."]}'
    assert g.parse_spoken(ok, steps) == ("majonézový šalát",
                                         ["Daj variť zemiaky v šupke, asi 20 minút.", "Uvar vajcia natvrdo, 10 minút."])
    assert g.parse_spoken('{"nazov": "x", "kroky": ["jeden"]}', steps) == ("x", steps)   # iný počet -> pôvodné
    assert g.parse_spoken("nič", steps) == (None, steps)
    items = ["zemiaky", "vajcia", "majonéza", "horčica", "soľ", "korenie"]
    gd = g.Guide(items, ["Daj variť zemiaky v šupke", "Uvar vajcia."], title="majonézový šalát")
    t = gd.begin()
    assert "Najprv suroviny, po jednej. Ak máš všetko, povedz mám všetko. Prvá: zemiaky. Máš?" in t
    assert g.control("mám všetko", gd) == "skip_items"
    assert gd.skip_items() == "Začnime: Daj variť zemiaky v šupke. Povedz, keď to budeš mať."
    gd.i = -1
    assert g.control("ideme na to", gd) == "go"
    assert g.resume_text(gd).endswith("Prvá: zemiaky. Máš?") and gd.i == -2   # dlhý zoznam nie naraz


def test_guide_topic_switch():
    from hlava_admin.core import guide as g
    gd = g.Guide(["zemiaky"], ["Daj variť zemiaky.", "Ošúp ich."], title="šalát", i=0)
    c = g.control
    assert c("ok", gd) == "next" and c("ok", gd, diverted=True) is None and c("super", gd, diverted=True) is None
    assert c("hotovo", gd, diverted=True) == "next" and c("mám", gd, diverted=True) == "next"
    assert c("čo ďalej?", gd, diverted=True) == "next"
    assert c("vráťme sa k receptu", gd, diverted=True) == "back_to" and c("späť k vareniu", gd) == "back_to"
    assert c("kde sme skončili?", gd) == "back_to"
    assert c("videl si nový film o Avengeroch?", gd) is None
    assert c("nájdi na internete, kedy vyjde nový film Avengers", gd) is None


def test_openai_search_parsing(monkeypatch):
    import asyncio
    import httpx
    from hlava_admin.core import web
    data = {"output": [
        {"type": "web_search_call", "id": "ws_1", "status": "completed", "action": {"type": "search", "query": "q"}},
        {"type": "message", "role": "assistant", "content": [{
            "type": "output_text",
            "text": "Film vyjde v máji 2026 ([kino.sk](https://kino.sk/a?utm_source=openai)). Viac na [webe](https://x.sk/b).",
            "annotations": [{"type": "url_citation", "url": "https://kino.sk/a?utm_source=openai", "title": "Kino",
                             "start_index": 0, "end_index": 5},
                            {"type": "url_citation", "url": "https://x.sk/b", "title": "X", "start_index": 0,
                             "end_index": 5}]}]}]}
    sent = {}

    def handler(req):
        sent["body"] = req.content
        sent["auth"] = req.headers["authorization"]
        return httpx.Response(200, json=data)
    real = httpx.AsyncClient
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    res = asyncio.run(web.search_openai("avengers", "sk-test", "model-x", "Bratislava"))
    assert res["text"] == "Film vyjde v máji 2026. Viac na webe."
    assert res["sources"] == [{"url": "https://kino.sk/a", "title": "Kino"}, {"url": "https://x.sk/b", "title": "X"}]
    import json as _j
    body = _j.loads(sent["body"])
    assert body["model"] == "model-x" and body["tools"][0]["type"] == "web_search" and sent["auth"] == "Bearer sk-test"
    assert "avengers" in body["input"] and body["tools"][0]["user_location"]["city"] == "Bratislava"

    def bad(req):
        return httpx.Response(400, json={"error": {"message": "Incorrect key sk-abc123***xyz for model"}})
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(bad), **kw))
    try:
        asyncio.run(web.search_openai("q", "sk-test", "m"))
        raise AssertionError("mala byť chyba")
    except web.WebError as e:
        assert "sk-abc" not in str(e) and "400" in str(e)


def test_guide_relevance():
    from hlava_admin.core import guide as g
    gd = g.Guide(["250 g hladkej múky", "500 ml mlieka"], ["Zmiešaj múku so soľou.", "Pridaj mlieko."],
                 title="Klasické palacinky", i=0)
    for q in ("koľko mlieka tam dám?", "nemám múku", "ako dlho to mám miešať?", "môžem dať polohrubú múku?"):
        assert g.relevant(q, gd), q
    gd.steps.append("Miešaj, kým nebude cesto hladké.")
    for q in ("mimochodom, videl si nový film o Avengeroch?", "ok", "nájdi na internete, kedy vyjde nový film",
              "Ozaj. Kedy príde do kín najnovší film Avengers? Kedy bude premiéra v Bratislave?"):
        assert not g.relevant(q, gd), q
    assert "neodmietaj inú tému" in g.side_note(gd) and "Zmiešaj" not in g.side_note(gd)


def test_internet_only_on_explicit_request():
    from hlava_admin.core import chat
    yes = ("nájdi na internete, kedy vyjde nový film Avengers", "pozri na webe počasie v Paríži",
           "vygoogli mi to", "over, že Avengers vyjdú v máji", "over mi to", "over si, či je dnes sviatok",
           "zisti z internetu cenu bitcoinu", "je to online?", "over údaje", "over na internete",
           "zisti na internete", "zisti aktuálny stav", "zisti mi, kedy príde Avengers do kín")
    no = ("nájdi mi recept na guláš", "vyhľadaj v recepte soľ", "pohľadaj kľúče", "aké bude počasie?",
          "prevezmi to", "overal", "koľko stojí bitcoin?", "google je firma", "zistil som, že...")
    for q in yes:
        assert chat.STRONG_SEARCH.search(q), q
    for q in no:
        assert not chat.STRONG_SEARCH.search(q), q
    assert chat.EXPLICIT_NET.search("zisti na internete počasie") and not chat.EXPLICIT_NET.search("zisti počasie")
    assert chat.verify_claim("over, že Avengers vyjdú v máji 2026") == "Avengers vyjdú v máji 2026"
    assert chat.verify_claim("over mi, či je dnes štátny sviatok?") == "je dnes štátny sviatok"
    assert chat.verify_claim("over, kedy vyjde Avengers") is None          # otázka -> hľadanie
    assert chat.verify_claim("nájdi na internete kedy vyjde film") is None
    hist = [{"role": "user", "text": "kedy vyjde Avengers?"},
            {"role": "assistant", "text": "Avengers: Doomsday vyjde v decembri 2026."}]
    for q in ("over údaje", "over to", "over na internete", "over tie údaje"):
        assert chat.verify_claim(q, hist) == "Avengers: Doomsday vyjde v decembri 2026.", q
    m = chat.search_query_messages("zisti aktuálny stav", context="kedy vyjde Avengers?")
    assert m[-1]["content"].startswith("(Predošlá otázka: kedy vyjde Avengers?)")

def test_guide_short_followup_is_on_topic():
    from hlava_admin.core import guide as g
    gd = g.Guide(["cukor 1 lyžička"], ["V miske zmiešaj horčicu, ocot a cukor."], title="majonézový šalát", i=0)
    assert g.relevant("krystalový alebo práškový?", gd, on_topic=True)
    assert not g.relevant("krystalový alebo práškový?", gd, on_topic=False)
    assert not g.relevant("a kto hrá v tom filme?", gd, on_topic=True)
    assert not g.relevant("zisti mi, kedy príde Avengers do kín", gd, on_topic=True)
    assert g.relevant("koľko toho cukru?", gd)
    ctx = g.context(gd, ("cukor? koľko toho cukru?", "Len lyžičku."))
    assert "Predošlá otázka používateľa: „cukor? koľko toho cukru?“" in ctx


def test_guide_topic_by_model():
    from hlava_admin.core import guide as g
    gd = g.Guide(["cukor 1 lyžička", "ocot"], ["V miske zmiešaj horčicu, ocot a cukor."], title="majonézový šalát", i=0)
    m = g.topic_messages(gd, "krystalový alebo práškový?", ("cukor? koľko toho cukru?", "Lyžičku."))
    assert "Aktuálny krok: V miske zmiešaj" in m[0]["content"] and "Predošlá otázka: cukor?" in m[1]["content"]
    assert g.parse_topic('{"predmet": "cukor", "k_receptu": true, "otazka": "Má byť cukor kryštálový?"}') == \
        (True, "cukor", "Má byť cukor kryštálový?")
    assert g.parse_topic('{"predmet": "zváracie elektródy", "k_receptu": false, "otazka": "x"}')[0] is False
    assert g.parse_topic("nerozumiem") == (None, "", "")
    assert g.meaning_note("cukor", "Má byť cukor kryštálový?").startswith("[Pokyn: otázka znamená: „Má byť cukor")
    assert g.meaning_note("x", "") == ""


def test_family_source_candidates_and_names():
    from hlava_admin.core import tools
    src = tools.REGISTRY["rodina"]
    old = src.names
    src.names = ["Martin", "Katarina"]
    try:
        on = {"rodina": True, "pocasie": True}
        for q in ("aké sú dnešné rodinné aktivity?", "aký je stav Matka v škole?", "aký je stav Katky v škole?",
                  "má Katka nejaké úlohy?", "má Matko nejaké úlohy?", "aký krúžok?", "ide Katka do družiny?", "zhrň mi dnešok", "čo má Martin zajtra?"):
            assert "rodina" in tools.candidates(q, [], on), q
        assert "rodina" not in tools.candidates("aké bude počasie zajtra?", [], on)
        assert tools.candidates("má Katka nejaké úlohy?", [], {"rodina": False, "pocasie": True}) == []
        assert tools.match_name("Matko", src.names) == "Martin"
        assert tools.match_name("Katky", src.names) == "Katarina"
        assert tools.match_name("Martinovi", src.names) == "Martin"
        assert tools.match_name("Jano", src.names) is None
        t = [("rodina", {"name": "get_today_summary", "description": "prehľad",
                         "schema": {"properties": {"child": {"type": "string"}}}})]
        assert "Martin, Katarina" in tools.plan_messages("má Katka úlohy?", [], t, "Bratislava")[0]["content"]
        assert tools.parse_plan('{"nastroj": "rodina.get_today_summary", "argumenty": {"child": "Katka"}}', t) == \
            ("rodina", "get_today_summary", {"child": "Katarina"})
        assert tools.parse_plan('{"nastroj": "get_today_summary", "argumenty": {"child": "Jano"}}', t) == \
            ("rodina", "get_today_summary", {})
        assert "najviac 5 viet" in tools.context_block(src, "# Denný prehľad")
    finally:
        src.names = old


def test_family_focus_by_time():
    from datetime import datetime
    from hlava_admin.core import tools
    src = tools.REGISTRY["rodina"]
    fri_am, fri_pm, mon_pm = (datetime(2026, 12, 11, 7, 15), datetime(2026, 12, 11, 19, 30),
                              datetime(2026, 12, 14, 16, 0))
    am = tools.context_block(src, "x", fri_am, "aké sú dnešné rodinné aktivity?")
    assert "ráno" in am and "počasie" in am and "priniesť" in am
    pm = tools.context_block(src, "x", fri_pm, "zhrň mi dnešok")
    assert "večer" in pm and "Dnešné počasie nespomínaj" in pm and "v pondelok" in pm
    assert "zajtra" in tools.family_focus(mon_pm) and "poobede" in tools.family_focus(mon_pm)
    spec = tools.context_block(src, "x", fri_am, "má Matko nejaké úlohy?")
    assert "konkrétna otázka" in spec and "ráno" not in spec
    assert tools.next_workday(datetime(2026, 12, 12, 10)) == "v pondelok"


def test_spoken_dates_and_sentences():
    from hlava_admin.core import chat
    assert chat.speakable("V pondelok 14. decembra.") == "V pondelok štrnásteho decembra."
    assert chat.speakable("do 17.12. a 1. 1. 2027") == "do sedemnásteho decembra a prvého januára 2027"
    assert chat.speakable("od 21. decembra") == "od dvadsiateho prvého decembra"
    assert chat.speakable("1. miesto, 3.5 kg") == "1. miesto, 3.5 kg"
    assert chat.take_sentences("Má to do 14. decembra. Potom", False) == (["Má to do 14. decembra."], " Potom")
    assert chat.take_sentences("Má to do 14. ", False) == ([], "Má to do 14. ")


def test_family_context_drops_class():
    from hlava_admin.core import tools
    out = tools.context_block(tools.REGISTRY["rodina"], "## Martin (5.B)\n- x\n## Katarina (3.C)", question="úlohy")
    assert "## Martin\n" in out and "5.B" not in out and "3.C" not in out


def test_family_grades_as_words():
    from hlava_admin.core import tools
    t = tools.family_text("### Známky dnes\n- **Matematika**: 9/9 → 1\n- **Dejepis**: 2- (písomka)\n"
                          "### Úlohy\n- **Matematika**: PZ 19/5 → 1")
    assert "- **Matematika**: jednotka\n" in t and "dvojka s mínusom (písomka)" in t and "PZ 19/5 → 1" in t


def test_family_nicknames_and_filter():
    from hlava_admin.core import tools
    names, al = ["Maťko", "Katka"], {"Maťko": ["Maťko", "Martin"], "Katka": ["Katka", "Katarína"]}
    for v, want in (("Matko", "Maťko"), ("Martinovi", "Maťko"), ("Katky", "Katka"), ("Katarína", "Katka"),
                    ("Jano", None)):
        assert tools.match_name(v, names, al) == want, v
    md = ("# Denný prehľad\n**Počasie (Bratislava):** zima\n## Rodinný kalendár (najbližšie dni)\n- Po: konzultácia\n"
          "## Maťko (Martin Spevák, 5.B)\n**Dnes chýbal/a v škole** – hodiny 1\n### Úlohy na dobehnutie po absencii\n"
          "- **Matematika**: PZ — do Po\n### Známky dnes\n- **Matematika**: 9/9 → 1\n### Rozvrh – Pondelok\n- 08:00 M\n")
    out = tools.context_block(tools.REGISTRY["rodina"], md, question="aké boli dnes známky v škole?")
    assert "jednotka" in out and "## Maťko (Martin Spevák)" in out
    data = out[out.index("# Denný"):]
    for gone in ("5.B", "konzultácia", "zima", "chýbal", "PZ", "08:00"):
        assert gone not in data, gone
    full = tools.context_block(tools.REGISTRY["rodina"], md, question="aké sú dnešné rodinné aktivity?")
    assert "konzultácia" in full and "Spoločný rodinný kalendár" in full and "PZ" in full
    absent = tools.family_filter(md, "chýbal dnes Matko?")
    assert "Dnes chýbal" in absent and "PZ" in absent and "9/9" not in absent


def test_scenario_parse_and_simple_moves():
    import pytest
    from hlava_admin.core import moves, scenario
    steps = scenario.parse("# x\nnový rozhovor\npovedz: Viem žmurknúť. [pohyb: žmurkni]\npohyb: nakloň hlavu doľava\n"
                           "kamera: zapni\nSpytaj sa: Aký je práve čas?\nty: mám\npauza: 1,5\nčakaj\n")
    assert [s.kind for s in steps] == ["new", "say", "move", "camera", "ask", "user", "pause", "wait"]
    assert steps[3].arg == "on" and steps[6].arg == "1.5" and steps[1].line == 3
    assert scenario.split_inline(steps[1].arg) == ("Viem žmurknúť.", [("pohyb", "žmurkni")])
    with pytest.raises(scenario.ScenarioError, match="riadok 2"):
        scenario.parse("povedz: a\ntancuj divoko\n")
    with pytest.raises(scenario.ScenarioError):
        scenario.parse("# len komentár\n")
    assert moves.parse_simple("nakloň hlavu doľava") == [{"typ": "naklon", "smer": "vlavo"}]
    assert moves.parse_simple("žmurkni pravým okom") == [{"typ": "zmurkni", "oko": "prave"}]
    assert moves.parse_simple("pozri trochu vľavo hore a prikývni") == [
        {"typ": "pozri", "vodorovne": "vlavo", "zvisle": "hore", "miera": "trochu"}, {"typ": "prikyvni"}]
    assert moves.parse_simple("zatancuj") == []
    assert moves.to_commands(moves.parse_simple("žmurkni"), {}) == [("B", 0.5)]


def test_scenario_show_and_set():
    import pytest
    from hlava_admin.core import scenario
    steps = scenario.parse("ukáž: kamera 3\nnastav: hlasitosť 60\nnastav: Detekcia zapni\n"
                           "povedz: Hlasitosť. [ukáž: hlasitosť] [nastav: hlasitosť 40]\n")
    assert [s.kind for s in steps] == ["show", "set", "set", "say"]
    assert scenario.show_arg("kamera 3") == ("kamera", 3.0) and scenario.show_arg("obraz kamery") == ("obraz kamery", 2.5)
    assert scenario.set_arg("hlasitosť 60") == ("hlasitosť", "60") and scenario.set_arg("detekcia zapni")[1] == "on"
    assert scenario.split_inline(steps[3].arg)[1] == [("ukaz", "hlasitosť"), ("nastav", "hlasitosť 40")]
    with pytest.raises(scenario.ScenarioError, match="riadok 1"):
        scenario.parse("nastav: hlasitosť\n")


def test_scenario_terminal_steps():
    import pytest
    from hlava_admin.core import scenario
    steps = scenario.parse("režim: influencer\nterminál: ls -la ~\npíš: echo ahoj\nkláves: Ctrl+C\nkláves: q\n"
                           "režim: normálny\n")
    assert [(s.kind, s.arg) for s in steps] == [("mode", "influencer"), ("term", "ls -la ~"), ("type", "echo ahoj"),
                                                ("key", "Ctrl+C"), ("key", "q"), ("mode", "normal")]
    assert scenario.key_seq("ctrl+c") == "\x03" and scenario.key_seq("Enter") == "\r" and scenario.key_seq("hore") == "\x1b[A"
    with pytest.raises(scenario.ScenarioError, match="kláves"):
        scenario.parse("kláves: ctrl+alt+del\n")
    with pytest.raises(scenario.ScenarioError, match="režim"):
        scenario.parse("režim: tma\n")


def test_terminal_pty(tmp_path):
    import asyncio
    from hlava_admin.web.terminal import Terminal

    async def run():
        t = Terminal()
        t.ensure()
        await t.settle(quiet=0.5, timeout=5)           # prihlasovací bash sa chvíľu štartuje
        await t.type("echo hlava-$((20+22))", cps=500)
        for _ in range(100):
            if "hlava-42\r" in t.buf:
                break
            await asyncio.sleep(0.05)
        t.close()
        return t.buf
    assert "hlava-42" in asyncio.run(run())


def test_scenario_desktop_steps():
    import pytest
    from hlava_admin.core import scenario
    steps = scenario.parse("plocha: spusti lxterminal\nplocha: klikni 400 300\nplocha: pravý klik 5, 6\n"
                           "plocha: píš ahoj\nplocha: kláves ctrl+alt+t\nplocha: zobraz\n")
    assert [scenario.desk_arg(s.arg) for s in steps] == [
        ("run", "lxterminal"), ("click", (400, 300)), ("right", (5, 6)), ("type", "ahoj"),
        ("key", "ctrl+alt+t"), ("show", "")]
    assert scenario.wtype_args("alt+F4") == ["-M", "alt", "-k", "F4", "-m", "alt"]
    with pytest.raises(scenario.ScenarioError, match="súradnice"):
        scenario.parse("plocha: klikni tam\n")
    with pytest.raises(scenario.ScenarioError, match="kláves"):
        scenario.parse("plocha: kláves hyper+x\n")


def test_eyes_only_move():
    from hlava_admin.core import moves
    a = moves.parse_simple("pozri očami doprava")
    assert a == [{"typ": "oci", "smer": "vpravo", "miera": "normalne"}]
    assert moves.to_commands(moves.parse_simple("pozri očami trochu doľava"), {}) == [("E -40", 0.8)]
    assert moves.to_commands(a, {}) == [("E 85", 0.8)]
    assert moves.to_commands(moves.parse_simple("pozri očami rovno"), {}) == [("E 0", 0.8)]


def test_smileys_not_spoken():
    from hlava_admin.core.chat import speakable
    assert speakable("veľkého modelu :-)") == "veľkého modelu"
    assert speakable("super ;) a :D hej") == "super a hej"
    assert "10:30" in speakable("o 10:30 (cca)") or "desiatej" in speakable("o 10:30 (cca)")


def test_inline_gestures_timed():
    from hlava_admin.core import scenario
    text, acts = scenario.split_inline_timed("Ahoj! [gesto: žmurkni] Volám sa Hlava a som tu. [ukáž: chat 2]")
    assert text == "Ahoj! Volám sa Hlava a som tu."
    assert [(k, a) for k, a, _ in acts] == [("gesto", "žmurkni"), ("ukaz", "chat 2")]
    assert 0.1 < acts[0][2] < 0.3 and acts[1][2] == 1.0


def test_drop_intro_live():
    from hlava_admin.core.chat import drop_intro
    q = "Aké je hlavné mesto Austrálie?"
    full = "Som Hlava, animatronická robotická hlava. Hlavné mesto Austrálie je Canberra."
    prev = ""
    for i in range(1, len(full) + 1):            # pri streamovaní je výsledok vždy prefixom ďalšieho
        v = drop_intro(full[:i], "Hlava", q)
        assert v.startswith(prev)
        prev = v
    assert prev == "Hlavné mesto Austrálie je Canberra."
    assert drop_intro("Ahoj! Som Hlava. Canberra.", "Hlava", q) == "Canberra."
    assert drop_intro("Som Hlava, robotická hlava.", "Hlava", "Kto si?") == "Som Hlava, robotická hlava."
    assert drop_intro("Som rada, že sa pýtaš.", "Hlava", q) == "Som rada, že sa pýtaš."
    assert drop_intro("Som hlavný kuchár.", "Hlava", q) == "Som hlavný kuchár."
    assert drop_intro("Ahoj! Ako sa máš?", "Hlava", "ahoj") == "Ahoj! Ako sa máš?"


def test_say_as_notebook():
    from hlava_admin.core.chat import speakable
    assert speakable("z reproduktora notebooku.") == "z reproduktora notébuku."
    assert speakable("Notebook je tu.") == "Notébuk je tu."
    assert speakable("k OpenAI API, openai") == "k oupen ej áj ej pí áj, oupen ej áj"
    assert speakable("o hackeroch, Hacker") == "o hekeroch, Heker"
    assert speakable("v EduPage aj v Edupagei.") == "v edupejdž aj v edupejdži."


def test_hmm_not_spoken_and_wait_reminder_step():
    from hlava_admin.core.chat import speakable
    from hlava_admin.core import scenario
    assert speakable("Hmm. Tuším áno.") == "Tuším áno."
    steps = scenario.parse("pauza: pripomienka\npauza: 2")
    assert [(s.kind, s.arg) for s in steps] == [("pause", "pripomienka"), ("pause", "2.0")]


def test_drop_greeting_without_greeting_question():
    from hlava_admin.core.chat import drop_intro
    q = "Aké je hlavné mesto Austrálie?"
    full = "Ahoj! Hlavné mesto Austrálie je Canberra."
    prev = ""
    for i in range(1, len(full) + 1):
        v = drop_intro(full[:i], "Hlava", q)
        assert v.startswith(prev)
        prev = v
    assert prev == "Hlavné mesto Austrálie je Canberra."
    assert drop_intro("Ahoj, hlavné mesto je Canberra.", "Hlava", q) == "Hlavné mesto je Canberra."
    assert drop_intro("Ahoj! Ako sa máš?", "Hlava", "Ahoj") == "Ahoj! Ako sa máš?"
    assert drop_intro("A potom Canberra.", "Hlava", q) == "A potom Canberra."
    assert drop_intro("Čaj je dobrý.", "Hlava", "čo piješ?") == "Čaj je dobrý."


def test_unprompted_head_lines_not_in_context():
    from hlava_admin.core.chat import build_messages
    h = [{"role": "user", "text": "Máme nové známky?"}, {"role": "assistant", "text": "Dnes žiadne."},
         {"role": "assistant", "text": "Viem aj, koľko je hodín."}, {"role": "user", "text": "A počasie?"},
         {"role": "assistant", "text": "Bude slnko."}]
    msgs = build_messages("sys", h, "Ďakujem")
    assert [m["content"] for m in msgs[1:3]] == ["Máme nové známky?", "Dnes žiadne."]
    assert all("hodín" not in m["content"] for m in msgs)


def test_recipe_items_without_example_brands():
    from hlava_admin.core.guide import parse_steps
    items, _ = parse_steps("Suroviny:\n- 6 stredných zemiakov (varný typ A, napr. Hera)\n- 2 cibule (nadrobno)\n"
                           "Postup:\n1. Uvar zemiaky.\n2. Nakrájaj.")
    assert items == ["6 stredných zemiakov", "2 cibule (nadrobno)"]


def test_model_loop_detected_and_collapsed():
    from hlava_admin.core.llm import looping
    from hlava_admin.core.chat import collapse_repeats
    assert looping("- mletý čierny čierny čierny čierny")
    assert looping("a b c a b c a b c a b c")
    assert not looping("- soľ podľa chuti\n- mletý čierny korenie")
    assert not looping("Áno, áno, áno, presne tak.")
    assert collapse_repeats("- mletý čierny čierny čierny čierny čierny\n- soľ") == "- mletý čierny\n- soľ"
    assert collapse_repeats("veľmi veľmi dobré") == "veľmi veľmi dobré"


def test_stream_chat_retries_connect_once(monkeypatch):
    import asyncio
    import httpx
    from hlava_admin.core import llm
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectTimeout("x")
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Canberra."}}]}\n\ndata: [DONE]\n\n')

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    async def run():
        return "".join([t async for t in llm.stream_chat("http://x/v1", "m", [])])
    assert asyncio.run(run()) == "Canberra."
    assert calls["n"] == 2
