"""Deterministic, explicit delegation only. The realtime path never awaits a model."""

import asyncio
import re
import sqlite3

from ..brain.dispatch import digits
from .ledger import ACTIVE, Conflict, Missing
from .lookup import parse_lookup
from ..memory.boundaries import withdrawal
from .review import SUPPRESS
from .schedule import reserve, scheduled_photos

PROGRESS = {
    "scheduled": "等晚上七点后停车时再整理",
    "queued": "还在排队",
    "running": "正在查资料",
    "paused": "已经暂停",
    "waiting_network": "在等网络或本地模型恢复",
    "waiting_input": "还需要补充资料",
    "waiting_approval": "有方案等你核对",
    "stale": "资料有变化，需要重新分析",
    "failed": "没能完成",
    "cancelled": "已取消",
    "partial": "有部分结果，还有信息待核实",
    "succeeded": "已经完成",
    "applying": "正在应用",
    "reconciling": "正在核对是否生效",
}


LABELS = {
    "quick_lookup": "途中查询",
    "route_plan": "行程分析",
    "guide_analysis": "攻略分析",
    "daily_review": "今日复盘",
    "artifact_job": "旅行报告",
}
TARGET = "(?:任务|委托|" + "|".join(LABELS.values()) + ")"


def clarify(tasks):
    labels = list(dict.fromkeys(LABELS.get(t["kind"], "其他委托") for t in tasks))
    if len(labels) > 1:
        return (
            "有多项委托，你指的是"
            + "还是".join(labels[:3])
            + "？请带上任务名称再说一次。"
        )
    return "有多项同类委托，请停车后在手账里选定要操作的任务。"


def route_limits(text):
    normalized = digits(text)
    result = {}
    m = re.search(r"(?<!第)(?<!\d)(\d{1,2})天", normalized)
    if m and 1 <= int(m[1]) <= 30:
        result["days"] = int(m[1])
    m = re.search(
        r"(?:每天|每日)(?:驾驶|开车|开)?(?:最多|不能超过|别超过|不超过|别开超过|最多开|控制在)(\d{1,2})个?小时",
        normalized,
    )
    if m and 0 < int(m[1]) < 24:
        result["max_drive_min"] = int(m[1]) * 60
    return result


def classify(text):
    text = re.sub(r"[\s，。！、？?!]", "", text)
    if text in ("算到哪了", "算到哪儿了", "查得怎么样了", "任务进度如何", "后台进度"):
        return "status"
    if text in (
        "算了不找酒店了今晚就住车里",
        "算了不找酒店了",
        "别找酒店了",
        "取消查询",
        "算了不用查了",
    ):
        return "stop_lookup"
    if re.fullmatch(
        r"(?:对了)?(?:第[一二三四五六七八九十0-9]+晚的?酒店别动|每天(?:最多|不超过|最多开|别开超过|开车不超过).{1,6}小时|最好有停车场.{0,10}|预算.{1,10}以内)",
        text,
    ):
        return "followup"
    if text == "刚才那个算得怎么样了" or re.fullmatch(
        rf"(?:刚才|上一个|那个)?(?:的)?(?:后台)?{TARGET}(?:进度|怎么样了|好了吗|做完了吗|到哪了|查得怎么样了)",
        text,
    ):
        return "status"
    for verb, action in [("暂停", "pause"), ("继续", "resume"), ("重试", "retry")]:
        if re.fullmatch(verb + rf"(?:刚才|上一个|那个)?的?(?:后台)?{TARGET}", text):
            return action
    if re.fullmatch(
        rf"(?:帮我)?(?:取消|停掉|撤销)(?:刚才|上一个|那个)?的?(?:后台)?{TARGET}",
        text,
    ):
        return "cancel"
    if re.match(
        rf"(?:给|把)?(?:刚才|上一个|那个)?的?{TARGET}(?:再加|补充|改成).+", text
    ):
        return "amend"
    if re.search(
        r"取消|拒绝|不要帮|别分析|别规划|不要分析|不要找|不用|别帮|别再|不想|先别|如果|假如|提醒我|算了|别查|不要查|不需要|不要规划|不要重新|不规划|不改道了",
        text,
    ):
        return None
    if parse_lookup(text):
        return "quick_lookup"
    if not re.search(
        r"帮我|替我|后台|麻烦你|请你|给我|请用云端|交给云端|^重新规划|^比较|^对比", text
    ):
        return None
    if re.search(r"(?:旅行|旅程|轨迹|行程|里程|爬升).{0,8}(?:报告|统计|打包)", text):
        return "artifact_job"
    if re.search(r"复盘.{0,6}(?:今天|今日)|(?:今天|今日).{0,6}复盘", text):
        return "daily_review"
    if "攻略" in text and re.search(r"分析|比较|对比|整理|研究|梳理|查一查", text):
        return "guide_analysis"
    if re.search(r"行程|路线|路书|驾驶时长|车程|自驾|几天|明后天", text) and re.search(
        r"规划|比较|对比|分析|重排|重新排|安排|评估|设计", text
    ):
        return "route_plan"
    return None


