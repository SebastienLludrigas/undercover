from backend.diffs import diff


def kinds(hunks):
    return [[(line["kind"], line["text"]) for line in hunk] for hunk in hunks]


def test_lines_added_removed_and_unchanged():
    old = "a\nb\nc\nd\ne\nf\ng\nh\ni\nj\n"
    new = "a\nB\nc\nd\ne\nf\ng\nh\ni\nj\nk\n"
    assert kinds(diff(old, new)) == [
        [
            ("unchanged", "a"),
            ("removed", "b"),
            ("added", "B"),
            ("unchanged", "c"),
            ("unchanged", "d"),
        ],
        [("unchanged", "i"), ("unchanged", "j"), ("added", "k")],
    ]


def test_no_change():
    assert diff("same\n", "same\n") == []
