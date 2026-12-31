"""Trip-local restrictions for derived memories. Original journal entries stay intact."""
import json
import re

SUPPRESS = re.compile(
    r"(?:别再提|别提|不要再提|别聊|不喜欢|忘掉|忘记|删掉|不想聊|不想看)(?:了|关于)?([^，。！？；、]{1,20})"
)
SENSITIVE = re.compile(r"密码|密钥|手机号|身份证|住址|病历|用药|血压|[0-9]{6}")
PRIVATE = re.compile(r"别(?:再)?记(?:住|下|录|了|进)|不要记|不用记|不许记|不留记录|别存|不要存|(?:^|[，。 ]|请|帮我)(?:忘掉|忘记我|删掉)")
FORGET = re.compile(
    r"(?:(?:^|[，。 ]|请|帮我)(?:忘掉|忘记|删掉)|别再聊|别再提(?!醒)|不要再提(?!醒)|别提(?!醒)|别聊)(?:关于)?(?:我(?:喜欢|想拍|想看|爱喝))?"
    r"([^，。！？、]{1,24}?)(?:这件事|这回事|这个话题)?(?:了|吧)?[。！ ]*$"
)
CANCEL = re.compile(r"(?:不想|不打算|不用再|不再想)(?:再)?(?:拍到?|看到?|见到)(.{1,20}?)(?:了)?[。！ ]*$")
REVERSE = re.compile(r"^我(?:现在|已经)?不(?:再)?(喝|吃|听)([^，。！？]{1,16})了[。！ ]*$")


def withdrawal(text):
    if re.search(r"假如|如果|要是|是不是|[?？]|吗[。 ]?$", text):
        return ""
    match = FORGET.search(text) or CANCEL.search(text)
    if match and match[1] not in {"这个", "它", "这事", "这件事", "这个梗"}:
        return match[1]
    return ""


def blocked_words(conn, trip):
    row = conn.execute(
        "SELECT body FROM companion_notes WHERE trip_id=? AND day=0 AND kind='setting' AND tag='rapport_v1'",
        (trip,),
    ).fetchone()
    return tuple(json.loads(row[0]).get("muted", ())) if row else ()


def allowed(text, blocked):
    return not PRIVATE.search(text) and not any(word in text for word in blocked)
