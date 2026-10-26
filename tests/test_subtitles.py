from studio.subtitles import chapters, group_words, karaoke_marks, srt, srt_time

from .conftest import words


def test_group_words_rules():
    w = words(
        ("Hello", 0, 0.5),
        ("there.", 0.5, 1.0),
        ("This", 1.2, 1.4),
        ("is", 1.4, 1.5),
        ("a", 1.5, 1.6),
        ("much", 1.6, 1.8),
        ("longer", 1.8, 2.0),
        ("sentence.", 2.0, 2.5),
        ("Next", 2.6, 2.8),
    )
    cues = group_words(w, 42)
    # "Hello there." is shorter than 25 characters: the cue goes on
    assert [" ".join(x["word"] for x in c) for c in cues] == [
        "Hello there. This is a much longer sentence.",
        "Next",
    ]
    assert [len(c) for c in group_words(w, 6)] == [2, 3, 2, 1, 1]


def test_group_words_paragraph_break():
    w = words(("One", 0, 1)) + words(("Two", 1, 2), paragraph=1)
    assert len(group_words(w, 42)) == 2


def test_srt_and_chapters():
    assert srt_time(3725.5) == "01:02:05,500"
    w = words(("Hi.", 0.25, 0.5))
    out = srt([(0.0, w), (10.0, w)])
    assert out.startswith("1\n00:00:00,250 --> 00:00:00,500\nHi.\n")
    assert "2\n00:00:10,250 --> 00:00:10,500\nHi.\n" in out
    assert chapters([(0.3, "Intro"), (75.2, "Router")]) == "0:00 Intro\n1:15 Router\n"


def test_karaoke_marks_do_not_drift():
    w = words(("a", 0.004, 0.1), ("b", 0.114, 0.2), ("c", 0.224, 0.334))
    marks = karaoke_marks(w)
    assert marks == [("a", 11), ("b", 11), ("c", 11)]
    assert sum(n for _, n in marks) == round(0.334 * 100) - round(0.004 * 100)
