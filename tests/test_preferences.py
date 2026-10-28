from PySide6.QtCore import QSettings

from studio.preferences import DEFAULTS, Prefs


def prefs(tmp_path):
    return Prefs(QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat))


def test_defaults_when_nothing_is_stored(tmp_path):
    p = prefs(tmp_path)
    assert p.auto_preview is True
    assert p.preview_delay_s == DEFAULTS["preview_delay_s"]
    assert p.export_quality == "l"
    assert p.wheel_needs_focus is True
    assert p.log_level == "INFO"


def test_values_round_trip_through_an_ini_file(tmp_path):
    p = prefs(tmp_path)
    p.set("auto_preview", False)
    p.set("preview_delay_s", 5.5)
    p.set("export_quality", "h")
    p.settings.sync()
    q = prefs(tmp_path)
    assert q.auto_preview is False
    assert q.preview_delay_s == 5.5
    assert q.export_quality == "h"


def test_bad_values_fall_back_to_defaults_or_are_clamped(tmp_path):
    p = prefs(tmp_path)
    p.set("export_quality", "x")
    p.set("log_level", "LOUD")
    p.set("preview_delay_s", "soon")
    assert p.export_quality == "l"
    assert p.log_level == "INFO"
    assert p.preview_delay_s == DEFAULTS["preview_delay_s"]
    p.set("preview_delay_s", 0)
    assert p.preview_delay_s == 0.2


def test_log_dir_round_trip_and_default(tmp_path):
    p = prefs(tmp_path)
    assert p.log_dir == ""
    p.set("log_dir", str(tmp_path / "logs"))
    assert p.log_dir == str(tmp_path / "logs")


def test_backup_every_is_an_int_and_clamped(tmp_path):
    p = prefs(tmp_path)
    assert p.backup_every == 10
    p.set("backup_every", "25")
    assert p.backup_every == 25
    p.set("backup_every", -3)
    assert p.backup_every == 0
