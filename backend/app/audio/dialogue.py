"""Local dialogue rules. Partial transcripts can never invoke tools."""
import re
from collections import OrderedDict


class VoiceRequests:
    """Keep the newest upload for each tab without retaining audio."""

    def __init__(self):
        self.latest: OrderedDict[str, int] = OrderedDict()

    def accept(self, client: str, seq: int) -> bool:
        if not client:
            return True
        if len(client) > 80 or seq <= self.latest.get(client, -1):
            return False
        self.latest[client] = seq
        self.latest.move_to_end(client)
        if len(self.latest) > 128:
            self.latest.popitem(last=False)
        return True


def addressed(text: str, names: list[str], mode: str, *, explicit: bool, follow_up: bool) -> bool:
    if mode == "solo" or explicit:
        return True
    prefix = re.sub(r"^(?:嘿|喂|你好|嗨)?[\s，,。！!]*", "", text.strip()).casefold()
    if any(name and prefix.startswith(name.casefold()) for name in names):
        return True
    if mode != "group":
        return False
    if re.match(r"(?:老公|老婆|妈妈|爸爸|儿子|女儿|宝贝|你们|哥[哥]?|姐[姐]?)", prefix):
        return False
    return follow_up and bool(re.match(
        r"(?:好|行|嗯|对|不|可以|是|要|没错|算了|继续|接着|换一个|第[一二三四五]|就这个|就这样)", prefix
    ))


def repair(text: str) -> str:
    # Only replace the destination in an explicit, single-clause correction.
    return re.sub(
        r"^((?:(?:今天|明天|我们|咱们|先|帮我){0,3})(?:导航到|改去|去))"
        r"[\u4e00-\u9fff]{2,10}[，,。… ]+(?:不对|说错了|我说错了)[，,。… ]*(?:改去|去|改到|到)([^，,。！？]+[。！？]?)$",
        r"\1\2", text.strip(),
    )


def resume_requested(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:请|你)?(?:接着|继续)(?:刚才的?|之前的?|上次的?)?(?:说|讲|聊|话题)(?:下去|吧)?[。！？!？]*",
        text.strip(),
    ))
