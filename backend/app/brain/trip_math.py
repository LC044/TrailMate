"""Pure, explicit travel arithmetic. Never infer a missing operand or mutate the trip."""
import re
from decimal import Decimal, ROUND_HALF_UP

DIGITS = "零一二三四五六七八九"
NUMBER = re.compile(r"[零〇一二两三四五六七八九十百千]+")
N = r"(\d{1,6}(?:\.\d{1,3})?)"


def _integer(match: re.Match) -> str:
    text = match[0].replace("两", "二").replace("〇", "零")
    if all(c in DIGITS for c in text):
        return "".join(str(DIGITS.index(c)) for c in text)
    total, prev, digit = 0, 10000, None
    for c in text:
        if c in DIGITS:
            if digit:
                return match[0]
            digit = DIGITS.index(c)
        else:
            unit = {"十": 10, "百": 100, "千": 1000}[c]
            if unit >= prev or (not digit and not (total == 0 and unit == 10)):
                return match[0]
            total += (digit or 1) * unit
            digit, prev = None, unit
    if digit and prev > 10 and "零" not in text:
        return match[0]  # 一百二 is ambiguous
    return str(total + (digit or 0))


def _fmt(value: Decimal) -> str:
    return format(value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP), "f").rstrip("0").rstrip(".")


def _time(text: str) -> str | None:
    match = re.fullmatch(
        r"(凌晨|早上|上午|中午|下午|晚上)?(\d{1,2})(?:点|:)(半|1刻|3刻|\d{1,2}分?)?"
        r"(再过|过|加上|加|往后推|提前|往前推|减去)(?:(\d{1,3})个?小时)?(?:(\d{1,3})分钟)?"
        r"(?:后)?(?:是|到|等于)?(?:几点(?:几分)?|什么时间|什么时候)",
        text,
    )
    if not match:
        return None
    period, hour, minute, op, hours, minutes = match.groups()
    h = int(hour)
    m = {"半": 30, "1刻": 15, "3刻": 45}.get(minute)
    if m is None:
        m = int((minute or "0").rstrip("分"))
    if ":" in text and (not minute or not re.fullmatch(r"\d{2}", minute)):
        return None
    if h >= 24 or m >= 60 or not (hours or minutes) or (period and not 1 <= h <= 12):
        return None
    if (period == "下午" and h == 12) or (period == "上午" and h == 12):
        return None
    if period in ("下午", "晚上", "中午") and h < 12:
        if period == "中午" and h > 2:
            return None
        h += 12
    elif period in ("凌晨", "晚上") and h == 12:
        h = 0
    delta = int(hours or 0) * 60 + int(minutes or 0)
    if op in ("提前", "往前推", "减去"):
        delta = -delta
    days, clock = divmod(h * 60 + m + delta, 1440)
    prefix = {0: "", 1: "次日", -1: "前一天"}.get(days, f"{abs(days)}天{'后' if days>0 else '前'}")
    return f"{prefix}{clock//60}点{clock%60:02d}分"


def calculate_trip_answer(utterance: str) -> str | None:
    if not 0 < len(utterance) <= 100:
        return None
    if re.search(r"\d[，,]\d", utterance):
        return None
    text = re.sub(r"[\s，,。！？?!]", "", utterance.replace("：", ":"))
    text = re.sub(r"^(?:请问|帮我算一下|算一下|帮我算算)", "", text)
    text = re.sub(r"(?:只报时|只说时间|只说结果|只说答案|只说数字)$", "", text)
    # Protect compound units before normalizing spoken numerals.
    text = text.replace("千米", "公里").replace("一共", "总共").replace("公升", "升")
    text = re.sub(r"(?:^|(?<=升)|(?<=公里))每?(?:百|100)公里(?=油耗|耗油)", "单位里程", text)
    text = NUMBER.sub(_integer, text)
    if answer := _time(text):
        return answer
    text = text.replace("点", ".")
    # Normalize reversed operands without changing their units.
    text = re.sub(r"^单位里程(?:油耗|耗油)" + N + r"升(?:行驶|跑|开)" + N + r"公里", r"\2公里单位里程油耗\1升", text)
    text = re.sub(r"^" + N + r"元(\d{1,3}个?人)(?:平摊|均分|分摊)", r"\2平摊\1元", text)
    m = re.fullmatch(r"(?:全程|总共|总路程)" + N + r"公里(?:已走|已开|已行驶|走了|开了)" + N + r"公里(?:还剩|剩下|还要走)多少公里", text)
    if m:
        total, done = map(Decimal, m.groups())
        return _fmt(total - done) + "公里" if total >= done else None
    m = re.fullmatch(r"(?:行驶|跑了|跑|开了|开)?" + N + r"公里(?:耗油|用了|用油)" + N + r"升单位里程油耗(?:是多少|多少升|多少)", text)
    if m:
        distance, fuel = map(Decimal, m.groups())
        return _fmt(100 * fuel / distance) + "升" if distance else None
    m = re.fullmatch(r"(\d{1,3})个?人(?:平摊|均分|分摊)" + N + r"(?:元|块)?每人(?:多少|多少钱|多少元)", text)
    if m:
        count, amount = map(Decimal, m.groups())
        if count:
            avg = amount / count
            return ("约" if avg != Decimal(_fmt(avg)) else "") + _fmt(avg) + "元"
    m = re.fullmatch(
        r"(?:总共|预算|总预算)"
        + N
        + r"元?(?:早饭|早餐|油费|花了)"
        + N
        + r"元?(?:晚饭|晚餐|过路费|又花了)"
        + N
        + r"元?(?:余额是多少|还剩多少|剩多少)(?:元|钱)?",
        text,
    )
    if m:
        budget, first, second = map(Decimal, m.groups())
        return _fmt(budget - first - second) + "元"
    m = re.fullmatch(
        r"(?:时速|平均时速)" + N + r"(?:公里|公里每小时)?(?:开|行驶|跑)" + N + r"小时(?:能|可以)?(?:开|跑|走|行驶)?多少公里", text
    )
    if m:
        speed, hours = map(Decimal, m.groups())
        return _fmt(speed * hours) + "公里"
    m = re.fullmatch(
        r"(?:全程|行驶|跑|开)?"
        + N
        + r"公里(?:单位里程油耗|单位里程耗油|油耗)"
        + N
        + r"升(?:油价(?:每升)?"
        + N
        + r"元)?(?:需要|要|用|耗|油费|需)?(?:多少油|多少升油?|多少钱|多少元|是多少)",
        text,
    )
    if m:
        distance, consumption, price = m.groups()
        cost = text.endswith(("多少钱", "多少元")) or "油费" in text
        if cost and not price:
            return None
        fuel = Decimal(distance) * Decimal(consumption) / 100
        return _fmt(fuel * Decimal(price)) + "元" if cost else _fmt(fuel) + "升"
    return None
