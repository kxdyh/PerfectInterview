import re


_QUESTION_STORY_PREFIXES = (
    re.compile(
        r"^.*?面试官[^？?]{0,100}?(?:转去问|转而问|接着问|继续追问|又追问|追问|"
        r"一般(?:会)?这么问|通常(?:会)?这么问|会问到|会问|问到|问了)\s*[:：，,、]?\s*",
        re.IGNORECASE,
    ),
    re.compile(r"^.{0,100}?(?:立刻|马上|接着|继续|随后|然后|又)?追问(?:了|道)?\s*[:：，,、]\s*", re.IGNORECASE),
    re.compile(r"^(?:高频追问|常见追问|追问|面试官提问|技术题)\s*[:：]\s*", re.IGNORECASE),
    re.compile(
        r"^(?:下面|接下来)(?:我们)?(?:聊|讨论|看|讲|问)(?:几个|一些|一道|一题)?"
        r"(?:技术问题|技术题|八股|面试题|问题)[。.!！,，：:\s]+",
        re.IGNORECASE,
    ),
)
_QUOTE_EDGES = " \t\r\n\"'“”‘’「」『』《》`"
_LEFTOVER_NARRATIVE = re.compile(r"^(?:面试官.{0,12}(?:问|追问|会问)|高频追问)\b", re.IGNORECASE)


def clean_question_stem(text: str) -> str:
    """Remove interview-story prefixes and quote wrappers from a question stem."""

    value = " ".join(text.split()).strip(_QUOTE_EDGES)
    while True:
        previous = value
        for pattern in _QUESTION_STORY_PREFIXES:
            value = pattern.sub("", value, count=1).strip(_QUOTE_EDGES + "，,:：、-—")
        if value == previous:
            break
    value = re.sub(r"\s+([，。！？；：,.!?;:])", r"\1", value)
    value = value.strip(_QUOTE_EDGES)
    if _LEFTOVER_NARRATIVE.search(value):
        return ""
    return value
