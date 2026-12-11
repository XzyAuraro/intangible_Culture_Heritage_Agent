import pytest

import app
from palace_services.memory import retrieve_visit_memory


@pytest.mark.parametrize("kind", ["visitor_question", "visitor_correction", "speaker_preference", "understanding_need", "answer_given"])
def test_all_cross_gallery_events_respect_character_witnesses(kind):
    event = {"id": "clock-event", "type": kind, "actor_id": "visitor" if kind != "answer_given" else "clockmaker",
             "known_by": ["clockmaker", "stackchan"], "gallery_id": "clocks", "text": "Only the clockmaker witnessed this."}
    state = {"memory_events": [event]}
    assert retrieve_visit_memory(state, "Tell me more", accessor_id="tang_ying") == []
    assert retrieve_visit_memory(state, "Tell me more", accessor_id="stackchan") == [event]
    assert retrieve_visit_memory(state, "Tell me more") == [event]


def test_unseen_visitor_question_never_enters_another_character_prompt():
    gallery = app.find_gallery("ceramics")
    event = {"id": "private-clock-question", "type": "visitor_question", "actor_id": "visitor",
             "known_by": ["clockmaker", "stackchan"], "gallery_id": "clocks", "text": "PRIVATE_CLOCK_CONTEXT"}
    payload = app.WorldChatStreamRequest(gallery_id="ceramics", text="Tell me about porcelain")
    messages = app.build_world_chat_messages(payload, gallery, gallery["artifacts"][0], {"memory_events": [event]}, "tang_ying")
    assert "PRIVATE_CLOCK_CONTEXT" not in " ".join(message["content"] for message in messages)
