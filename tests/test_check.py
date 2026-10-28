import json

from studio.check import main


def test_demo_is_clean(demo, capsys):
    assert main([str(demo)]) == 0
    assert capsys.readouterr().out == ""


def test_problems_are_reported(demo, capsys):
    p = demo / "scenes" / "S02.json"
    doc = json.loads(p.read_text())
    doc["tracks"][0]["target"] = "ghost"
    doc["elements"][0]["props"]["x"] = -7.5
    doc["actions"].append({"at": {"beat": 1}, "do": "indicate", "target": "home", "run_time": 30})
    p.write_text(json.dumps(doc))
    assert main([str(demo), "S02"]) == 1
    out = capsys.readouterr().out
    assert "track target 'ghost'" in out
    assert "pc is partly outside the horizontal frame" in out
    assert "overruns beat 1" in out


def test_offscreen_skips_the_frame_check(demo, capsys):
    p = demo / "scenes" / "S02.json"
    doc = json.loads(p.read_text())
    doc["elements"][0]["props"]["x"] = -7.5
    doc["elements"][0]["offscreen"] = True
    p.write_text(json.dumps(doc))
    main([str(demo), "S02"])
    assert "pc is partly outside" not in capsys.readouterr().out


def test_check_covers_thumbnails(demo, capsys):
    import json as _json

    from studio.check import main as check_main

    assert check_main([str(demo)]) == 0
    path = demo / "thumbnails" / "main.json"
    doc = _json.loads(path.read_text())
    doc["elements"][0]["props"]["y"] = 5.0
    path.write_text(_json.dumps(doc))
    assert check_main([str(demo), "main"]) == 1
    assert "main: title is partly outside the horizontal frame at 0.00 s" in capsys.readouterr().out
