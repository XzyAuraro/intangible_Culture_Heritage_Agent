import pytest

import app


@pytest.mark.parametrize("text", [
    "重复问也不会变出依据。",
    "这个问题我只能守住边界。",
    "反复问不会得到更多证据。",
])
def test_no_reprimand_for_repeated_questions(text):
    result = app.soften_world_reply(text)
    assert result != text
    assert "后世" in result
    assert "已联系" not in result


def test_keep_useful_answer_and_supply_building_facts():
    text = "文华殿与经筵、讲学等宫廷文化活动相关。"
    assert app.soften_world_reply(text) == text
    assert app.soften_world_reply(text + "重复问也不会变出依据。") == text
    gallery = app.find_gallery("calligraphy")
    artifact = gallery["artifacts"][0]
    payload = app.WorldChatStreamRequest(gallery_id="calligraphy", text="这里以前做什么？")
    system = app.build_world_chat_messages(payload, gallery, artifact, {}, "calligrapher_editor")[0]["content"]
    assert "当前殿宇的核对资料" in system
    assert "经筵、讲学" in system
    assert "不因自己的职业范围而回避" in system
    assert "不另开场景" in system


def test_visitor_reply_is_personal_context_not_a_new_history_claim():
    gallery = app.find_gallery("ceramics")
    payload = app.WorldChatStreamRequest(gallery_id="ceramics", text="我更关注手艺。",
        target_character_id="qianlong", visitor_reply_to="更关注外观还是手艺？")
    messages = app.build_world_chat_messages(payload, gallery, gallery["artifacts"][0], {}, "qianlong")
    assert "不判断对错" in messages[0]["content"]
    assert "不声称他的看法已经确认留信" in messages[0]["content"]
    assert "更关注外观还是手艺？" in messages[-1]["content"]
    assert "我更关注手艺。" in messages[-1]["content"]


def test_reply_about_craft_stays_with_the_character_who_asked():
    gallery = app.find_gallery("ceramics")
    payload = app.WorldChatStreamRequest(gallery_id="ceramics", text="我更关注制作工艺与各道工序的分工。",
        target_character_id="qianlong", visitor_reply_to="你更关注外观还是手艺？")
    assert app.world_chat_assignment(payload, gallery, gallery["artifacts"][0]) == ("qianlong", None)
