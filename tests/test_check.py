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
