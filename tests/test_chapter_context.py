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
