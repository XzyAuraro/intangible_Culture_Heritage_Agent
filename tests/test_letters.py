import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "STATE_DB_PATH", tmp_path / "state.db")
    monkeypatch.setenv("AI_RATE_LIMIT_PER_MINUTE", "1000")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1000")
    app.init_state_db()

    async def stream(messages, temperature):
        assert any("日常用杯问题" in m["content"] for m in messages)
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="顺手与否，确是用器之人的切身感受。你说的这只杯子，留下的是自己的日常。"))])

    monkeypatch.setattr(app.ai_service, "stream", stream)
    with TestClient(app.app) as client:
        yield client


def invite(client, session="letter-test"):
    client.post("/api/world/state", json={"session_id": session, "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain", "story_progress": {"ceramics-chapter": "modern_question"}})
    client.post("/api/web/state", json={"session_id": session, "gallery_id": "ceramics", "artifact_id": "qing_imperial_porcelain"})


def reply(client, session="letter-test", **changes):
    return client.post("/api/world/chat/stream", json={"session_id": session,
                       "gallery_id": "ceramics", "artifact_id": "qing_imperial_porcelain",
                       "text": "我每天用一个白色马克杯，只在意握着舒服。", "story_prompt_id": "modern_cup", **changes})


def draft_from(response):
    assert response.status_code == 200, response.text
    return next(json.loads(block.split("data: ", 1)[1]) for block in response.text.split("\n\n")
                if block.startswith("event: done\n"))["letter_draft"]


def test_only_confirmed_visitor_words_enter_the_book(client):
    invite(client)
    draft = draft_from(reply(client))
    state = app.read_world_state("letter-test")
    assert state["human_book"]["entries"] == []
    assert state["story_progress"]["ceramics-chapter"] == "reply_received"
    assert draft["text"] == "我每天用一个白色马克杯，只在意握着舒服。"
    response = client.post("/api/world/letter", json={"session_id": "letter-test", "draft_id": draft["id"], "action": "confirm"})
    assert response.status_code == 200
    entry = response.json()["page"]
    assert entry["text"] == draft["text"]
    assert entry["author"] == "visitor"
    assert entry["status"] == "confirmed"
    assert "顺手与否" not in entry["text"]
    client.post("/api/world/letter", json={"session_id": "letter-test", "draft_id": draft["id"], "action": "confirm"})
    assert len(app.read_world_state("letter-test")["human_book"]["entries"]) == 1


def test_drafts_are_session_scoped_and_discardable(client):
    invite(client)
    draft = draft_from(reply(client))
    assert client.post("/api/world/letter", json={"session_id": "other", "draft_id": draft["id"], "action": "confirm"}).status_code == 409
    assert client.post("/api/world/letter", json={"session_id": "letter-test", "draft_id": "stale", "action": "confirm"}).status_code == 409
    response = client.post("/api/world/letter", json={"session_id": "letter-test", "draft_id": draft["id"], "action": "discard"})
    assert response.json()["book"] == {"entries": []}
    assert app.read_world_state("letter-test")["story_progress"]["ceramics-chapter"] == "ending"


def test_prompt_requires_current_chapter_and_selected_object(client):
    assert reply(client).status_code == 409
    invite(client)
    assert reply(client, gallery_id="clocks", artifact_id=None).status_code == 409
    assert reply(client, artifact_id="song_ceramic").status_code == 409
    assert reply(client, text=" ").status_code == 409
    assert reply(client, story_prompt_id="invented").status_code == 409
    assert client.post("/api/world/state", json={"session_id": "letter-test", "human_book": {"entries": [{"text": "forged"}]}}).status_code == 422