def recent_lookup(task, store):
    return (
        task["kind"] == "quick_lookup"
        and task["status"] in ("partial", "succeeded")
        and task["valid_until"] > store.now()
    )


def respond(service, trip, text, key, intent):
    store = service.store
    target = None
    if intent == "stop_lookup":
        hotel = "酒店" in text
        text, intent = "取消途中查询", "cancel"
    else:
        hotel = False
    if intent == "followup":
        pending = [
            t
            for t in store.listing(trip, limit=100, source="user")["tasks"]
            if (t["status"] in ACTIVE or recent_lookup(t, store))
            and t["kind"] in {"quick_lookup", "route_plan"}
        ]
        if "停车场" in text or "预算" in text:
            pending = [
                t
                for t in pending
                if t["kind"] == "quick_lookup"
                and re.search("酒店|住宿|今晚住", t["input"]["goal"])
            ]
        else:
            pending = [t for t in pending if t["kind"] == "route_plan"]
        if not pending:
            return None
        if len(pending) > 1:
            return clarify(pending)
        target = pending[0]["task_id"]
        text, intent = LABELS[pending[0]["kind"]] + "补充" + text, "amend"
    if intent in {"status", "cancel", "amend", "pause", "resume", "retry"}:
        tasks = store.listing(trip, limit=100, source="user")["tasks"]
        if target:
            tasks = [t for t in tasks if t["task_id"] == target]
        if not tasks:
            return "这趟旅行还没收到你的委托。"
        # Resolve the spoken subject only. A constraint can mention another task.
        subject = re.split("再加|补充|改成", re.sub(r"[\s，。！、？?!]", "", text), 1)[
            0
        ]
        kind = next((k for k, name in LABELS.items() if name in subject), None)
        if kind:
            tasks = [t for t in tasks if t["kind"] == kind]
            if hotel:
                tasks = [
                    t
                    for t in tasks
                    if re.search("酒店|住宿|今晚住", t["input"]["goal"])
                ]
            if not tasks:
                return f"这趟旅行没找到{LABELS[kind]}委托。"
        recent = "刚才" in subject
        if intent == "status":
            pending = [t for t in tasks if t["status"] in ACTIVE]
            if not recent and len(pending) > 1:
                return clarify(pending)
            task = tasks[0] if recent or not pending else pending[0]
            title = LABELS.get(task["kind"], "委托")
            progress = PROGRESS[task["status"]]
            if task["payload"] and task["status"] in {
                "partial",
                "succeeded",
                "waiting_approval",
            }:
                payload = task["payload"]
                if task["kind"] == "quick_lookup":
                    if task["valid_until"] <= store.now():
                        return "这条查询已过期，请重新查询。"
                    return payload["summary"]
                if payload.get("artifact"):
                    summary = f"报告已生成，包含{payload['artifact']['photos']}张照片"
                elif payload.get("plans"):
                    plan = payload["plans"][-1]
                    summary = f"核对了{len(plan['legs'])}段路线"
                    if plan["days"]:
                        summary += f"，分为{len(plan['days'])}天"
                elif payload.get("citations"):
                    summary = f"找到了{len(payload['citations'])}段攻略依据"
                else:
                    summary = "已整理可用资料"
                if payload.get("missing"):
                    summary += f"，还有{len(payload['missing'])}项待核实"
                return f"{title}{progress}。{summary}。详情在手账里。"
            return f"{title}{progress}。"
        states = {
            "retry": {"failed", "stale", "cancelled", "partial"},
            "pause": {"running", "queued", "waiting_network"},
            "resume": {"paused", "waiting_network"},
        }.get(intent, ACTIVE)
        active = [
            t
            for t in tasks
            if t["status"] in states
            or (intent in ("amend", "cancel") and recent_lookup(t, store))
        ]
        if len(active) > 1:
            return clarify(active)
        if not active or (recent and active[0]["task_id"] != tasks[0]["task_id"]):
            return "没有匹配的可操作委托，请停车后核对手账。"
        task = active[0]
        store.action(
            trip,
            task["task_id"],
            intent,
            task["revision"],
            key,
            {
                "instruction": text,
                **(route_limits(text) if task["kind"] == "route_plan" else {}),
            }
            if intent == "amend"
            else None,
        )
        return {
            "cancel": "已取消这项委托。",
            "pause": "委托已暂停。",
            "resume": "继续处理这项委托。",
            "retry": "已安排重新分析。",
            "amend": "新要求记下了，我会重新分析。",
        }[intent]
    if intent not in service.kinds:
        return None
    data = {
        "goal": text,
        "allow_cloud": bool(
            getattr(service.settings, "slow_agent_allow_cloud", False)
            and re.search("允许云端|交给云端|请用云端", text)
            and not re.search("不允许|不要|别用", text)
        ),
    }
    if intent == "route_plan":
        data["constraints"] = route_limits(text)
    if intent == "quick_lookup":
        data["allow_cloud"] = False
        data["allow_maps"] = bool(re.search("用地图|用高德|允许地图", text))
    store.submit(trip, key, intent, data)
    if intent == "quick_lookup":
        return "收到，我来查一下。"
    return "委托收到了，我在后台分析。你可以随时问我任务进度。"


