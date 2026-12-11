from app import boxplan, tc


def test_apply_saves_teddycloud_config(monkeypatch):
    calls = []
    monkeypatch.setattr(tc, "set_box_setting", lambda b, k, v: calls.append(("set", k, v)))
    monkeypatch.setattr(tc, "save_settings", lambda: calls.append(("save",)))
    boxplan.apply("AABBCCDDEEFF", {"slap_back_left": True, "vol_spk": 2, "unknown": 1})
    assert calls == [("set", "toniebox.slap_back_left", "true"), ("set", "toniebox.max_vol_spk", "2"), ("save",)]
    calls.clear()
    boxplan.apply("AABBCCDDEEFF", {})
    assert calls == []
