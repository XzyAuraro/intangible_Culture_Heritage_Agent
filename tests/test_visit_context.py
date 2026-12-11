from palace_services.visit_context import query_intent, visit_recall
from palace_services.stackchan import resolve_context


def test_navigation_wins_and_recall_keeps_current_selection():
    galleries = [{"id": "ceramics", "name": "陶瓷馆", "zone": "武英殿", "artifacts": []}]
    assert query_intent("回到刚才的陶瓷馆") == "navigation"
    assert query_intent("刚才文华殿讲了什么") == "recall"
    assert query_intent("和之前陶瓷馆相比有什么不同") == "compare"
    assert query_intent("唐英之前在哪里任职") == "current"
    assert query_intent("请问唐英之前任职什么") == "current"
    assert resolve_context("刚才陶瓷馆讲了什么", galleries,
                           {"active": True, "gallery_id": "clocks", "artifact_id": "clock"}) == (
                               "clocks", "clock", "visit_recall")


def test_recall_respects_witnesses_and_building_aliases():
    galleries = [{"id": "calligraphy", "name": "书画馆", "zone": "文华殿"}]
    state = {"memory_events": [{"id": "seen", "gallery_id": "calligraphy", "known_by": ["stackchan"],
                                "type": "answer_given", "text": "从笔墨看书画", "status": "displayed"}]}
    assert visit_recall(state, "stackchan", "刚才文华殿讲了什么", galleries)["ids"] == ["seen"]
    assert visit_recall(state, "tang_ying", "刚才文华殿讲了什么", galleries)["ids"] == []
