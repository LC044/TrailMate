"""Trip-scoped conversation preferences and user-authored nicknames."""
import json
import re

from ..memory.boundaries import PRIVATE, allowed, withdrawal
from .conversation import OPENING, voice_cue
from .presence import CARDS, PHRASES, RISK, Presence

ALIAS = re.compile(
    r"(?:说反了，|改一下，)?(?:以后|咱们|我|就)*(?:把|管)([\u4e00-\u9fff]{1,12}?)叫(?:作|做|成)?[「“\"]?([\u4e00-\u9fff]{2,8})[」”\"]?(?:吧)?[。！!，, ]*$"
)
RETIRE = re.compile(r"(?:别|不要|不许)再?(?:拿|叫|提(?!醒)|用)(.{1,14}?)(?:开玩笑|打趣|这个梗|这个外号)?(?:了|啦)?[。！! ]*$")
DIRECT = re.compile("记得|外号|叫啥|叫什么|接个梗")
UNSAFE = re.compile("去世|葬礼|生病|事故|受伤|住院|危险|救命|急弯|疲劳|犯困|刹车|吓死|车祸")


class Rapport:
    def __init__(self, owner):
        self.owner = owner
        self.presence = Presence()
        raw = owner.get(0, "setting", "rapport_v1")
        self.state = json.loads(raw) if raw else {"aliases": {}, "muted": [], "humor": 0, "listening": False}

    def save(self):
        self.owner.save(0, "setting", "rapport_v1", json.dumps(self.state, ensure_ascii=False))

    def observe(self, text, day):
        s = self.state
        aliases = s["aliases"]
        restore = re.fullmatch(r"(?:可以再聊|可以再提|重新聊|恢复聊)(.{1,20}?)(?:了|吧)?", text)
        if restore and restore[1] in s["muted"]:
            s["muted"] = [w for w in s["muted"] if w != restore[1]]
            self.save()
            return
        word = withdrawal(text)
        if word:
            if word not in s["muted"]:
                s["muted"].append(word)
            for key, item in list(aliases.items()):
                if word in (key, item["name"]):
                    s["muted"].extend(w for w in (key, item["name"]) if w not in s["muted"])
                    del aliases[key]
            self.save()
            return
        if PRIVATE.search(text):
            return
        before = (s["humor"], s["listening"], s.get("advice"))
        if re.search("以后.*(?:吐槽|难过|抱怨).*(?:别劝|别给建议|听我说|别讲道理)", text):
            s["listening"] = True
            s.pop("advice", None)
        if re.search("以后.*(?:可以给建议|想听建议|可以劝我)", text):
            s["listening"] = False
            if getattr(self.owner, "relationship", None):
                s["advice"] = True
        if re.search("以后.*(?:别|不要|不许).*(?:开玩笑|调侃|接梗)", text) and "拿" not in text:
            s["humor"] = -1
        elif re.search("以后.*(?:可以|多).*(?:开玩笑|调侃|接梗)", text):
            s["humor"] = 2
        elif not getattr(self.owner, "relationship", None) and s["humor"] >= 0 and re.search("这个梗我喜欢|这梗不错|这个笑话好笑|这句好笑|这个梗好笑", text):
            s["humor"] = min(2, s["humor"] + 1)
        retire = RETIRE.search(text)
        name = ALIAS.fullmatch(text)
        if retire:
            word = retire[1]
            if word in ("这个", "它", "这事", "这件事", "这个梗"):
                word = s.get("last", "")
            if word:
                if word not in s["muted"]:
                    s["muted"].append(word)
                for key, item in list(aliases.items()):
                    if word in (key, item["name"]):
                        if key not in s["muted"]:
                            s["muted"].append(key)
                        del aliases[key]
        elif name and not UNSAFE.search(text):
            key, nick = name[1], name[2].removesuffix("吧")
            if key in aliases and aliases[key]["name"] != nick:
                s["muted"].append(aliases[key]["name"])
            s["muted"] = [w for w in s["muted"] if w not in (key, nick)]
            aliases[key] = {"name": nick, "day": day, "quote": text, "heard": None}
            s["last"] = nick
        if retire or name or (s["humor"], s["listening"], s.get("advice")) != before:
            self.save()

    def heard(self, sentence, day):
        for word in PHRASES:
            if word in sentence and self.state.get("echo", {}).get(word) != day:
                self.state.setdefault("echo", {})[word] = day
                self.save()
        for item in self.state["aliases"].values():
            if item["name"] in sentence and item["day"] <= day:
                self.state["last"] = item["name"]
                item["heard"] = day
                self.save()
                break

    def permits(self, content):
        return allowed(content, self.state["muted"])

    def filter_history(self, messages):
        """Keep a reply with its own user turn or omit the pair together."""
        result = []
        pending = None
        for message in messages:
            if message["role"] == "user":
                pending = message if self.permits(message["content"]) else None
            elif pending:
                if self.permits(message["content"]):
                    result.extend((pending, message))
                pending = None
        if pending:
            result.append(pending)
        return result

    def allows(self, content):
        return self.permits(content) and self.state["humor"] >= 0 and not any(
            item["name"] in content for item in self.state["aliases"].values()
        )

    def known_name_question(self, text, day):
        return (
            re.fullmatch(r"(?:这趟行程|这次旅行)?你?还?记得我.{1,18}(?:外号|名字|叫什么)(?:吗)?[？?。]?", text)
            and not re.search("提醒|拍照|切换|改道|查|帮我|记录|账|设置|天气|路线|时间轴", text)
            and any(key in text and item["day"] <= day for key, item in self.state["aliases"].items())
        )

    def context(self, text, day):
        s = self.state
        notes = []
        if s["muted"]:
            notes.append("不要重提对方已撤回的话题、偏好、外号或玩笑。")
        if s["listening"]:
            notes.append("对方希望吐槽时只听，不劝解，主动求建议时再给。")
        if voice_cue(text) == "倾听":
            notes.append("这次对方在分享失落或想要陪伴，别拿这件事取笑，也不用替别人找理由。")
        if s["humor"] < 0:
            notes.append("对方明确不想被调侃，不开玩笑。")
        if voice_cue(text) not in ("倾听", "求建议") and not UNSAFE.search(text) and (s["humor"] >= 0 or DIRECT.search(text)):
            if s["humor"] >= 2 and not RETIRE.search(text) and not any(w in text for w in s["muted"]):
                notes.append("对方喜欢轻松接梗，合适时可顺着玩笑聊。")
            for key, item in reversed(list(s["aliases"].items())):
                if not self.permits(item["quote"]) or item["day"] > day or not (key in text or item["name"] in text):
                    continue
                if (
                    item["heard"] is not None
                    and day - item["heard"] < 2
                    and not DIRECT.search(text)
                    and item["name"] not in text
                ):
                    continue
                notes.append(
                    f"第{item['day']}天，{key}的外号是「{item['name']}」，指的是物件，不是对方的称呼。原话仅作记忆：{item['quote']}"
                )
                break
        return " ".join(notes)


def companion_context(rapport, question, bb, personality, custom=False, *, conversational=True):
    if bb.cognitive_load != "low":
        return ""
    taste = ""
    if conversational and not custom and not UNSAFE.search(question) and not RISK.search(question):
        card = CARDS.get(personality)
        if card and voice_cue(question) == "闲聊" and rapport.presence.current() != "care":
            taste = card.taste
        plan = rapport.presence.plan(question, personality, rapport.state, bb.trip_day)
        relationship = getattr(getattr(rapport, "owner", None), "relationship", None)
        hint = ""
        if relationship and card:
            hint = relationship.detail_request(question, bb) or relationship.hint(question, bb)
        musing = getattr(getattr(rapport, "owner", None), "musing", None)
        scene = musing.context(question, bb) if musing and card else ""
        taste = " ".join(filter(None, (taste, plan, hint, scene)))
    elif not custom and question.startswith(OPENING) and personality in CARDS:
        taste = CARDS[personality].taste
    reality = "你是数字旅伴，有审美和想象力，没有真实童年或身体。位置不代表看到了现场。" "不虚构目击、班次、告示、物品位置或过去的对话。想象和亲历要分清。"
    return " ".join(filter(None, (taste, reality, rapport.context(question, bb.trip_day))))
