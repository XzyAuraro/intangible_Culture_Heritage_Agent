import app


def test_first_chapter_keeps_facts_fiction_and_appearance_separate():
    gallery = app.find_gallery("ceramics")
    payload = app.WorldChatStreamRequest(gallery_id="ceramics", artifact_id="qing_imperial_porcelain", text="这里原来是什么地方？")
    messages = app.build_world_chat_messages(payload, gallery, app.find_artifact(gallery, payload.artifact_id), {}, "tang_ying")
    system = messages[0]["content"]
    assert "武英殿明初" in system
    assert "https://www.dpm.org.cn/explore/building/236500.html" in system
    assert "原创叙事设定，不作史实" in system
    assert "已认识" in system
    assert "不是复原画像" in system
    assert "不凭一位游客" in system


def test_gallery_introduction_excludes_building_and_chapter_history():
    gallery = app.find_gallery("ceramics")
    payload = app.WorldChatStreamRequest(gallery_id="ceramics", text="介绍一下陶瓷馆")
    messages = app.build_world_chat_messages(payload, gallery, gallery["artifacts"][0], {}, "tang_ying")
    assert "当前殿宇的核对资料" not in messages[0]["content"]
    assert "原创叙事设定，不作史实" not in messages[0]["content"]
    refs = app.room_reference_contexts(payload, gallery, gallery["artifacts"][0])
    assert refs and all(item["gallery_id"] == "ceramics" and item["type"] == "gallery" for item in refs)
    text = app.gallery_overview_line(payload.text, gallery)
    assert "新石器时代陶器" in text and "修书" not in text
