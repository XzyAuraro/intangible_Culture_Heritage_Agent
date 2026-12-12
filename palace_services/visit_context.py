"""Same-visit recall, independent of the current gallery's exhibit evidence."""

import re
from typing import Any


def query_intent(text: str) -> str:
    if re.search(r"(?:带我|前往|切换到|返回|回到|我要去|我想去|去参观)", text):
        return "navigation"
    previous = re.search(r"刚才|之前|刚刚|上一个馆|上个馆|先前", text)
    if previous and re.search(r"比较|相比|区别|不同|相同", text):
        return "compare"
    if re.search(r"回顾|还记得|上一个馆|上个馆", text) or (
        previous and re.search(r"(?:讲|说|问|聊|介绍|解释)(?:了|过|的|什么)|怎么解释|告诉过|告诉我", text)
    ):
        return "recall"
    return "current"


def is_followup(text: str) -> bool:
    """Only explicit references to the conversation can bring dialogue history into a new turn."""
    return bool(re.search(
        r"继续(?:说|讲|聊|解释|介绍)|接着(?:说|讲|聊)|再说详细|再讲详细|"
        r"(?:刚才|刚刚|上一句|上一轮|上次)(?:.{0,6})(?:那个|那件|说|讲|聊|问|回答|问题)|"
        r"没听懂|听不懂|简单(?:一点|点)|通俗一点|换个说法",
        text,
    ))


def visit_recall(state: dict[str, Any], character_id: str, text: str,
                 galleries: list[dict[str, Any]]) -> dict[str, Any]:
    targets = {g['id'] for g in galleries if any(
        alias and alias in text for alias in (
            g['id'], g['name'], *g.get('zone', '').removesuffix('区域').removesuffix('区').split('与')
        )
    )}
    names = {g['id']: g['name'] for g in galleries}
    visible = [e for e in state.get('memory_events', [])
               if character_id in e.get('known_by', [])
               and e.get('type') in {'visitor_question', 'answer_given'}
               and e.get('gallery_id') in names
               and (not targets or e.get('gallery_id') in targets)
               and e.get('topic') != '参观回顾'
               and query_intent(e.get('question_text') or e.get('text', '')) not in {'recall', 'compare'}]
    # Answers enter memory only after display/start receipts, never just generation.
    answers = [e for e in visible if e['type'] == 'answer_given'][-3:]
    records = answers or [e for e in visible if e['type'] == 'visitor_question'][-2:]
    if not records:
        return {'text': '这次参观还没有找到我能引用的那段对话记录。你可以提醒我当时的问题，我不会把资料介绍当作已经讲过的话。', 'ids': []}
    parts = []
    for item in records:
        name = names[item['gallery_id']]
        excerpt = item['text'][:200] + ('……' if len(item['text']) > 200 else '')
        if item['type'] == 'answer_given':
            parts.append(f"在{name}，有一段已展示或开始播放的回答摘录：{excerpt}")
        else:
            parts.append(f"在{name}，你问过：{excerpt}。这条记录还不能证明回答已经播放。")
    return {'text': ' '.join(parts) + '这些是本次参观记录，不代表你已经听完或认同。',
            'ids': [e['id'] for e in records]}
