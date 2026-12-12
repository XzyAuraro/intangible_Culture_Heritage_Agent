import app
from palace_services.living_world import initialize_living_world, living_prompt_context


def test_living_dialogue_only_uses_participant_memory():
    config = app.load_living_world_config()
    characters = app.load_character_registry()["characters"]
    living = initialize_living_world("context-isolation", config, characters, 1_800_000_000_000)
    living["conversation"] = [
        {"speaker_id": "visitor", "to": "qianlong", "text": "only-emperor", "location_id": "yushang_zhai"},
        {"speaker_id": "qianlong", "to": "visitor", "text": "emperor-reply", "location_id": "yushang_zhai"},
        {"speaker_id": "visitor", "to": "tang_ying", "text": "kiln-question", "location_id": "yaohuo_ju"},
        {"speaker_id": "tang_ying", "to": "visitor", "text": "kiln-reply", "location_id": "yaohuo_ju"},
    ]
    context = living_prompt_context(living, config, characters, {}, actor_id="tang_ying",
                                  location_id="yaohuo_ju", user_text="继续聊", trigger="free_question")
    assert [item["内容"] for item in context["最近对话"]] == ["kiln-question", "kiln-reply"]


def test_explicit_known_by_takes_precedence_over_location():
    config = app.load_living_world_config()
    characters = app.load_character_registry()["characters"]
    living = initialize_living_world("explicit-isolation", config, characters, 1_800_000_000_000)
    living["conversation"] = [
        {"speaker_id": "visitor", "to": "qianlong", "text": "not-witnessed", "location_id": "guren_ting",
         "known_by": ["qianlong", "stackchan"]},
        {"speaker_id": "qianlong", "to": "visitor", "text": "shared-witness", "location_id": "guren_ting",
         "known_by": ["qianlong", "tang_ying", "stackchan"]},
    ]
    context = living_prompt_context(living, config, characters, {}, actor_id="tang_ying",
                                  location_id="guren_ting", user_text="继续聊", trigger="free_question")
    assert [item["内容"] for item in context["最近对话"]] == ["shared-witness"]
