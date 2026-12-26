"""Short read-only queries. Run separately from the long-lived planning worker."""

import asyncio
import json
import re
import time

import httpx

from ..brain.dispatch import digits
from .ledger import Conflict, Missing

POI = {
    "加油站": "gas_92",
    "充电站": "ev_charger",
    "快充站": "ev_charger",
    "酒店": "oxygen_hotel",
    "供氧酒店": "oxygen_hotel",
    "修车厂": "auto_repair",
    "垭口": "pass",
    "服务区": "all",
    "民宿": "all",
    "餐馆": "all",
    "停车场": "all",
    "面馆": "all",
}
LOCATION = "|".join(sorted(POI, key=len, reverse=True))


def parse_lookup(text):
    s = re.sub(r"[\s，,。？！!?]", "", text)
    s = re.sub(
        r"^(?:请|麻烦你)?(?:帮我|给我|替我)?(?:后台)?(?:用地图|用高德|允许地图)?(?:找一找|查一查|找一下|查一下|查查|看看|搜搜|搜一下|查|找|搜)?",
        "",
        s,
    )
    match = re.fullmatch(
        rf"(?:今晚住的地方|酒店|今晚的住宿|(?:前面|前方|附近|周边|最近|沿途)(?:[零一二两三四五六七八九十百\d]+公里以?内?)?(?:有没?有?|哪里有|哪有|的|找个|最近的)?(?:{LOCATION})(?:在哪儿?|在哪里|还有多远|吗|呢|有没有)?)",
        s,
    )
    if match:
        name = next((k for k in sorted(POI, key=len, reverse=True) if k in s), "酒店")
        radius = re.search(r"(\d+)公里", digits(s))
        km = int(radius[1]) if radius else 30
        if 0 < km <= 300:
            return {"place": name, "km": km}
    if m := re.fullmatch(
        r"([\u4e00-\u9fa5]{0,8}?)(?:的)?(?:现在|当前|今天)?(?:天气|气温)(?:怎么样|如何|多少度|是多少|情况)?",
        s,
    ):
        if re.search(
            "喜欢|觉得|我|不要|不用|想|真|问|明天|后天|昨天|如果|不要|别|不查|预报|晚上|下午|早上|下周|周末|后面",
            s,
        ):
            return None
        return {
            "city": ""
            if m[1] in ("这里", "当地", "附近", "现在", "当前", "今天")
            else m[1]
        }
    return None


async def lookup(host, data, metrics):
    request = parse_lookup(data["goal"])
    if not request:
        return None
    instruction = data.get("constraints", {}).get("instruction", "")
    unverified = False
    if instruction:
        for line in instruction.splitlines():
            new = re.split("补充|改成|再加", line)[-1]
            changed = parse_lookup(new)
            if changed:
                request = changed
            elif "place" in request and (
                m := re.fullmatch(
                    r"(?:只查|改为)?(\d{1,3})公里(?:以?内)?", digits(new.strip("。 "))
                )
            ):
                request["km"] = int(m[1])
                if not 0 < request["km"] <= 300:
                    return None
            elif request.get("place") in ("酒店", "供氧酒店", "民宿") and re.search(
                "停车场|预算", new
            ):
                unverified = True
            else:
                return None
    bb = host.blackboard
    online = host.fast_brain.network_tier != "L3" and data.get("allow_maps") is True
    book = host.fast_brain.roadbook
    if bb.gps_unavailable and not request.get("city"):
        return "还没有可靠定位，暂时查不到当前位置附近的信息。", False
    lat, lng = bb.lat, bb.lng
    if "city" in request:
        city = request["city"]
        metrics["tools"] += 1
        result = await book.query_amap_weather_or_poi(
            "weather" if city else "regeo", city, lat, lng, online=online
        )
        live = result.get("weather_live")
        if not live or live.get("temperature") is None:
            return "暂时没有可核实的天气数据。", False
        return (
            f"{city or '当地'}{live.get('weather') or ''}，气温约{float(live['temperature']):g}度。",
            True,
        )
    name, km = request["place"], request["km"]
    cat = POI[name]
    rows = []
    if not bb.off_route:
        metrics["tools"] += 1
        rows = await asyncio.to_thread(
            book.search_ahead_places, lat, lng, category=cat, max_km=km
        )
    hits = [
        (float(r["dist_km"]), r["name"])
        for r in rows
        if r.get("name")
        and r.get("dist_km") is not None
        and (cat != "all" or name in r["name"])
        and (name != "快充站" or "快充" in r["name"])
    ]
    if (
        online
        and book.has_amap
        and host.fast_brain.network_tier != "L3"
        and data.get("allow_maps")
    ):
        try:
            metrics["tools"] += 1
            res = await asyncio.wait_for(
                book.query_amap_weather_or_poi(
                    "poi", name, lat, lng, radius_m=min(km, 50) * 1000
                ),
                3,
            )
            hits.extend(
                (float(p["distance_km"]), p["name"])
                for p in res.get("pois", [])
                if p.get("name") and 0 < float(p.get("distance_km") or 0) <= km
            )
        except (
            httpx.HTTPError,
            TimeoutError,
            OSError,
            ValueError,
            TypeError,
            KeyError,
        ):
            pass
    if not hits:
        return f"现有资料里没查到附近的{name}。", False
    distance, place = min(hits)
    suffix = "，空房还需核实" if name in ("酒店", "供氧酒店", "民宿") else ""
    if unverified:
        suffix = "，停车、价格和空房还需核实"
    return (
        f"查询时附近有{place[:35]}，直线约{distance:.1f}公里{suffix}。",
        not unverified,
    )


async def run_lookup(service, job):
    store = service.store
    start = time.monotonic()
    metrics = {"tools": 0, "model_calls": 0}
    task = asyncio.create_task(lookup(service.host, json.loads(job["input"]), metrics))
    try:
        async with asyncio.timeout(8):
            while not task.done():
                if job["trip_id"] != service.host.active_trip_id or not service.enabled:
                    await asyncio.to_thread(store.finish, job, "queued", "TRIP_CHANGED")
                    return
                await asyncio.to_thread(store.heartbeat, job)
                await asyncio.wait({task}, timeout=0.25)
            answer = task.result()
        if job["trip_id"] != service.host.active_trip_id or not service.enabled:
            await asyncio.to_thread(store.finish, job, "queued", "TRIP_CHANGED")
            return
        if not answer:
            await asyncio.to_thread(
                store.finish, job, "waiting_input", "NEED_LOCATION_OR_FILTER"
            )
            return
        line, ok = answer
        await asyncio.to_thread(
            store.finish,
            job,
            "succeeded" if ok else "partial",
            payload={
                "summary": line,
                "refs": [],
                "missing": [] if ok else [line],
                "notes": [],
                "order": [],
            },
            metrics={
                **metrics,
                "elapsed_ms": round((time.monotonic() - start) * 1000),
            },
            valid_until=store.now() + 120000,
        )
    except (Conflict, Missing):
        raise
    except asyncio.CancelledError:
        await asyncio.to_thread(store.finish, job, "queued", "SHUTDOWN")
        raise
    except Exception as exc:  # noqa: BLE001 - isolate unavailable map and weather providers
        await asyncio.to_thread(store.finish, job, "failed", type(exc).__name__)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
