"""A life story (P4 of docs/mind-plan.md): weekly chapters condensed from the journal.

Every CHAPTER_DAYS days, that stretch of journal entries becomes a chapter with a title and a few sentences
("The rainy week we built the first hut"), written by the model in the person's voice. The journal and plan
prompts carry the story so far, so a person has a past to refer to and doesn't write the same entry twice.
This is the "sleep-time memory rewriting" idea from CLAUDE.md, put to use.
"""
from __future__ import annotations

CHAPTER_DAYS = 7
KEEP_CHAPTERS = 12
IN_PROMPT = 5

SYSTEM = ("You are the memory of one person in a small, primitive world. Looking back over a stretch of their "
          "life, you tell it as one chapter of their story, in their own voice. Reply with JSON only.")
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}, "summary": {"type": "string"}},
          "required": ["title", "summary"]}


def due(mind) -> tuple[int, int] | None:
    """(from_day, to_day) of a chapter that's ready to be written, or None."""
    last = mind.chapters[-1]["to_day"] if mind.chapters else 0
    days = [j["day"] for j in mind.journal if j["day"] > last]
    if days and max(days) - last >= CHAPTER_DAYS:
        return last + 1, last + CHAPTER_DAYS
    return None


def build_prompt(mind, name: str, span: tuple[int, int]) -> str:
    a, b = span
    entries = [f"Night {j['day']}: {j['text']}" for j in mind.journal if a <= j["day"] <= b]
    lines = [f"This is {name}'s life, days {a} to {b}."]
    if mind.chapters:
        lines.append("Earlier chapters: " + " ".join(f'"{c["title"]}" (days {c["from_day"]}-{c["to_day"]}).'
                                                    for c in mind.chapters[-IN_PROMPT:]))
    if getattr(mind, "aspiration", ""):
        lines.append(f"What they want from life: {mind.aspiration}")
    lines += ["Their journal for these days:", *entries, "",
              'Answer with a JSON object: "title": a short title for this chapter of their life, in their words '
              '(what it was about, not "Days 1 to 7"); "summary": 3 or 4 sentences in the first person on what happened, '
              "what changed in them, and who mattered. Don't list chores; tell what it meant."]
    return "\n".join(lines)


def read(reply) -> dict:
    if not isinstance(reply, dict) or not str(reply.get("summary", "")).strip():
        raise ValueError("the chapter reply had no summary")
    return {"title": str(reply.get("title") or "A stretch of days").strip()[:80],
            "summary": str(reply["summary"]).strip()[:700]}


def install(mind, chapter: dict, span: tuple[int, int]) -> None:
    mind.chapters.append({"from_day": span[0], "to_day": span[1], **chapter})
    del mind.chapters[:-KEEP_CHAPTERS]


def story_lines(mind, full: bool = True) -> list[str]:
    """For prompts: the story so far (full: titles and summaries; brief: the latest chapter only)."""
    if not mind.chapters:
        return []
    if not full:
        c = mind.chapters[-1]
        return [f'The last chapter of their life, "{c["title"]}": {c["summary"]}']
    return ["Their story so far: " + " ".join(f'"{c["title"]}" (days {c["from_day"]}-{c["to_day"]}): {c["summary"]}'
                                              for c in mind.chapters[-IN_PROMPT:])]
