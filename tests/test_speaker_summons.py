import json

import pytest
from fastapi.testclient import TestClient

import app


@pytest.mark.parametrize("text,expected", [
    ("能不能叫唐英来讲", "tang_ying"), ("能不能让唐英来讲？", "tang_ying"),
    ("可以请唐英来讲解一下吗", "tang_ying"), ("能请乾隆来讲讲吗", "qianlong"),
    ("乾隆皇帝呢", "qianlong"), ("乾隆呢？", "qianlong"), ("乾隆皇帝", "qianlong"),
    ("请问乾隆在哪里？", "qianlong"), ("让乾隆来讲两句", "qianlong"),
    ("换成乾隆", "qianlong"), ("请乾隆来讲解", "qianlong"),
    ("唐英呢", "tang_ying"), ("换回唐英", "tang_ying"), ("StackChan在吗", "stackchan"),
])
def test_short_summons_are_not_artifact_questions(text, expected):
    assert app.summoned_world_character(text) == expected
    gallery = app.find_gallery("ceramics")
    assert app.select_world_chat_speaker(text, gallery, gallery["artifacts"][0]) == expected


@pytest.mark.parametrize("text", [
    "不要让唐英来讲", "为什么要让唐英来讲？",
    "乾隆时期的瓷器怎么烧？", "乾隆皇帝的御用瓷呢？", "乾隆当年住在哪里？",
    "唐英的督陶工作是什么？", "为什么这件器物有乾隆款？", "乾隆皇帝和唐英有什么关系？",
])
def test_mentions_of_a_historical_person_do_not_summon_them(text):
    assert app.summoned_world_character(text) is None


@pytest.mark.parametrize("gallery_id", list(app.WORLD_LOCAL_ACTORS))
def test_summoning_emperor_changes_speaker_without_model_or_technical_delegation(tmp_path, monkeypatch, gallery_id):
    monkeypatch.setattr(app, "STATE_DB_PATH", tmp_path / "state.db")
    app.init_state_db()

    def no_model(*args, **kwargs):
        raise AssertionError("A turn-taking command must not need model generation")

    monkeypatch.setattr(app.ai_service, "stream", no_model)
    gallery = app.find_gallery(gallery_id)
    payload = {"session_id": "summon", "gallery_id": gallery_id, "artifact_id": gallery["artifacts"][0]["id"],
               "target_character_id": app.WORLD_LOCAL_ACTORS[gallery_id], "text": "乾隆皇帝呢", "ensemble": True}
    response = TestClient(app.app).post("/api/world/chat/stream", json=payload)
    assert response.status_code == 200, response.text
    events = [json.loads(block.split("data: ", 1)[1]) for block in response.text.split("\n\n") if block.startswith("event: done")]
    assert len(events) == 1
    done = events[0]
    assert done["speaker_id"] == done["speaker_switch"] == "qianlong"
    assert done["source"] == "speaker_switch"
    assert done["delegation"] is None
    assert [turn["speaker_id"] for turn in done["turns"]] == ["qianlong"]
    assert "朕在" in done["text"]
    assert done["letter_draft"] is None


def test_missing_key_is_not_a_temporary_outage(monkeypatch):
    from palace_services.ai import AICircuitOpenError
    monkeypatch.setattr(app.ai_service, "api_key", "")
    info = app.ai_service.classify_error(AICircuitOpenError())
    assert info["code"] == "not_configured"
    assert not info["retryable"]


@pytest.mark.parametrize("artifact_id,detail", [(None, "衣纹"), ("han_tang_figurines", "女俑")])
def test_invite_tang_ying_to_sculpture_and_follow_up(tmp_path, monkeypatch, artifact_id, detail):
    monkeypatch.setattr(app, "STATE_DB_PATH", tmp_path / "state.db")
    app.init_state_db()
    client = TestClient(app.app)
    payload = dict(session_id="sculpture-guest", gallery_id="sculpture", text="能不能叫唐英来讲",
                   target_character_id="qianlong", ensemble=True, artifact_id=artifact_id)
    response = client.post("/api/world/chat/stream", json=payload)
    assert response.status_code == 200, response.text
    done = next(json.loads(block.split("data: ", 1)[1]) for block in response.text.split("\n\n")
                if block.startswith("event: done"))
    assert done["speaker_switch"] == done["speaker_id"] == "sculptor"
    guest, *local = done["turns"]
    assert guest["speaker_id"] == "tang_ying"
    assert "曲阳白石匠师" in guest["text"] and "瓷胎" in guest["text"]
    assert local and all(line["speaker_id"] == "sculptor" for line in local)
    assert detail in done["text"]
    payload.update(text="陶俑是怎么做的？", target_character_id=done["speaker_switch"])
    gallery = app.find_gallery("sculpture")
    assert app.world_chat_assignment(app.WorldChatStreamRequest(**payload), gallery, gallery["artifacts"][0]) == ("sculptor", None)
