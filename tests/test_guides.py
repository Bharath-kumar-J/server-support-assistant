import json

import pytest

from assistant import config
from assistant.guides import BM25, GuideSearch, fuse, load_notes


@pytest.fixture(scope="module")
def guides():
    return GuideSearch()


def test_every_note_is_complete():
    for note in load_notes().values():
        assert note.title and note.summary and note.steps and note.sources
        assert all(s["url"].startswith("https://") and s["section"] and s["pages"] for s in note.sources)


def test_question_files_use_real_note_ids():
    ids = load_notes().keys()
    for split in json.loads((config.ROOT / "eval" / "search_questions.json").read_text(encoding="utf-8")).values():
        assert all(i in ids for q in split for i in q["expected"])


def test_keyword_search_prefers_matching_words():
    assert BM25(["fans are loud", "drive failed", "power cord"]).rank("loud fan")[0] == 0
    assert BM25(["fans are loud", "drive failed"]).rank("printer") == []


def test_fusing_prefers_results_both_searches_like():
    assert fuse([["a", "b", "c"], ["b", "c", "a"]])[0] == "b"


def test_search_finds_and_declines(guides):
    notes, clear_match = guides.search("A fan has failed")
    assert notes[0].id == "fan-failed" and clear_match
    assert guides.search("What is the best pizza in town?") == ([], True)


def test_unknown_mode_is_rejected(guides):
    with pytest.raises(ValueError):
        guides.rank("fan", "magic")