async def delegate(service, text, turn):
    if service.settings.slow_agent_mode != "active":
        return None
    if scheduled_photos(text) and "daily_review" in service.kinds:
        try:
            await asyncio.to_thread(
                reserve,
                service.store,
                service.host.active_trip_id,
                text,
                f"dialogue:{turn}",
                turn,
                service.host.blackboard.trip_day,
            )
            return "记下了，晚上七点后停车时，我会从今天已有的照片里挑选。"
        except (sqlite3.Error, Conflict, Missing, ValueError):
            return "没能确认选片委托，请稍后查看手账。"
    match = SUPPRESS.search(text)
    subject = withdrawal(text) or (match[1].rstrip("了吧啊") if match else "")
    if subject:
        try:
            await asyncio.to_thread(
                service.reviews.withdraw,
                service.host.active_trip_id,
                subject,
            )
            if hasattr(service.host, "companion"):
                service.host.companion.returns.clear()
        except sqlite3.Error:
            return "这次没能保存撤回，请稍后再试。"
    intent = classify(text)
    if not intent:
        return None
    trip = service.host.active_trip_id
    try:
        reply = await asyncio.to_thread(
            respond, service, trip, text, f"dialogue:{turn}", intent
        )
        if reply and hasattr(service, "lookup_ready"):
            service.lookup_ready.set()
        return (
            reply
            if service.host.active_trip_id == trip
            else "旅程刚切换，请核对委托列表。"
        )
    except (sqlite3.Error, Conflict, Missing, ValueError):
        return "暂时没能确认委托状态，稍后可以在手账里查看。"
