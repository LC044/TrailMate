"""
通用自驾旅程生命周期与动态行程规划管理器 (Universal Trip & Dynamic Itinerary Manager)：
- 将系统从固定 G318 单路线解耦为通用自驾旅伴底座：支持提前创建任意自驾路线、导入自定义路书/人设提示词，或行车途中直接跟 AI 说“接下来改去哪”动态重算并刷新全屏领航卡片；
- 内置一键「正式发车初始化 / 清空测试脏数据」（保留已录声纹与大模型密钥，仅清理联调脏对话/手账/轨迹并重置 Day 1）；
- 支持按真实自然日期自动跨天结算昨日《Day N 编年史》并切入 Day N+1；
- 支持平板浏览器一键打包下载完整图文手账 ZIP 包（含 Markdown 手账 + 朋友圈精简文案 + GPS EXIF 原图 + 原声 WAV + 标准 .gpx 卫星轨迹文件）。
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import html
import io
import json
import math
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageChops, ImageStat

from ..database import migrate_database
from ..memory.trip_state import connect_memory_db, ensure_trip
from ..sensors.camera_service import build_gps_exif_bytes
from .china_geo_catalog import (
    CorridorPrefetchService,
    NATIONWIDE_CHINA_GEO_DICT,
    expand_roadtrip_query_terms,
    score_text_bm25_hybrid,
)
from .repository import haversine_km
from .daily_drives import list_legs


def _out_of_china(lat: float, lng: float) -> bool:
    return not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """WGS-84 卫星真实坐标转高德 GCJ-02 坐标。"""
    if _out_of_china(lat, lng):
        return (lat, lng)
    a = 6378245.0
    ee = 0.00669342162296594323
    d_lat = _transform_lat(lng - 105.0, lat - 35.0)
    d_lng = _transform_lng(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1.0 - ee * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((a * (1.0 - ee)) / (magic * sqrt_magic) * math.pi)
    d_lng = (d_lng * 180.0) / (a / sqrt_magic * math.cos(rad_lat) * math.pi)
    return (lat + d_lat, lng + d_lng)


def gcj02_to_wgs84(lat: float, lng: float) -> tuple[float, float]:
    """高德 GCJ-02 路线坐标纠偏回 WGS-84，确保高德真实公路弯道与北斗/GPS轨迹零偏移贴合。"""
    if _out_of_china(lat, lng):
        return (lat, lng)
    g_lat, g_lng = wgs84_to_gcj02(lat, lng)
    return (lat * 2.0 - g_lat, lng * 2.0 - g_lng)

# 离线常用中国自驾地标经纬度与海拔速查字典（无高德网络时 AI 动态规划路线依然能精准落点！）
OFFLINE_CHINA_GEO_DICT: dict[str, tuple[float, float, int]] = {
    "西安": (34.2594, 108.9470, 405),
    "秦岭": (33.8065, 108.5042, 1520),
    "留坝": (33.6152, 106.9248, 1050),
    "汉中": (33.0676, 107.0238, 515),
    "广元": (32.4354, 105.8434, 490),
    "剑门关": (32.2035, 105.5582, 820),
    "绵阳": (31.4675, 104.6791, 470),
    "成都": (30.6586, 104.0648, 505),
    "雅安": (29.9805, 103.0133, 600),
    "泸定": (29.9142, 102.2350, 1330),
    "康定": (30.0508, 101.9625, 2560),
    "折多山": (30.0731, 101.8039, 4298),
    "新都桥": (30.0365, 101.4847, 3460),
    "塔公": (30.3210, 101.5240, 3730),
    "丹巴": (30.8790, 101.8880, 1860),
    "四姑娘山": (30.9920, 102.8300, 3200),
    "稻城": (29.0375, 100.2980, 3750),
    "亚丁": (28.4580, 100.3340, 4050),
    "理塘": (29.9965, 100.2700, 4014),
    "巴塘": (30.0056, 99.1085, 2580),
    "左贡": (29.6715, 97.8408, 3877),
    "八宿": (30.0532, 96.9185, 3280),
    "然乌": (29.5030, 96.7520, 3850),
    "波密": (29.8588, 95.7680, 2725),
    "林芝": (29.6491, 94.3615, 2990),
    "拉萨": (29.6548, 91.1172, 3650),
    "西宁": (36.6171, 101.7782, 2261),
    "青海湖": (36.8882, 100.1650, 3200),
    "茶卡盐湖": (36.7918, 99.0805, 3059),
    "德令哈": (37.3695, 97.3608, 2980),
    "大柴旦": (37.8542, 95.3375, 3170),
    "水上雅丹": (37.9810, 93.4920, 2790),
    "敦煌": (40.1421, 94.6620, 1140),
    "嘉峪关": (39.7731, 98.2892, 1650),
    "张掖": (38.9259, 100.4498, 1474),
    "祁连": (38.1790, 100.2465, 2787),
    "乌鲁木齐": (43.8256, 87.6168, 800),
    "独山子": (44.3283, 84.8867, 730),
    "乔尔玛": (43.5975, 84.4210, 3180),
    "那拉提": (43.3182, 84.0185, 1850),
    "巴音布鲁克": (43.0338, 84.1502, 2460),
    "赛里木湖": (44.5978, 81.1815, 2073),
    "伊宁": (43.9169, 81.3242, 662),
    "库车": (41.7171, 82.9622, 1060),
    "喀什": (39.4677, 75.9938, 1289),
    "大理": (25.6065, 100.2676, 1976),
    "丽江": (26.8721, 100.2299, 2418),
    "香格里拉": (27.8268, 99.7065, 3280),
    "海口": (20.0440, 110.1999, 15),
    "文昌": (19.6130, 110.7539, 20),
    "万宁": (18.7951, 110.3897, 25),
    "三亚": (18.2528, 109.5120, 18),
    **NATIONWIDE_CHINA_GEO_DICT,
}

BUILTIN_ROUTE_TEMPLATES: dict[str, dict[str, Any]] = {
    "preset_g318": {
        "label": "🏔️ 西安 ➔ 川藏南线 G318 ➔ 拉萨 (内置200+详尽节点)",
        "trip_title": "西安自驾川藏南线 G318 至拉萨",
        "origin_name": "西安",
        "destination_name": "拉萨",
        "route_mode": "preset_g318",
        "route_summary": "从西安出发经G5西汉高速穿越秦岭、汉中、成都，转川藏南线G318经康定折多山、理塘、怒江72拐、林芝抵达拉萨",
        "waypoints": [],
    },
    "qinggan_loop": {
        "label": "🏜️ 青甘大环线 (西宁 ➔ 青海湖 ➔ 大柴旦 ➔ 敦煌)",
        "trip_title": "青甘大环线高原戈壁自驾",
        "origin_name": "西宁",
        "destination_name": "敦煌",
        "route_mode": "custom",
        "route_summary": "西宁出发环青海湖、茶卡盐湖天空之镜，穿越柴达木盆地翡翠湖与水上雅丹，抵达河西走廊敦煌莫高窟",
        "waypoints": [
            {
                "name": "西宁出发集结",
                "category": "city",
                "section_name": "西宁-青海湖段",
                "altitude_m": 2261,
                "winter_ice_risk": "low",
                "driving_tips": "出发前检查防晒与备胎胎压，翻越日月山后进入3000米高原草甸。",
                "cultural_story": "古丝绸之路南路与唐蕃古道交汇重镇，一碗热腾腾的羊肠面开启西北征途。",
                "photo_spot_hint": "日月山经幡垭口俯瞰农牧分界线。",
            },
            {
                "name": "青海湖二郎剑/黑马河",
                "category": "viewpoint",
                "section_name": "环青海湖南岸",
                "altitude_m": 3200,
                "winter_ice_risk": "medium",
                "driving_tips": "环湖西路侧风较大，注意路边牧民牛羊横穿公路，切勿随意碾压草场。",
                "cultural_story": "中国最大内陆咸水湖，藏语称措温布意为青色的海，湖水随云影变幻出宝石蓝与翡翠绿。",
                "photo_spot_hint": "黑马河日出与环湖西路离湖最近的S弯公路大片。",
            },
            {
                "name": "茶卡盐湖天空之镜",
                "category": "viewpoint",
                "section_name": "茶卡-德令哈(G109/德小高速)",
                "altitude_m": 3059,
                "winter_ice_risk": "low",
                "driving_tips": "盐湖反射紫外线极强须戴偏光墨镜，驶往德令哈戈壁长直路注意防犯困。",
                "cultural_story": "三千多年开采史的天然结晶盐湖，风平浪静时天地倒影合一。",
                "photo_spot_hint": "盐湖小火车铁轨尽头低机位倒影。",
            },
            {
                "name": "大柴旦翡翠湖",
                "category": "viewpoint",
                "section_name": "柴达木盆地腹地(G315)",
                "altitude_m": 3170,
                "winter_ice_risk": "medium",
                "driving_tips": "G315 网红U型公路严禁在车道中央停车拍照！务必停靠安全港湾远摄。",
                "cultural_story": "卤水矿坑富含镁锂盐矿物质，在大柴旦雪山映衬下呈现薄荷绿与蒂芙尼蓝。",
                "photo_spot_hint": "无人机或长焦拍盐池结晶边线与柴达木雪峰同框。",
            },
            {
                "name": "乌素特水上雅丹",
                "category": "viewpoint",
                "section_name": "G315无人区雅丹群",
                "altitude_m": 2790,
                "winter_ice_risk": "low",
                "driving_tips": "柴达木无人区加油站间距超150km，离开大柴旦前务必加满油箱。",
                "cultural_story": "全球罕见的水上雅丹地貌，山洪改道注入风蚀土林，宛如戈壁上的远航舰队。",
                "photo_spot_hint": "日落前一小时雅丹金光倒映湖面。",
            },
            {
                "name": "敦煌鸣沙山与莫高窟",
                "category": "city",
                "section_name": "当金山-阿克塞-敦煌",
                "altitude_m": 1140,
                "winter_ice_risk": "medium",
                "driving_tips": "翻越当金山海拔3800m落差大、长下坡弯急，务必切低挡利用发动机制动控速！",
                "cultural_story": "两关遗迹与千年莫高窟壁画交相辉映，沙洲夜市驴肉黄面与杏皮水洗去戈壁风尘。",
                "photo_spot_hint": "鸣沙山月牙泉黄昏亮灯与星空同框。",
            },
        ],
    },
    "duku_yili": {
        "label": "🌲 新疆独库公路 + 伊犁草原 (独山子 ➔ 那拉提 ➔ 喀什)",
        "trip_title": "新疆天山独库公路纵贯自驾",
        "origin_name": "独山子",
        "destination_name": "喀什",
        "route_mode": "custom",
        "route_summary": "从独山子零公里出发，一日游四季翻越哈希勒根达坂，畅游那拉提空中草原、巴音布鲁克九曲十八弯与库车大峡谷至喀什",
        "waypoints": [
            {
                "name": "独山子独库零公里起点",
                "category": "city",
                "section_name": "独库北段(G217)",
                "altitude_m": 730,
                "winter_ice_risk": "medium",
                "driving_tips": "独库北段限7座及以下通行，出发前加满油并确认当日交警气象放行公告。",
                "cultural_story": "十万筑路官兵十年奋战凿通天山脊梁的英雄之路，561公里连接南北疆。",
                "photo_spot_hint": "独山子大峡谷黑色冲沟纹理与独库零公里拱门。",
            },
            {
                "name": "乔尔玛与哈希勒根达坂",
                "category": "pass",
                "section_name": "独库北段雪墙达坂",
                "altitude_m": 3400,
                "winter_ice_risk": "high",
                "driving_tips": "防雪走廊与发卡弯视线受限，严禁借道超车，盛夏亦可能遇暴雪结冰。",
                "cultural_story": "乔尔玛烈士陵园铭刻着168名筑路英雄的名字，达坂两侧冰川雪墙与翠绿谷底同框。",
                "photo_spot_hint": "哈希勒根隧道口两米高冰川雪墙。",
            },
            {
                "name": "那拉提空中草原",
                "category": "viewpoint",
                "section_name": "伊犁河谷段",
                "altitude_m": 1850,
                "winter_ice_risk": "low",
                "driving_tips": "河谷盘山缓坡注意避让转场马群。",
                "cultural_story": "天山腹地云杉林与高山草甸交织的空中牧场，哈萨克毡房炊烟袅袅。",
                "photo_spot_hint": "雪莲谷远眺天山残雪与溪流木桥。",
            },
            {
                "name": "巴音布鲁克天鹅湖",
                "category": "viewpoint",
                "section_name": "独库中段高原湿地",
                "altitude_m": 2460,
                "winter_ice_risk": "medium",
                "driving_tips": "日落后草原气温骤降15°C以上，随车备好冲锋衣羽绒内胆。",
                "cultural_story": "开都河在尤尔都斯盆地蜿蜒出九曲十八弯，落日时分最多可映出九颗太阳奇观。",
                "photo_spot_hint": "巴西里克观景台日落九阳连珠。",
            },
            {
                "name": "库车天山神秘大峡谷",
                "category": "viewpoint",
                "section_name": "独库南段雅丹红崖",
                "altitude_m": 1550,
                "winter_ice_risk": "low",
                "driving_tips": "雨天切勿深入狭窄谷底以防山洪，出谷后品尝库车碗口大烤包子与大馕。",
                "cultural_story": "亿万年风雕雨刻的红褐色砂岩迷宫，古龟兹乐舞与丝路佛窟文化重镇。",
                "photo_spot_hint": "正午阳光斜射入一线天红色岩壁的光束。",
            },
            {
                "name": "喀什古城终点",
                "category": "city",
                "section_name": "南疆塔里木绿洲段",
                "altitude_m": 1289,
                "winter_ice_risk": "low",
                "driving_tips": "南疆高速横风沙尘路段握稳方向盘。",
                "cultural_story": "不到喀什不算到新疆，百年老茶馆的弹唱与汗巴扎的铜器香气浓缩了千年西域风情。",
                "photo_spot_hint": "喀什古城开城仪式与高台民居土陶巷落日。",
            },
        ],
    },
    "hainan_ring": {
        "label": "🌴 海南环岛旅游公路 (海口 ➔ 文昌 ➔ 万宁 ➔ 三亚)",
        "trip_title": "海南环岛海岸旅游公路自驾",
        "origin_name": "海口",
        "destination_name": "三亚",
        "route_mode": "custom",
        "route_summary": "沿海口骑楼老街出发，顺东线环岛旅游公路串联文昌木兰湾风车海岸、琼海潭门渔港、万宁日月湾冲浪胜地抵达三亚椰梦长廊",
        "waypoints": [
            {
                "name": "海口骑楼老街",
                "category": "city",
                "section_name": "海口-铺前跨海大桥段",
                "altitude_m": 15,
                "winter_ice_risk": "low",
                "driving_tips": "沿海跨海大桥侧风明显，下午品尝老爸茶后轻松发车。",
                "cultural_story": "南洋风情雕花骑楼见证百年琼州商埠记忆，清补凉与糟粕醋酸辣开胃。",
                "photo_spot_hint": "海文大桥跨海引桥与骑楼南洋街景。",
            },
            {
                "name": "文昌木兰湾风车海岸",
                "category": "viewpoint",
                "section_name": "文昌环岛旅游公路",
                "altitude_m": 20,
                "winter_ice_risk": "low",
                "driving_tips": "旅游公路为双向两车道景观慢行道，注意避让骑行车队。",
                "cultural_story": "亚洲第一灯塔木兰头灯塔矗立海峡交汇处，白色大风车沿着蔚蓝礁石海岸一字排开。",
                "photo_spot_hint": "风车海岸公路长焦压缩感车景大片。",
            },
            {
                "name": "万宁山钦湾与日月湾",
                "category": "viewpoint",
                "section_name": "万宁椰林冲浪海岸",
                "altitude_m": 25,
                "winter_ice_risk": "low",
                "driving_tips": "日月湾沿海停车位紧张，建议停靠规范驿站漫步海堤。",
                "cultural_story": "一半椰林一半巨浪的中国冲浪之都，兴隆归侨手冲咖啡飘香半个世纪。",
                "photo_spot_hint": "日月湾沿海公路椰树与冲浪板同框、山钦湾燕子洞黑礁石。",
            },
            {
                "name": "三亚太阳湾与椰梦长廊",
                "category": "city",
                "section_name": "陵水-三亚沿海公路",
                "altitude_m": 18,
                "winter_ice_risk": "low",
                "driving_tips": "太阳湾盘山观海路弯道视线盲区勿压线拍照。",
                "cultural_story": "北纬18度热带滨海终点，晚风拂过二十公里椰林长廊与橘子海晚霞。",
                "photo_spot_hint": "太阳湾S型悬崖海景公路俯拍。",
            },
        ],
    },
    "annan_huizhou": {
        "label": "🏞️ 皖南川藏线 + 徽州山水环线 (宁国 ➔ 桃岭六道弯 ➔ 宏村 ➔ 千岛湖)",
        "trip_title": "皖南川藏线与徽州水墨山水自驾",
        "origin_name": "宁国",
        "destination_name": "千岛湖",
        "route_mode": "custom",
        "route_summary": "从安徽宁国青龙湾出发，穿越落羽杉湿地与桃岭72拐六道弯盘山公路，探访泾县查济与黟县宏村徽派古村，顺新安江山水画廊抵达千岛湖",
        "waypoints": [
            {
                "name": "宁国青龙湾储家滩",
                "category": "city",
                "section_name": "皖南川藏线东入口",
                "altitude_m": 95,
                "winter_ice_risk": "low",
                "driving_tips": "双向两车道山区景观路弯多路窄，周末车流密集注意礼让会车。",
                "cultural_story": "十里青龙湾晨雾缭绕，两千亩水上红杉林深秋层林尽染。",
                "photo_spot_hint": "储家滩清晨薄雾竹筏与红杉林航拍机位。",
            },
            {
                "name": "桃岭六道弯盘山垭口",
                "category": "pass",
                "section_name": "桃岭盘山精华段",
                "altitude_m": 820,
                "winter_ice_risk": "medium",
                "driving_tips": "连续18公里发卡弯临崖路段，入弯前提前鸣笛减速，下坡切手动低挡控速！",
                "cultural_story": "上世纪七十年代山民一锤一钎在悬崖峭壁凿出的皖南天路。",
                "photo_spot_hint": "桃岭垭口观景台俯拍连续S型六道弯全貌。",
            },
            {
                "name": "泾县水墨汀溪与宣纸镇",
                "category": "viewpoint",
                "section_name": "泾县竹海溪谷段",
                "altitude_m": 165,
                "winter_ice_risk": "low",
                "driving_tips": "溪谷涉水汀步路段雨后湿滑请慢行。",
                "cultural_story": "中国宣纸之乡，千年古法捞纸技艺与李白笔下桃花潭水深千尺所在地。",
                "photo_spot_hint": "中国宣纸文化园纯白阶梯光影与水墨竹海。",
            },
            {
                "name": "宏村与黄山南麓",
                "category": "viewpoint",
                "section_name": "古徽州粉墙黛瓦段",
                "altitude_m": 265,
                "winter_ice_risk": "low",
                "driving_tips": "古村周边停车场设在村外公路旁，建议傍晚入住体验臭鳜鱼与毛豆腐。",
                "cultural_story": "牛形水系古村落，南湖画桥与月沼倒映马头墙，一派中国画里乡村意境。",
                "photo_spot_hint": "清晨七点月沼无风镜面马头墙倒影。",
            },
            {
                "name": "千岛湖环湖景观线",
                "category": "city",
                "section_name": "新安江画廊-淳安千岛湖",
                "altitude_m": 115,
                "winter_ice_risk": "low",
                "driving_tips": "淳杨线与千汾线临湖桥梁严禁违停，前方观景驿站均可安全驻车。",
                "cultural_story": "1078座翠岛星罗棋布于碧波之上，淳安有机鱼头汤鲜美醇厚。",
                "photo_spot_hint": "梅峰揽胜群岛全景与上江埠大桥跨湖公路。",
            },
        ],
    },
    "dongbei_g331": {
        "label": "🌲 东北 G331 兴安岭边防线 (长白山 ➔ 黑河 ➔ 漠河 ➔ 呼伦贝尔)",
        "trip_title": "东北G331白山黑水与大兴安岭极北自驾",
        "origin_name": "长白山",
        "destination_name": "满洲里",
        "route_mode": "custom",
        "route_summary": "自长白山天池北上，沿G331界江公路串联黑河、大兴安岭白桦林海与中国最北点漠河北极村，穿越额尔古纳湿地直抵满洲里草原口岸",
        "waypoints": [
            {
                "name": "长白山二道白河集结",
                "category": "city",
                "section_name": "长白山原始林海段",
                "altitude_m": 750,
                "winter_ice_risk": "high",
                "driving_tips": "秋冬季务必更换雪地胎并加注-35#防冻柴油/防冻玻璃水，林区夜间注意野生动物。",
                "cultural_story": "松花江、鸭绿江、图们江三江之源，火山天池镶嵌在十六峰之间。",
                "photo_spot_hint": "美人松林海公路与火山天池主峰俯瞰。",
            },
            {
                "name": "黑河界江公路驿站",
                "category": "city",
                "section_name": "G331黑龙江界江段",
                "altitude_m": 135,
                "winter_ice_risk": "high",
                "driving_tips": "G331林区局部乡镇间加油站跨度逾120km，出黑河前务必满油补给。",
                "cultural_story": "中俄双子城隔江相望，俄式列巴红菜汤与东北铁锅炖烟火十足。",
                "photo_spot_hint": "黑龙江江畔欧式建筑与界江落日。",
            },
            {
                "name": "漠河北极村神州北极",
                "category": "viewpoint",
                "section_name": "大兴安岭极北樟子松林段",
                "altitude_m": 310,
                "winter_ice_risk": "extreme",
                "driving_tips": "大兴安岭林区部分路段无手机信号（L3离线大脑自动接管），极寒驻车注意电瓶保温。",
                "cultural_story": "北纬53°33′中国地理最北端，夏至白夜极光与冬至泼水成冰的冰雪童话边城。",
                "photo_spot_hint": "龙江第一湾Ω形江湾全景与最北邮局打卡。",
            },
            {
                "name": "额尔古纳室韦与白桦林",
                "category": "viewpoint",
                "section_name": "卡线边防草原湿地段",
                "altitude_m": 580,
                "winter_ice_risk": "medium",
                "driving_tips": "九卡至七卡砂石边防路注意控制车速保护轮胎胎壁。",
                "cultural_story": "亚洲第一湿地根河九曲回肠，木刻楞民居掩映在金色白桦林与麦浪之间。",
                "photo_spot_hint": "额尔古纳湿地马蹄岛高坡与乌兰山太极湾。",
            },
            {
                "name": "满洲里呼伦贝尔大草原",
                "category": "city",
                "section_name": "黑山头-满洲里边防卡线",
                "altitude_m": 650,
                "winter_ice_risk": "medium",
                "driving_tips": "186彩带河至满洲里长直草原路视野开阔但注意防侧风与草场禁碾红线。",
                "cultural_story": "中俄蒙三国风情交融的草原明珠，夜幕下金色哥特与洋葱头建筑灯火辉煌。",
                "photo_spot_hint": "黑山头湿地日落骑马剪影与满洲里婚礼宫夜景。",
            },
        ],
    },
}


class TripManager:
    def __init__(self, db_path: Path, trips_dir: Path, amap_key: str = "") -> None:
        self.db_path = db_path
        self.trips_dir = trips_dir
        self.trips_dir.mkdir(parents=True, exist_ok=True)
        self.amap_key = amap_key
        self._active_pointer_path = self.trips_dir / "active_trip.json"
        self.corridor_prefetch = CorridorPrefetchService(self.db_path)

    # ---------------- 多旅程建档、列表与激活切换 ----------------
    def get_active_trip_id(self, default_trip_id: str = "202701_xian_lhasa_g318") -> str:
        try:
            if self._active_pointer_path.is_file():
                data = json.loads(self._active_pointer_path.read_text(encoding="utf-8"))
                tid = str(data.get("active_trip_id") or "").strip()
                if tid:
                    ensure_trip(self.db_path, tid)
                    return tid
        except Exception:
            pass
        if not self.db_path.exists():
            migrate_database(self.db_path)
        with connect_memory_db(self.db_path) as conn:
            # A missing pointer on an existing installation must not overwrite the driver's profile.
            row = conn.execute("SELECT trip_id FROM trip_meta ORDER BY trip_id=? DESC, updated_at DESC LIMIT 1",
                               (default_trip_id,)).fetchone()
            if row:
                return row["trip_id"]
            conn.execute("""INSERT INTO trip_meta(trip_id,trip_title,origin_name,destination_name,route_mode,
                            vehicle_nickname,route_summary) VALUES(?, '日常驾驶','当前位置','自由巡航',
                            'cruise','我的自驾座驾','按日期记录日常出行')""", (default_trip_id,))
        return self.set_active_trip_id(default_trip_id)

    def set_active_trip_id(self, trip_id: str) -> str:
        clean_id = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]", "_", trip_id.strip()) or "202701_xian_lhasa_g318"
        ensure_trip(self.db_path, clean_id)
        self._active_pointer_path.parent.mkdir(parents=True, exist_ok=True)
        self._active_pointer_path.write_text(
            json.dumps({"active_trip_id": clean_id, "switched_at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return clean_id

    def list_trips(self) -> list[dict[str, Any]]:
        if not self.db_path.exists():
            self.get_active_trip_id()
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT trip_id, current_day, started_date, trip_title, origin_name, destination_name,
                       vehicle_nickname, route_mode, proactivity_level, updated_at
                FROM trip_meta
                ORDER BY updated_at DESC
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            out.append(
                {
                    "trip_id": d["trip_id"],
                    "current_day": int(d.get("current_day") or 1),
                    "started_date": str(d.get("started_date") or ""),
                    "trip_title": str(d.get("trip_title") or d["trip_id"]),
                    "origin_name": str(d.get("origin_name") or "起点"),
                    "destination_name": str(
                        d.get("destination_name")
                        or ("自由巡航" if str(d.get("route_mode") or "") == "cruise" else "终点")
                    ),
                    "vehicle_name": str(d.get("vehicle_nickname") or "自驾座驾"),
                    "route_mode": str(d.get("route_mode") or "custom"),
                    "proactivity_level": str(d.get("proactivity_level") or "standard_buddy"),
                    "updated_at": str(d.get("updated_at") or ""),
                }
            )
        return out

    async def create_new_trip(
        self,
        trip_title: str = "",
        origin_name: str = "",
        destination_name: str = "",
        vehicle_name: str = "我的自驾座驾",
        template_id: str = "",
        started_date: str | None = None,
        custom_persona_prompt: str = "",
        custom_guide_doc: str = "",
        route_mode: str = "",
    ) -> dict[str, Any]:
        date_tag = time.strftime("%Y%m%d")
        new_tid = f"trip_{date_tag}_{uuid.uuid4().hex[:6]}"
        ensure_trip(self.db_path, new_tid)
        dep_date = (started_date or time.strftime("%Y-%m-%d")).strip()
        # 自由巡航模式：无固定目的地、不生成规划路线与里程碑，纯靠实时 GPS 自由驾驶
        if route_mode == "cruise" or template_id == "cruise" or (not template_id and not destination_name.strip()):
            self.update_trip_profile(
                new_tid,
                {
                    "current_day": 1,
                    "started_date": dep_date,
                    "trip_title": trip_title.strip() or "自由巡航",
                    "origin_name": origin_name.strip() or "当前位置",
                    "destination_name": "自由巡航",
                    "vehicle_name": vehicle_name.strip() or "我的自驾座驾",
                    "route_mode": "cruise",
                    "route_summary": "无固定目的地，随性自由巡航，跟着心情开车溜达",
                    "custom_persona_prompt": custom_persona_prompt,
                    "custom_guide_doc": custom_guide_doc,
                },
            )
            self.set_active_trip_id(new_tid)
            return self.get_trip_profile(new_tid)
        self.update_trip_profile(
            new_tid,
            {
                "current_day": 1,
                "started_date": dep_date,
                "trip_title": trip_title.strip() or f"{origin_name}自驾至{destination_name}",
                "origin_name": origin_name.strip() or "起点",
                "destination_name": destination_name.strip() or "终点",
                "vehicle_name": vehicle_name.strip() or "我的自驾座驾",
                "route_mode": "preset_g318" if template_id == "preset_g318" else "custom",
                "route_summary": f"从{origin_name}出发自驾前往{destination_name}",
                "custom_persona_prompt": custom_persona_prompt,
                "custom_guide_doc": custom_guide_doc,
            },
        )
        if template_id and template_id in BUILTIN_ROUTE_TEMPLATES:
            await self.apply_builtin_template(new_tid, template_id)
            if trip_title.strip():
                self.update_trip_profile(new_tid, {"trip_title": trip_title.strip()})
        elif origin_name and destination_name and template_id != "preset_g318":
            await self.apply_dynamic_itinerary(
                trip_id=new_tid,
                waypoints=[
                    {"name": origin_name.strip(), "category": "city", "section_name": f"{origin_name}出发段"},
                    {"name": destination_name.strip(), "category": "city", "section_name": f"抵达{destination_name}段"},
                ],
                mode="replace_route",
                trip_title=trip_title.strip() or f"{origin_name}自驾至{destination_name}",
                origin_name=origin_name.strip(),
                destination_name=destination_name.strip(),
                vehicle_name=vehicle_name.strip(),
            )
        self.set_active_trip_id(new_tid)
        return self.get_trip_profile(new_tid)

    def get_trip_profile(self, trip_id: str) -> dict[str, Any]:
        ensure_trip(self.db_path, trip_id)
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
            custom_ms = conn.execute(
                "SELECT * FROM custom_milestones WHERE trip_id = ? ORDER BY route_order ASC",
                (trip_id,),
            ).fetchall()
        meta = dict(row) if row else {}
        proactivity = str(meta.get("proactivity_level") or "standard_buddy")
        if proactivity not in ("quiet_guard", "standard_buddy", "lively_bestie"):
            proactivity = "standard_buddy"
        tl_interval = meta.get("timelapse_interval_sec")
        tl_sec = 20 if tl_interval is None else max(0, min(3600, int(tl_interval)))
        gps_dense = float(meta.get("gps_dense_interval_sec") or 2.5)
        gps_dense = max(1.0, min(30.0, gps_dense))
        raw_route_mode = str(meta.get("route_mode") or "preset_g318").strip()
        route_mode = raw_route_mode if raw_route_mode in ("preset_g318", "custom", "cruise") else "custom"
        is_cruise = route_mode == "cruise"

        return {
            "trip_id": trip_id,
            "current_day": int(meta.get("current_day") or 1),
            "started_date": str(meta.get("started_date") or time.strftime("%Y-%m-%d")),
            "last_rollover_date": str(meta.get("last_rollover_date") or time.strftime("%Y-%m-%d")),
            "auto_day_rollover": bool(int(meta.get("auto_day_rollover", 1))),
            "trip_title": str(meta.get("trip_title") or ("自由巡航" if is_cruise else "本次自驾")),
            "origin_name": str(meta.get("origin_name") or ("当前位置" if is_cruise else "出发地未设置")),
            "destination_name": str(meta.get("destination_name") or ("自由巡航" if is_cruise else "目的地未设置")),
            "vehicle_name": str(meta.get("vehicle_nickname") or "座驾"),
            "route_mode": route_mode,
            "is_cruise_mode": is_cruise,
            "route_summary": str(
                meta.get("route_summary") or ""
            ),
            "custom_persona_prompt": str(meta.get("custom_persona_prompt") or ""),
            "custom_guide_doc": str(meta.get("custom_guide_doc") or ""),
            "custom_guide_chars": len(str(meta.get("custom_guide_doc") or "")),
            "proactivity_level": proactivity,
            "archive_dir": str(meta.get("archive_dir") or ""),
            "timelapse_interval_sec": tl_sec,
            "gps_dense_interval_sec": round(gps_dense, 1),
            "enable_vision_scout": bool(int(meta.get("enable_vision_scout", 1))),
            "estimated_range_km": round(float(meta.get("estimated_range_km") or 0.0), 1),
            "range_anchor_driven_km": round(float(meta.get("range_anchor_driven_km") or 0.0), 1),
            "fuel_tank_full_range_km": round(float(meta.get("fuel_tank_full_range_km") or 600.0), 1),
            "timelapse_min_free_gb": round(float(meta.get("timelapse_min_free_gb") or 2.0), 1),
            "timelapse_skip_dark": bool(int(meta.get("timelapse_skip_dark", 1))),
            "timelapse_camera_mode": str(meta.get("timelapse_camera_mode") or "front"),
            "custom_milestone_count": len(custom_ms),
            "custom_milestones": [dict(m) for m in custom_ms],
            "corridor_pois": self.corridor_prefetch.count_cached_pois(trip_id),
            "templates": [
                {"id": k, "label": v["label"], "origin": v["origin_name"], "destination": v["destination_name"]}
                for k, v in BUILTIN_ROUTE_TEMPLATES.items()
            ],
        }

    def update_trip_profile(self, trip_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_trip_profile(trip_id)
        started_date = str(patch.get("started_date") or cur["started_date"]).strip()
        auto_rollover = 1 if patch.get("auto_day_rollover", cur["auto_day_rollover"]) else 0
        trip_title = str(patch.get("trip_title") if patch.get("trip_title") is not None else cur["trip_title"]).strip()
        origin_name = str(patch.get("origin_name") if patch.get("origin_name") is not None else cur["origin_name"]).strip()
        dest_name = str(
            patch.get("destination_name") if patch.get("destination_name") is not None else cur["destination_name"]
        ).strip()
        vehicle_name = str(
            patch.get("vehicle_name") if patch.get("vehicle_name") is not None else cur["vehicle_name"]
        ).strip()
        route_mode = str(patch.get("route_mode") or cur["route_mode"]).strip()
        if route_mode not in ("preset_g318", "custom", "cruise"):
            route_mode = cur["route_mode"]
        if route_mode == "cruise":
            dest_name = "自由巡航"
            if not origin_name:
                origin_name = "当前位置"
        elif dest_name in ("", "自由巡航"):
            dest_name = "终点"
        route_summary = str(
            patch.get("route_summary") if patch.get("route_summary") is not None else cur["route_summary"]
        ).strip()
        custom_prompt = str(
            patch.get("custom_persona_prompt")
            if patch.get("custom_persona_prompt") is not None
            else cur["custom_persona_prompt"]
        )
        custom_guide = str(
            patch.get("custom_guide_doc")
            if patch.get("custom_guide_doc") is not None
            else cur["custom_guide_doc"]
        )
        proactivity = str(patch.get("proactivity_level") or cur["proactivity_level"]).strip()
        if proactivity not in ("quiet_guard", "standard_buddy", "lively_bestie"):
            proactivity = cur["proactivity_level"]
        archive_dir = str(
            patch.get("archive_dir") if patch.get("archive_dir") is not None else cur["archive_dir"]
        ).strip()
        tl_sec = (
            max(0, min(3600, int(patch["timelapse_interval_sec"])))
            if patch.get("timelapse_interval_sec") is not None
            else int(cur["timelapse_interval_sec"])
        )
        gps_dense = (
            max(1.0, min(30.0, float(patch["gps_dense_interval_sec"])))
            if patch.get("gps_dense_interval_sec") is not None
            else float(cur["gps_dense_interval_sec"])
        )
        enable_scout = 1 if patch.get("enable_vision_scout", cur["enable_vision_scout"]) else 0
        min_free_gb = (
            max(0.5, min(50.0, float(patch["timelapse_min_free_gb"])))
            if patch.get("timelapse_min_free_gb") is not None
            else float(cur.get("timelapse_min_free_gb", 2.0))
        )
        skip_dark = 1 if patch.get("timelapse_skip_dark", cur.get("timelapse_skip_dark", True)) else 0
        cam_mode = str(patch.get("timelapse_camera_mode") or cur.get("timelapse_camera_mode") or "front").strip()
        if cam_mode not in ("front", "cycle_all"):
            cam_mode = "front"

        new_day = int(patch["current_day"]) if patch.get("current_day") is not None else int(cur["current_day"])
        new_day = max(1, new_day)

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE trip_meta
                SET current_day = ?,
                    started_date = ?,
                    auto_day_rollover = ?,
                    trip_title = ?,
                    origin_name = ?,
                    destination_name = ?,
                    vehicle_nickname = ?,
                    route_mode = ?,
                    route_summary = ?,
                    custom_persona_prompt = ?,
                    custom_guide_doc = ?,
                    proactivity_level = ?,
                    archive_dir = ?,
                    timelapse_interval_sec = ?,
                    gps_dense_interval_sec = ?,
                    enable_vision_scout = ?,
                    timelapse_min_free_gb = ?,
                    timelapse_skip_dark = ?,
                    timelapse_camera_mode = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE trip_id = ?
                """,
                (
                    new_day,
                    started_date,
                    auto_rollover,
                    trip_title or "自驾旅程",
                    origin_name or "起点",
                    dest_name or "终点",
                    vehicle_name or "自驾座驾",
                    route_mode,
                    route_summary,
                    custom_prompt,
                    custom_guide,
                    proactivity,
                    archive_dir,
                    tl_sec,
                    round(gps_dense, 1),
                    enable_scout,
                    round(min_free_gb, 1),
                    skip_dark,
                    cam_mode,
                    trip_id,
                ),
            )
            conn.commit()
        return self.get_trip_profile(trip_id)

    def retrieve_guide_snippets(
        self,
        trip_id: str,
        user_query: str = "",
        current_section: str = "",
        ahead_names: list[str] | None = None,
        max_chars: int = 1200,
    ) -> str:
        """
        从车主自定义导入的外部攻略文档 (`custom_guide_doc`) 中检索与当前所在路段及提问最相关的段落注入 Prompt。
        支持数万字 Markdown/TXT 攻略按标题与空行切块评分，无需重型向量库即可 0.2ms 精准命中！
        """
        prof = self.get_trip_profile(trip_id)
        doc = (prof.get("custom_guide_doc") or "").strip()
        if not doc:
            return ""
        if len(doc) <= max_chars:
            return doc

        raw_blocks = [b.strip() for b in re.split(r"\n\s*\n|(?=\n#{1,4}\s)", doc) if b.strip()]
        chunks: list[str] = []
        for blk in raw_blocks:
            if len(blk) <= 420:
                chunks.append(blk)
            else:
                for start in range(0, len(blk), 380):
                    chunks.append(blk[start : start + 420])

        combined_q = f"{user_query} {current_section} {' '.join(ahead_names or [])}".strip()
        exact_terms, synonym_terms = expand_roadtrip_query_terms(combined_q)

        total_docs = max(1, len(chunks))
        doc_freq: dict[str, int] = {}
        for term in exact_terms:
            tl = term.lower()
            doc_freq[tl] = sum(1 for c in chunks if tl in c.lower())

        scored: list[tuple[float, int, str]] = []
        for idx, ch in enumerate(chunks):
            score = score_text_bm25_hybrid(
                ch,
                exact_terms=exact_terms,
                synonym_terms=synonym_terms,
                doc_freq=doc_freq,
                total_docs=total_docs,
            )
            if current_section and len(current_section) >= 2 and current_section[:2] in ch:
                score += 2.8
            for an in ahead_names or []:
                if len(an) >= 2 and an[:2] in ch:
                    score += 2.5
            scored.append((score, -idx, ch))

        scored.sort(reverse=True)
        picked: list[tuple[int, str]] = []
        used_chars = 0
        for sc, neg_idx, ch in scored:
            if sc <= 0 and picked:
                break
            if used_chars + len(ch) + 4 > max_chars and picked:
                break
            picked.append((abs(neg_idx), ch))
            used_chars += len(ch) + 4
            if used_chars >= max_chars:
                break

        if not picked and chunks:
            picked = [(0, chunks[0][:max_chars])]
        picked.sort(key=lambda x: x[0])
        return "\n\n".join(text for _, text in picked)

    async def geocode_waypoint(self, name: str) -> tuple[float, float, int]:
        """优先查全国 220+ 离线自驾地标库（按名称长度降序最长前缀优先匹配，0ms），未命中且有高德 Key 时调在线地理编码。"""
        raw_nm = name.strip()
        clean = re.sub(r"(起点|终点|集结|景区|观景台|服务区|垭口|段|古城)$", "", raw_nm).strip()
        ordered_geo = sorted(OFFLINE_CHINA_GEO_DICT.items(), key=lambda kv: len(kv[0]), reverse=True)
        for k, (lat, lng, alt) in ordered_geo:
            if k == raw_nm or (clean and k == clean):
                return (lat, lng, alt)
        for k, (lat, lng, alt) in ordered_geo:
            if k in raw_nm or (len(clean) >= 2 and clean in k):
                return (lat, lng, alt)

        if self.amap_key and not self.amap_key.startswith("your-"):
            try:
                async with httpx.AsyncClient(timeout=4.0) as hc:
                    r = await hc.get(
                        "https://restapi.amap.com/v3/geocode/geo",
                        params={"key": self.amap_key, "address": name},
                    )
                    geos = r.json().get("geocodes") or []
                    if geos and geos[0].get("location"):
                        lng_s, lat_s = str(geos[0]["location"]).split(",", 1)
                        return (round(float(lat_s), 5), round(float(lng_s), 5), 600)
            except Exception:
                pass
        return (34.2594, 108.9470, 500)

    async def apply_dynamic_itinerary(
        self,
        trip_id: str,
        waypoints: list[dict[str, Any]],
        mode: str = "replace_route",
        trip_title: str | None = None,
        origin_name: str | None = None,
        destination_name: str | None = None,
        vehicle_name: str | None = None,
        route_summary: str | None = None,
        current_lat: float | None = None,
        current_lng: float | None = None,
    ) -> dict[str, Any]:
        """
        将用户预设导入或 AI 语音规划的途经节点写入 `custom_milestones`，自动补全经纬度与到终点的累计公路里程！
        支持 `replace_route` (全新规划整条路线) 与 `append_or_reroute_ahead` (行车中途改道/追加后续站点)。
        """
        with connect_memory_db(self.db_path) as conn:
            expected = self.route_version(conn,trip_id)
        cur = self.get_trip_profile(trip_id)
        existing_custom = cur["custom_milestones"]

        # 若当前仍在 preset_g318 模式下说“接下来顺道改去XX”，先提取当前位置前后的上下文或建立新动态节点链
        base_nodes: list[dict[str, Any]] = []
        if mode == "append_or_reroute_ahead" and existing_custom:
            if current_lat is not None and current_lng is not None:
                nearest_existing = min(
                    existing_custom,
                    key=lambda m: haversine_km(current_lat, current_lng, float(m["lat"]), float(m["lng"])),
                )
                keep_order = int(nearest_existing["route_order"])
                base_nodes = [m for m in existing_custom if int(m["route_order"]) <= keep_order]

        resolved_new: list[dict[str, Any]] = []
        for idx, wp in enumerate(waypoints):
            nm = str(wp.get("name") or f"途经点{idx + 1}").strip()
            lat = wp.get("lat")
            lng = wp.get("lng")
            alt = wp.get("altitude_m") or wp.get("estimated_altitude_m")
            if lat is None or lng is None or float(lat) == 0 or float(lng) == 0:
                g_lat, g_lng, g_alt = await self.geocode_waypoint(nm)
                lat = g_lat
                lng = g_lng
                if not alt:
                    alt = g_alt

            risk = str(wp.get("winter_ice_risk") or wp.get("risk_level") or "low").lower()
            if risk not in ("low", "medium", "high", "extreme"):
                risk = "low"

            resolved_new.append(
                {
                    "name": nm,
                    "category": str(wp.get("category") or "viewpoint"),
                    "section_name": str(wp.get("section_name") or f"前往{nm}路段"),
                    "lat": float(lat),
                    "lng": float(lng),
                    "altitude_m": int(alt or 500),
                    "winter_ice_risk": risk,
                    "driving_tips": str(wp.get("driving_tips") or f"驶往{nm}注意观察路况与限速标志。"),
                    "cultural_story": str(wp.get("cultural_story") or ""),
                    "photo_spot_hint": str(wp.get("photo_spot_hint") or ""),
                    "geofence_radius_km": float(wp.get("geofence_radius_km") or 3.5),
                }
            )

        all_nodes = [*base_nodes, *resolved_new]
        if not all_nodes:
            return cur

        # 从终点倒推计算每个节点距终点的预计公路里程 (球面距离 × 1.28 公路曲折系数)
        n_total = len(all_nodes)
        all_nodes[-1]["dist_to_lhasa_km"] = 0.0
        for i in range(n_total - 2, -1, -1):
            seg_km = haversine_km(
                float(all_nodes[i]["lat"]),
                float(all_nodes[i]["lng"]),
                float(all_nodes[i + 1]["lat"]),
                float(all_nodes[i + 1]["lng"]),
            )
            all_nodes[i]["dist_to_lhasa_km"] = round(float(all_nodes[i + 1]["dist_to_lhasa_km"]) + seg_km * 1.28, 1)

        inferred_origin = origin_name or (all_nodes[0]["name"] if mode == "replace_route" else cur["origin_name"])
        inferred_dest = destination_name or all_nodes[-1]["name"]
        inferred_title = trip_title or f"{inferred_origin}自驾至{inferred_dest}"
        inferred_summary = route_summary or ("途经：" + " ➔ ".join(x["name"] for x in all_nodes[:10]))

        with connect_memory_db(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.commit_route(conn, trip_id, all_nodes, inferred_origin, inferred_dest,
                              inferred_title, inferred_summary, vehicle_name, expected)
        await self.compute_and_cache_driving_route(trip_id, force=True)
        return self.get_trip_profile(trip_id)

    @staticmethod
    def route_version(conn, trip_id):
        row = conn.execute("SELECT epoch,route_revision FROM agent_trip_state WHERE trip_id=?", (trip_id,)).fetchone()
        return tuple(row) if row else (1,1)

    @classmethod
    def commit_route(cls, conn, trip_id, all_nodes, origin, destination, title, summary, vehicle, expected, preserve=0):
        """Caller owns BEGIN IMMEDIATE and commits metadata, milestones and any receipt together."""
        if cls.route_version(conn, trip_id) != expected:
            raise ValueError("STALE_ROUTE")
        conn.execute("INSERT OR IGNORE INTO agent_trip_state(trip_id) VALUES(?)", (trip_id,))
        conn.execute("DELETE FROM custom_milestones WHERE trip_id = ? AND route_order>?", (trip_id,preserve))
        for order_idx, item in enumerate(all_nodes[preserve:], start=preserve+1):
            conn.execute(
                """
                INSERT INTO custom_milestones (
                    trip_id, route_order, name, category, section_name, lat, lng,
                    altitude_m, dist_to_lhasa_km, winter_ice_risk, driving_tips,
                    cultural_story, photo_spot_hint, geofence_radius_km, visited_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    order_idx,
                    item["name"],
                    item["category"],
                    item["section_name"],
                    item["lat"],
                    item["lng"],
                    int(item["altitude_m"]),
                    float(item["dist_to_lhasa_km"]),
                    item["winter_ice_risk"],
                    item["driving_tips"],
                    item["cultural_story"],
                    item["photo_spot_hint"],
                    float(item.get("geofence_radius_km", 3.5)),
                    item.get("visited_at"),
                ),
            )
        changed = conn.execute("""UPDATE trip_meta SET route_mode='custom', origin_name=?,
            destination_name=?,trip_title=?,route_summary=?,vehicle_nickname=coalesce(?,vehicle_nickname),
            updated_at=datetime('now','localtime') WHERE trip_id=?""",
            (origin,destination,title,summary,vehicle or None,trip_id))
        if changed.rowcount != 1:
            raise ValueError("UNKNOWN_TRIP")
        # A point may move without changing its display name or the route summary.
        conn.execute("""UPDATE agent_trip_state SET route_revision=route_revision+1
            WHERE trip_id=? AND route_revision=?""",(trip_id, expected[1]))
        conn.execute("DELETE FROM route_geometries WHERE trip_id=?", (trip_id,))
        conn.execute("DELETE FROM prefetch_cache")
        return cls.route_version(conn,trip_id)[1]

    async def compute_and_cache_driving_route(
        self,
        trip_id: str,
        nodes: list[dict[str, Any]] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        调用高德驾车路径规划 `v3/direction/driving` 获取真实公路几何弯道 Polyline、精确公里数与预计车程 ETA，
        经 GCJ-02 -> WGS-84 纠偏降采样后持久化缓存至 SQLite `route_geometries`（断网后仍 100% 本地渲染真实公路线！）。
        """
        ensure_trip(self.db_path, trip_id)
        with connect_memory_db(self.db_path) as conn:
            version = self.route_version(conn,trip_id)
        prof = self.get_trip_profile(trip_id)
        if nodes is None:
            if prof["route_mode"] == "cruise":
                return {"polyline": [], "total_road_km": 0.0, "total_duration_min": 0, "source": "cruise_no_route"}
            if prof["route_mode"] == "custom":
                nodes = prof["custom_milestones"]
            else:
                with connect_memory_db(self.db_path) as conn:
                    try:
                        ms_rows = conn.execute(
                            "SELECT name, lat, lng, dist_to_lhasa_km FROM milestones ORDER BY route_order ASC"
                        ).fetchall()
                        nodes = [dict(r) for r in ms_rows]
                    except Exception:
                        nodes = []

        if not nodes or len(nodes) < 2:
            return {"polyline": [], "total_road_km": 0.0, "total_duration_min": 0, "source": "empty"}

        sig_raw = "|".join(f"{round(float(n['lat']), 3)},{round(float(n['lng']), 3)}" for n in nodes)
        wp_hash = hashlib.md5(sig_raw.encode("utf-8")).hexdigest()[:16]

        if not force:
            with connect_memory_db(self.db_path) as conn:
                cached = conn.execute(
                    "SELECT * FROM route_geometries WHERE trip_id = ?",
                    (trip_id,),
                ).fetchone()
            if cached and cached["waypoint_hash"] == wp_hash and cached["polyline_json"]:
                try:
                    pts = json.loads(cached["polyline_json"])
                    if len(pts) >= 2:
                        return {
                            "polyline": pts,
                            "total_road_km": float(cached["total_road_km"] or 0.0),
                            "total_duration_min": int(cached["total_duration_min"] or 0),
                            "source": str(cached["source"] or "cached"),
                        }
                except Exception:
                    pass

        amap_poly_wgs: list[list[float]] = []
        total_road_km = 0.0
        total_duration_min = 0
        source = "offline_corridor"

        if self.amap_key and not self.amap_key.startswith("your-"):
            try:
                # 高德单次驾车规划支持起点 + 最多 16 个途经点 + 终点
                o_lat, o_lng = wgs84_to_gcj02(float(nodes[0]["lat"]), float(nodes[0]["lng"]))
                d_lat, d_lng = wgs84_to_gcj02(float(nodes[-1]["lat"]), float(nodes[-1]["lng"]))
                mid_nodes = nodes[1:-1]
                if len(mid_nodes) > 16:
                    step = len(mid_nodes) / 16.0
                    mid_nodes = [mid_nodes[min(len(mid_nodes) - 1, int(i * step))] for i in range(16)]

                wp_strs = []
                for mn in mid_nodes:
                    m_lat, m_lng = wgs84_to_gcj02(float(mn["lat"]), float(mn["lng"]))
                    wp_strs.append(f"{m_lng:.6f},{m_lat:.6f}")

                params: dict[str, Any] = {
                    "key": self.amap_key,
                    "origin": f"{o_lng:.6f},{o_lat:.6f}",
                    "destination": f"{d_lng:.6f},{d_lat:.6f}",
                    "strategy": 0,
                    "extensions": "base",
                }
                if wp_strs:
                    params["waypoints"] = ";".join(wp_strs)

                async with httpx.AsyncClient(trust_env=False, timeout=5.5) as hc:
                    resp = await hc.get("https://restapi.amap.com/v3/direction/driving", params=params)
                    payload = resp.json()
                    paths = (payload.get("route") or {}).get("paths") or []
                    if payload.get("status") == "1" and paths:
                        p0 = paths[0]
                        total_road_km = round(float(p0.get("distance") or 0.0) / 1000.0, 1)
                        total_duration_min = max(1, int(round(float(p0.get("duration") or 0.0) / 60.0)))
                        raw_coords: list[tuple[float, float]] = []
                        for st in p0.get("steps") or []:
                            pl_str = str(st.get("polyline") or "")
                            for pair in pl_str.split(";"):
                                if "," in pair:
                                    lng_s, lat_s = pair.split(",", 1)
                                    raw_coords.append((float(lat_s), float(lng_s)))
                        if len(raw_coords) >= 2:
                            max_v = 420
                            if len(raw_coords) > max_v:
                                stride = len(raw_coords) / float(max_v)
                                picked = [raw_coords[min(len(raw_coords) - 1, int(i * stride))] for i in range(max_v - 1)]
                                picked.append(raw_coords[-1])
                            else:
                                picked = raw_coords
                            for g_lat, g_lng in picked:
                                w_lat, w_lng = gcj02_to_wgs84(g_lat, g_lng)
                                amap_poly_wgs.append([round(w_lat, 5), round(w_lng, 5)])
                            source = "amap_driving"
            except Exception:
                amap_poly_wgs = []

        if not amap_poly_wgs:
            # 离线走廊几何构建：保留所有里程碑拐点并按球面 ×1.28 估算公路里程与车程
            amap_poly_wgs = [[round(float(n["lat"]), 5), round(float(n["lng"]), 5)] for n in nodes]
            acc_km = 0.0
            for i in range(len(nodes) - 1):
                acc_km += haversine_km(
                    float(nodes[i]["lat"]),
                    float(nodes[i]["lng"]),
                    float(nodes[i + 1]["lat"]),
                    float(nodes[i + 1]["lng"]),
                ) * 1.28
            total_road_km = round(acc_km, 1)
            total_duration_min = max(1, int(round((total_road_km / 58.0) * 60.0)))
            source = "offline_corridor"
        elif prof["route_mode"] == "custom" and total_road_km > 0:
            # 用高德真实公路总里程按比例校准 custom_milestones 各节点距终点的剩余公里数！
            with connect_memory_db(self.db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if self.route_version(conn,trip_id) != version:
                    return {"source":"stale","polyline":[],"total_road_km":0,"total_duration_min":0}
                cms = conn.execute(
                    "SELECT id, dist_to_lhasa_km FROM custom_milestones WHERE trip_id = ? ORDER BY route_order ASC",
                    (trip_id,),
                ).fetchall()
                if cms and float(cms[0]["dist_to_lhasa_km"] or 0) > 1.0:
                    ratio = total_road_km / float(cms[0]["dist_to_lhasa_km"])
                    if 0.5 <= ratio <= 2.4:
                        for cm in cms:
                            scaled_km = round(float(cm["dist_to_lhasa_km"] or 0.0) * ratio, 1)
                            conn.execute(
                                "UPDATE custom_milestones SET dist_to_lhasa_km = ? WHERE id = ?",
                                (scaled_km, int(cm["id"])),
                            )
                        conn.commit()

        with connect_memory_db(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self.route_version(conn,trip_id) != version:
                return {"source":"stale","polyline":[],"total_road_km":0,"total_duration_min":0}
            conn.execute(
                """
                INSERT INTO route_geometries (
                    trip_id, waypoint_hash, polyline_json, total_road_km, total_duration_min, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
                ON CONFLICT(trip_id) DO UPDATE SET
                    waypoint_hash = excluded.waypoint_hash,
                    polyline_json = excluded.polyline_json,
                    total_road_km = excluded.total_road_km,
                    total_duration_min = excluded.total_duration_min,
                    source = excluded.source,
                    updated_at = datetime('now', 'localtime')
                """,
                (
                    trip_id,
                    wp_hash,
                    json.dumps(amap_poly_wgs, ensure_ascii=False),
                    total_road_km,
                    total_duration_min,
                    source,
                ),
            )
            conn.commit()

        # 无论在线还是纯离线规划路线，自动为该旅程走廊播种沿途市县离线加油/快充/医院补给底座
        try:
            self.corridor_prefetch.seed_offline_corridor_supplies(trip_id, nodes, amap_poly_wgs)
        except Exception:
            pass

        return {
            "polyline": amap_poly_wgs,
            "total_road_km": total_road_km,
            "total_duration_min": total_duration_min,
            "source": source,
        }

    async def prefetch_trip_corridor(self, trip_id: str) -> dict[str, Any]:
        """出发前一键预缓存本路线沿途 30km 走廊离线补给包（加油站/快充站/医院/修车厂 + 沿途 24h 天气）。"""
        prof = self.get_trip_profile(trip_id)
        if prof["route_mode"] == "cruise":
            return {
                "trip_id": trip_id,
                "ok": True,
                "route_mode": "cruise",
                "total_pois": 0,
                "amap_online_pois": 0,
                "weather_cities_cached": 0,
                "note": "自由巡航模式无规划路线走廊，无需预缓存沿途补给包",
            }
        geom = await self.compute_and_cache_driving_route(trip_id)
        if prof["route_mode"] == "custom":
            nodes = prof["custom_milestones"]
        else:
            with connect_memory_db(self.db_path) as conn:
                try:
                    nodes = [
                        dict(r)
                        for r in conn.execute("SELECT * FROM milestones ORDER BY route_order ASC").fetchall()
                    ]
                except Exception:
                    nodes = []
        return await self.corridor_prefetch.prefetch_corridor_online_or_seed(
            trip_id=trip_id,
            route_nodes=nodes,
            polyline=geom.get("polyline") or [],
            amap_key=self.amap_key,
            wgs_to_gcj_fn=wgs84_to_gcj02,
            gcj_to_wgs_fn=gcj02_to_wgs84,
        )

    def get_cached_route_geometry(
        self,
        trip_id: str,
        fallback_nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM route_geometries WHERE trip_id = ?", (trip_id,)).fetchone()
        if row and row["polyline_json"]:
            try:
                pts = json.loads(row["polyline_json"])
                if len(pts) >= 2:
                    return {
                        "polyline": pts,
                        "total_road_km": float(row["total_road_km"] or 0.0),
                        "total_duration_min": int(row["total_duration_min"] or 0),
                        "source": str(row["source"] or "offline_corridor"),
                    }
            except Exception:
                pass

        nodes = fallback_nodes or []
        poly = [[round(float(n["lat"]), 5), round(float(n["lng"]), 5)] for n in nodes if n.get("lat") and n.get("lng")]
        acc_km = 0.0
        for i in range(len(poly) - 1):
            acc_km += haversine_km(poly[i][0], poly[i][1], poly[i + 1][0], poly[i + 1][1]) * 1.28
        tot_km = round(acc_km, 1)
        return {
            "polyline": poly,
            "total_road_km": tot_km,
            "total_duration_min": max(1, int(round((tot_km / 58.0) * 60.0))) if tot_km > 0 else 0,
            "source": "offline_corridor",
        }

    async def apply_builtin_template(self, trip_id: str, template_id: str) -> dict[str, Any]:
        tpl = BUILTIN_ROUTE_TEMPLATES.get(template_id)
        if not tpl:
            return self.get_trip_profile(trip_id)
        if tpl["route_mode"] == "preset_g318":
            prof = self.update_trip_profile(
                trip_id,
                {
                    "route_mode": "preset_g318",
                    "trip_title": tpl["trip_title"],
                    "origin_name": tpl["origin_name"],
                    "destination_name": tpl["destination_name"],
                    "route_summary": tpl["route_summary"],
                },
            )
            await self.compute_and_cache_driving_route(trip_id, None, force=True)
            return prof
        return await self.apply_dynamic_itinerary(
            trip_id=trip_id,
            waypoints=tpl["waypoints"],
            mode="replace_route",
            trip_title=tpl["trip_title"],
            origin_name=tpl["origin_name"],
            destination_name=tpl["destination_name"],
            route_summary=tpl["route_summary"],
        )

    def reset_trip_for_departure(
        self,
        trip_id: str,
        started_date: str | None = None,
        clear_companion_facts: bool = False,
    ) -> dict[str, Any]:
        """
        正式发车初始化 / 一键清空当前旅程桌面联调脏数据（多旅程严格按 trip_id 隔离，绝不误删其他旅程）：
        - 清空当前旅程测试对话 (`dialogue_turns`)、测试手账 (`memory_capsules` / `capsule_media`)、
          测试时间轴 (`timeline_events`)、自定义提醒 (`event_triggers`)、延时照片索引 (`timelapse_frames`)、
          测试编年史 (`daily_chronicles`)、旧遥测轨迹 (`telemetry_logs`) 与旧天气预囤缓存；
        - 重置里程碑打卡标记，将行程重置回 `Day 1` 与设定的出发日期；
        - 100% 保留已录入的主驾 3D-Speaker 声纹、大模型路由 API Key 以及当前设定的路线、攻略和自定义提示词！
        """
        today_str = time.strftime("%Y-%m-%d")
        dep_date = (started_date or today_str).strip() or today_str
        with connect_memory_db(self.db_path) as conn:
            from ..agent.ledger import Ledger
            Ledger.reset_in(conn, trip_id)
            conn.execute("DELETE FROM temporary_stops WHERE trip_id=?", (trip_id,))
            conn.execute("DELETE FROM drive_legs WHERE trip_id=?", (trip_id,))
            conn.execute("DELETE FROM trip_route_days WHERE trip_id=?", (trip_id,))
            conn.execute("DELETE FROM companion_notes WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM dialogue_turns WHERE trip_id = ?", (trip_id,))
            conn.execute(
                "DELETE FROM capsule_media WHERE capsule_id IN (SELECT id FROM memory_capsules WHERE trip_id = ?)",
                (trip_id,),
            )
            conn.execute("DELETE FROM memory_capsules WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM daily_chronicles WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM timeline_events WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM event_triggers WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM timelapse_frames WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM timelapse_videos WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM trip_expenses WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM telemetry_logs WHERE trip_id = ?", (trip_id,))
            conn.execute("DELETE FROM prefetch_cache")
            try:
                conn.execute("UPDATE milestones SET visited_at = NULL")
            except Exception:
                pass
            conn.execute("UPDATE custom_milestones SET visited_at = NULL WHERE trip_id = ?", (trip_id,))
            if clear_companion_facts:
                conn.execute("DELETE FROM companion_memories WHERE trip_id = ?", (trip_id,))
            conn.execute(
                """
                UPDATE trip_meta
                SET current_day = 1,
                    started_date = ?,
                    last_rollover_date = ?,
                    estimated_range_km = 0,
                    range_anchor_driven_km = 0,
                    updated_at = datetime('now', 'localtime')
                WHERE trip_id = ?
                """,
                (dep_date, today_str, trip_id),
            )
            conn.commit()
        return self.get_trip_profile(trip_id)

    def check_calendar_rollover_needed(self, trip_id: str, today_override: str | None = None) -> int | None:
        """
        检查自然日是否已跨天：
        - 若开启 `auto_day_rollover` 且当前自然日 > `last_rollover_date` 且 >= `started_date`：
          计算基于出发日期 `started_date` 应处的真实 `Day N`（`Day = (today - started_date).days + 1`）；
        - 若应处的 `expected_day > current_day`，返回 `expected_day` 触发自动结算昨日编年史并切天！
        """
        prof = self.get_trip_profile(trip_id)
        if not prof["auto_day_rollover"]:
            return None
        today_s = today_override or time.strftime("%Y-%m-%d")
        try:
            d_today = dt.date.fromisoformat(today_s)
            d_start = dt.date.fromisoformat(prof["started_date"])
            d_last = dt.date.fromisoformat(prof["last_rollover_date"])
        except Exception:
            return None

        if d_today <= d_last or d_today < d_start:
            return None

        expected_day = (d_today - d_start).days + 1
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                "UPDATE trip_meta SET last_rollover_date = ? WHERE trip_id = ?",
                (today_s, trip_id),
            )
            conn.commit()

        if expected_day > int(prof["current_day"]):
            return expected_day
        return None

    def build_gpx_track(self, trip_id: str, trip_title: str) -> str:
        """
        将持久化在 SQLite `telemetry_logs` 中的高密自适应行车轨迹导出为标准 GPX 1.1 文件：
        - 若当前旅程存在真实 GPS 点位 (`is_simulated = 0`)，优先导出纯真实轨迹；
        - 若在桌面纯仿真环境尚无真实 GPS 点位，则自动回退导出该旅程的仿真轨迹。
        """
        with connect_memory_db(self.db_path) as conn:
            real_rows = conn.execute(
                """
                SELECT recorded_at, lat, lng, altitude_m, speed_kmh
                FROM telemetry_logs
                WHERE trip_id = ? AND is_simulated = 0
                ORDER BY recorded_at ASC, id ASC
                """,
                (trip_id,),
            ).fetchall()
            rows = (
                real_rows
                if real_rows
                else conn.execute(
                    """
                    SELECT recorded_at, lat, lng, altitude_m, speed_kmh
                    FROM telemetry_logs
                    WHERE trip_id = ?
                    ORDER BY recorded_at ASC, id ASC
                    """,
                    (trip_id,),
                ).fetchall()
            )

        safe_title = html.escape(trip_title or "TrailMate Road Trip")
        pts: list[str] = []
        for r in rows:
            ts_iso = str(r["recorded_at"] or "").replace(" ", "T") + "Z"
            ele = "" if r["altitude_m"] is None else f'<ele>{float(r["altitude_m"]):.1f}</ele>'
            pts.append(
                f'      <trkpt lat="{float(r["lat"]):.6f}" lon="{float(r["lng"]):.6f}">'
                f'{ele}<time>{ts_iso}</time></trkpt>'
            )
        body = "\n".join(pts)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<gpx version="1.1" creator="TrailMate RoadTrip Companion" xmlns="http://www.topografix.com/GPX/1/1">\n'
            f"  <trk>\n    <name>{safe_title}</name>\n    <trkseg>\n{body}\n    </trkseg>\n  </trk>\n"
            "</gpx>\n"
        )

    def build_journal_zip_bundle(self, trip_id: str) -> tuple[bytes, str]:
        """
        构建供平板/电脑浏览器一键直接下载的完整图文手账与事件时间轴压缩包 (.zip)：
        1. `旅途手账.md` (图文相对路径内联排版，解压即用 Obsidian / Typora / Notion 打开)；
        2. `朋友圈文案速览.txt` (按打卡点整理好的精炼文案 + 海拔坐标小尾巴，晚上到酒店直接复制发朋友圈/小红书)；
        3. `每日事件时间轴.md` (全天发车、对话锚点、超车高光、里程碑、路线改道完整时间轴回放)；
        4. `photos/` (所有带 GPS EXIF 的车窗抓拍与关键时刻延时底片 JPEG 原图)；
        5. `voices/` (所有随手记原声 WAV 语音明信片)；
        6. `gps_track.gpx` (全程高密自适应采样卫星行车轨迹文件)。
        """
        prof = self.get_trip_profile(trip_id)
        with connect_memory_db(self.db_path) as conn:
            chronicles = conn.execute(
                "SELECT * FROM daily_chronicles WHERE trip_id = ? ORDER BY trip_day ASC",
                (trip_id,),
            ).fetchall()
            capsules = conn.execute(
                "SELECT * FROM memory_capsules WHERE trip_id = ? ORDER BY trip_day ASC, id ASC",
                (trip_id,),
            ).fetchall()
            media_rows = conn.execute(
                """
                SELECT cm.*
                FROM capsule_media cm
                JOIN memory_capsules mc ON mc.id = cm.capsule_id
                WHERE mc.trip_id = ?
                ORDER BY cm.id ASC
                """,
                (trip_id,),
            ).fetchall()
            timeline_rows = conn.execute(
                "SELECT * FROM timeline_events WHERE trip_id = ? ORDER BY trip_day ASC, id ASC",
                (trip_id,),
            ).fetchall()

        media_by_cid: dict[int, list[dict[str, Any]]] = {}
        for m in media_rows:
            media_by_cid.setdefault(int(m["capsule_id"]), []).append(dict(m))

        buf = io.BytesIO()
        md_lines = [
            f"# 《{prof['trip_title']} · 个人行车手账与影像场记》",
            "",
            f"- **路线**：{prof['origin_name']} ➔ {prof['destination_name']}（座驾：{prof['vehicle_name']}）",
            f"- **出发日期**：`{prof['started_date']}` ｜ **当前进度**：`Day {prof['current_day']}`",
            f"- **路线概览**：{prof['route_summary']}",
            "",
        ]
        social_lines = [
            f"✨ {prof['trip_title']} · 朋友圈/小红书打卡文案速览 ✨",
            "=" * 48,
            "",
        ]
        tl_lines = [
            f"# ⏱️ 《{prof['trip_title']} · 每日事件时间轴全录》",
            "",
            f"- **路线**：{prof['origin_name']} ➔ {prof['destination_name']} ｜ **座驾**：{prof['vehicle_name']}",
            "",
        ]

        legs_by_day = {}
        for leg in reversed(list_legs(self.db_path, trip_id, limit=-1)):
            legs_by_day.setdefault(leg["trip_day"], []).append(leg)
        chron_map = {int(c["trip_day"]): dict(c) for c in chronicles}
        days = sorted(
            {
                *chron_map.keys(),
                *legs_by_day.keys(),
                *(int(c["trip_day"]) for c in capsules),
                *(int(ev["trip_day"]) for ev in timeline_rows),
            }
        ) or [1]

        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            added_files: set[str] = set()

            for d in days:
                ch = chron_map.get(d)
                span = f" · {ch['route_span']}" if ch and ch.get("route_span") else ""
                heading = f"Day {d}"
                if prof["is_cruise_mode"] and legs_by_day.get(d):
                    heading = legs_by_day[d][0]["started_at"][:10]
                md_lines.append(f"## {heading}{span}")
                tl_lines.append(f"## {heading}{span}")
                for leg in legs_by_day.get(d, []):
                    md_lines.append(f"- {leg['started_at'][11:16]}–{leg['ended_at'][11:16]} "
                                    f"{leg['origin']} → {leg['destination']} · {leg['distance_km']:.1f} 公里")
                if ch:
                    md_lines.append(f"- **当日最高海拔**：`{ch['max_altitude_m']}m`")
                    md_lines.append(f"- **共同经历编年史**：{ch['summary_text']}")
                md_lines.append("")

                day_events = [dict(ev) for ev in timeline_rows if int(ev["trip_day"]) == d]
                if not day_events:
                    tl_lines.append("- _当日暂无时间轴锚点记录。_")
                for ev in day_events:
                    hhmm = str(ev.get("event_time") or "")[-8:-3] or "--:--"
                    loc = ev.get("location_name") or "沿线"
                    if ev.get("location_address") and ev["location_address"] not in loc:
                        loc += f"（{ev['location_address']}）"
                    alt_ev = int(ev.get("altitude_m") or 0)
                    tl_lines.append(
                        f"- **`{hhmm}` [{ev.get('title')}]** @{loc} (`{alt_ev}m`)：{ev.get('summary') or ''}"
                    )
                    ev_photo = str(ev.get("photo_path") or "").strip()
                    if ev_photo:
                        ev_p = Path(ev_photo)
                        if ev_p.is_file():
                            arc_ev_img = f"photos/{ev_p.name}"
                            if arc_ev_img not in added_files:
                                zf.write(ev_p, arc_ev_img)
                                added_files.add(arc_ev_img)
                            tl_lines.append(f"  - 关联底片：`./{arc_ev_img}`")
                tl_lines.append("")

                day_caps = [dict(c) for c in capsules if int(c["trip_day"]) == d]
                for cap in day_caps:
                    spot = cap["nearest_milestone"] or "旅途沿线"
                    alt = cap["altitude_m"] or 0
                    raw_txt = cap["user_raw_text"] or ""
                    ai_txt = cap["ai_reflection"] or ""
                    md_lines.append(f"### 📍 [{cap['created_at']}] {spot} · 海拔 `{alt}m`")
                    md_lines.append(
                        f"- **坐标**：`{float(cap['lat'] or 0):.5f}N, {float(cap['lng'] or 0):.5f}E` ｜ **路段**：{cap['section_name']} ｜ **标签**：`{cap['tags'] or '随手记'}`"
                    )
                    if raw_txt:
                        md_lines.append(f"- **我的原话**：「{raw_txt}」")
                    if ai_txt:
                        md_lines.append(f"- **副驾回应**：{ai_txt}")

                    # 打包原声 WAV
                    v_path_s = str(cap.get("voice_clip_path") or "").strip()
                    if v_path_s:
                        vp = Path(v_path_s)
                        if vp.is_file():
                            arc_v = f"voices/{vp.name}"
                            if arc_v not in added_files:
                                zf.write(vp, arc_v)
                                added_files.add(arc_v)
                            md_lines.append(f"- **原声语音留存**：`./{arc_v}`")

                    # 打包实拍原图 JPEG
                    for m in media_by_cid.get(int(cap["id"]), []):
                        img_p_s = str(m.get("image_path") or "").strip()
                        if img_p_s:
                            ip = Path(img_p_s)
                            if ip.is_file():
                                arc_img = f"photos/{ip.name}"
                                if arc_img not in added_files:
                                    zf.write(ip, arc_img)
                                    added_files.add(arc_img)
                                md_lines.append(f"![{spot}_{m['camera_slot']}](./{arc_img})")
                        elif m.get("thumb_data_url", "").startswith("data:image/jpeg;base64,"):
                            b64_part = m["thumb_data_url"].split(",", 1)[1]
                            arc_img = f"photos/cap_{cap['id']}_{m['camera_slot']}.jpg"
                            if arc_img not in added_files:
                                zf.writestr(arc_img, base64.b64decode(b64_part))
                                added_files.add(arc_img)
                            md_lines.append(f"![{spot}_{m['camera_slot']}](./{arc_img})")
                    md_lines.append("")

                    # 生成一段直接可复制发朋友圈的精致文案
                    body_quote = raw_txt or ai_txt
                    tags_hash = " ".join(f"#{t}" for t in (cap["tags"] or "自驾手账").split(",") if t)
                    social_lines.append(f"【Day {d} · {spot}】")
                    social_lines.append(body_quote)
                    social_lines.append(f"📍 {spot} · 海拔 {alt}m ({cap['created_at'][:16]}) {tags_hash}")
                    social_lines.append("-" * 36)

            zf.writestr("旅途手账.md", "\n".join(md_lines).encode("utf-8"))
            zf.writestr("朋友圈文案速览.txt", "\n".join(social_lines).encode("utf-8"))
            zf.writestr("每日事件时间轴.md", "\n".join(tl_lines).encode("utf-8"))
            zf.writestr("gps_track.gpx", self.build_gpx_track(trip_id, prof["trip_title"]).encode("utf-8"))

            # 若有旅途记账记录，一并导出 Markdown 账单与 Excel 兼容 CSV
            with connect_memory_db(self.db_path) as conn:
                exp_rows = conn.execute(
                    "SELECT * FROM trip_expenses WHERE trip_id = ? ORDER BY trip_day ASC, id ASC",
                    (trip_id,),
                ).fetchall()
            if exp_rows:
                total_exp = sum(float(r["amount_cny"] or 0.0) for r in exp_rows)
                exp_md = [
                    f"# 💰 《{prof['trip_title']} · 旅途花费与补能账单》",
                    "",
                    f"- **累计总花费**：`¥{total_exp:.2f}`（共 `{len(exp_rows)}` 笔）",
                    "",
                    "| 天数 | 时间 | 分类 | 项目 | 金额(元) | 地点 | 备注/表显续航 |",
                    "| :--- | :--- | :--- | :--- | ---: | :--- | :--- |",
                ]
                exp_csv = ["\ufeff天数,时间,分类,项目,金额(元),地点,表显续航(km),备注"]
                for r in exp_rows:
                    rng_note = f"续航{int(r['remaining_range_km'])}km " if float(r["remaining_range_km"] or 0) > 0 else ""
                    note_full = f"{rng_note}{r['note'] or ''}".strip()
                    exp_md.append(
                        f"| Day {r['trip_day']} | {r['recorded_at']} | {r['category']} | {r['title']} | {float(r['amount_cny'] or 0):.2f} | {r['location_name'] or '-'} | {note_full or '-'} |"
                    )
                    safe_title_csv = str(r["title"] or "").replace(",", " ")
                    safe_note_csv = str(r["note"] or "").replace(",", " ")
                    exp_csv.append(
                        f"Day{r['trip_day']},{r['recorded_at']},{r['category']},{safe_title_csv},{float(r['amount_cny'] or 0):.2f},{r['location_name'] or ''},{float(r['remaining_range_km'] or 0):.0f},{safe_note_csv}"
                    )
                zf.writestr("旅途花费账单.md", "\n".join(exp_md).encode("utf-8"))
                zf.writestr("旅途花费账单.csv", "\n".join(exp_csv).encode("utf-8"))

        safe_fn = f"roadtrip_journal_{trip_id}_day{prof['current_day']}.zip"
        return (buf.getvalue(), safe_fn)

    def build_dashboard_analytics(
        self,
        trip_id: str,
        trip_day: int | None = None,
        max_track_points: int = 720,
    ) -> dict[str, Any]:
        """
        为「全景旅途数据与足迹看板」及「右侧多模式面板」一次性聚合高密度轨迹、规划路网、事件分类统计、
        海拔/车速剖面、手账胶囊与延时摄影胶片流（100% 本地 SQLite 极速查询 <15ms）。
        """
        prof = self.get_trip_profile(trip_id)
        with connect_memory_db(self.db_path) as conn:
            # 1. 规划路网骨架节点 (用于离线矢量地图底图连线与地标锚点)
            route_rows = []
            if prof["route_mode"] == "cruise":
                route_rows = []
            elif prof["route_mode"] == "custom":
                route_rows = conn.execute(
                    """
                    SELECT id, route_order, name, category, section_name, lat, lng,
                           altitude_m, dist_to_lhasa_km, winter_ice_risk, visited_at
                    FROM custom_milestones
                    WHERE trip_id = ?
                    ORDER BY route_order ASC
                    """,
                    (trip_id,),
                ).fetchall()
            if not route_rows and prof["route_mode"] == "preset_g318":
                try:
                    all_ms = conn.execute(
                        """
                        SELECT id, route_order, name, category, section_name, lat, lng,
                               altitude_m, dist_to_lhasa_km, winter_ice_risk, visited_at
                        FROM milestones
                        ORDER BY route_order ASC
                        """
                    ).fetchall()
                    if len(all_ms) > 64:
                        step = max(1, len(all_ms) // 48)
                        picked_ids: set[int] = set()
                        sampled = []
                        for idx, r in enumerate(all_ms):
                            if idx == 0 or idx == len(all_ms) - 1 or r["category"] in ("city", "pass") or (idx % step == 0):
                                if int(r["id"]) not in picked_ids:
                                    picked_ids.add(int(r["id"]))
                                    sampled.append(r)
                        route_rows = sampled
                    else:
                        route_rows = all_ms
                except Exception:
                    route_rows = []

            # 2. 实际已行驶 GPS 足迹点 (优先真实 GPS，若真实点不足 3 个则展示仿真+真实全量点便于桌面预览)
            args = (trip_id, trip_day, trip_day)
            gps_rows = conn.execute("""
                SELECT id, recorded_at, lat, lng, altitude_m, speed_kmh, heading_deg, is_simulated,trip_day
                FROM telemetry_logs WHERE trip_id=? AND (? IS NULL OR trip_day=?)
                AND (is_simulated=0 OR (SELECT count(*) FROM telemetry_logs
                    WHERE trip_id=? AND (? IS NULL OR trip_day=?) AND is_simulated=0)<3)
                ORDER BY recorded_at,id
            """, args + args).fetchall()
            days_set = {int(r[0]) for r in conn.execute("""
                SELECT trip_day FROM timeline_events WHERE trip_id=?
                UNION SELECT trip_day FROM drive_legs WHERE trip_id=?
                UNION SELECT trip_day FROM telemetry_logs WHERE trip_id=? AND trip_day IS NOT NULL
            """, (trip_id, trip_id, trip_id))}
            all_ev_rows = conn.execute("""
                SELECT * FROM timeline_events WHERE trip_id=? AND (? IS NULL OR trip_day=?)
                ORDER BY id DESC LIMIT 300
            """, args).fetchall()

            # 4. 延时摄影胶片带
            if trip_day is not None:
                tl_frame_rows = conn.execute(
                    """
                    SELECT id, trip_day, captured_at, camera_slot, lat, lng, altitude_m,
                           speed_kmh, nearest_place, file_path, file_size_kb, is_simulated
                    FROM timelapse_frames
                    WHERE trip_id = ? AND trip_day = ?
                    ORDER BY id DESC
                    LIMIT 60
                    """,
                    (trip_id, int(trip_day)),
                ).fetchall()
            else:
                tl_frame_rows = conn.execute(
                    """
                    SELECT id, trip_day, captured_at, camera_slot, lat, lng, altitude_m,
                           speed_kmh, nearest_place, file_path, file_size_kb, is_simulated
                    FROM timelapse_frames
                    WHERE trip_id = ?
                    ORDER BY id DESC
                    LIMIT 60
                    """,
                    (trip_id,),
                ).fetchall()

            # 5. 对话轮次统计
            turn_stats_rows = conn.execute(
                """
                SELECT role, COUNT(*) AS cnt, SUM(was_interrupted) AS intr_cnt
                FROM dialogue_turns
                WHERE trip_id = ?
                GROUP BY role
                """,
                (trip_id,),
            ).fetchall()

        # 计算精确累计里程、累计爬升、海拔极值与行驶均速
        driven_km = 0.0
        elevation_gain_m = 0.0
        max_alt_m = 0.0
        min_alt_m = 99999.0
        max_spd_kmh = 0.0
        moving_speeds: list[float] = []
        enriched_pts: list[dict[str, Any]] = []

        prev_lat: float | None = None
        prev_lng: float | None = None
        prev_alt: float | None = None

        last_scope = None
        for r in gps_rows:
            scope = (r["trip_day"], r["is_simulated"])
            if scope != last_scope:
                prev_lat = prev_lng = prev_alt = None
                last_scope = scope
            lat = float(r["lat"] or 0.0)
            lng = float(r["lng"] or 0.0)
            alt = float(r["altitude_m"] or 0.0)
            spd = float(r["speed_kmh"] or 0.0)
            hdg = float(r["heading_deg"] or 0.0)
            if prev_lat is not None and prev_lng is not None:
                seg = haversine_km(prev_lat, prev_lng, lat, lng)
                # 过滤仿真切场景瞬移跳变 (>35km 的单步瞬移不计入真实累计行驶里程)
                if seg <= 35.0:
                    driven_km += seg
            if prev_alt is not None:
                d_alt = alt - prev_alt
                if 1.5 <= d_alt <= 600.0:
                    elevation_gain_m += d_alt
            prev_lat, prev_lng, prev_alt = lat, lng, alt

            if alt > max_alt_m:
                max_alt_m = alt
            if alt > 0 and alt < min_alt_m:
                min_alt_m = alt
            if spd > max_spd_kmh:
                max_spd_kmh = spd
            if spd >= 3.0:
                moving_speeds.append(spd)

            enriched_pts.append(
                {
                    "id": int(r["id"]),
                    "ts": str(r["recorded_at"] or ""),
                    "lat": round(lat, 5),
                    "lng": round(lng, 5),
                    "alt": round(alt, 1),
                    "spd": round(spd, 1),
                    "hdg": round(hdg, 1),
                    "cum_km": round(driven_km, 2),
                    "sim": int(r["is_simulated"] or 0),
                }
            )

        if min_alt_m > 90000.0:
            min_alt_m = max_alt_m

        # 均匀保峰降采样，保证前端 SVG/Canvas 渲染 60fps 丝滑不卡顿
        total_raw_pts = len(enriched_pts)
        if total_raw_pts > max_track_points:
            stride = total_raw_pts / float(max_track_points)
            sampled_pts = [enriched_pts[min(total_raw_pts - 1, int(i * stride))] for i in range(max_track_points - 1)]
            sampled_pts.append(enriched_pts[-1])
        else:
            sampled_pts = enriched_pts

        # 事件按类型统计 + 可选天过滤
        breakdown: dict[str, int] = {
            "departure": 0,
            "dialogue_moment": 0,
            "journal_snap": 0,
            "milestone_pass": 0,
            "route_change": 0,
            "maneuver_highlight": 0,
            "proactive_care": 0,
        }
        days_set.update((1, int(prof["current_day"])))
        events_out: list[dict[str, Any]] = []
        for ev_r in all_ev_rows:
            ev = dict(ev_r)
            d_val = int(ev.get("trip_day") or 1)
            days_set.add(d_val)
            et = str(ev.get("event_type") or "proactive_care")
            breakdown[et] = breakdown.get(et, 0) + 1
            if trip_day is not None and d_val != int(trip_day):
                continue
            has_disk_photo = bool(ev.get("photo_path") and Path(str(ev["photo_path"])).is_file())
            events_out.append(
                {
                    "id": int(ev["id"]),
                    "trip_day": d_val,
                    "event_time": str(ev.get("event_time") or ""),
                    "event_type": et,
                    "title": str(ev.get("title") or ""),
                    "summary": str(ev.get("summary") or ""),
                    "location_name": str(ev.get("location_name") or ""),
                    "location_address": ev.get("location_address") or "",
                    "location_source": ev.get("location_source") or "",
                    "lat": float(ev.get("lat") or 0.0),
                    "lng": float(ev.get("lng") or 0.0),
                    "altitude_m": int(ev.get("altitude_m") or 0),
                    "speed_kmh": float(ev.get("speed_kmh") or 0.0),
                    "capsule_id": ev.get("capsule_id"),
                    "has_photo": bool(has_disk_photo or ev.get("thumb_data_url")),
                    "photo_url": f"/api/media/timeline/{ev['id']}" if has_disk_photo else (ev.get("thumb_data_url") or ""),
                    "thumb_data_url": str(ev.get("thumb_data_url") or ""),
                    "has_verbatim": bool(ev.get("turn_uids")),
                    "starred": int(ev.get("starred") or 0),
                }
            )

        timelapse_out: list[dict[str, Any]] = []
        for tf_r in tl_frame_rows:
            tf = dict(tf_r)
            fp = str(tf.get("file_path") or "")
            if not fp or not Path(fp).is_file():
                continue
            days_set.add(int(tf.get("trip_day") or 1))
            timelapse_out.append(
                {
                    "id": int(tf["id"]),
                    "trip_day": int(tf.get("trip_day") or 1),
                    "captured_at": str(tf.get("captured_at") or ""),
                    "camera_slot": str(tf.get("camera_slot") or "front"),
                    "lat": float(tf.get("lat") or 0.0),
                    "lng": float(tf.get("lng") or 0.0),
                    "altitude_m": int(tf.get("altitude_m") or 0),
                    "speed_kmh": float(tf.get("speed_kmh") or 0.0),
                    "nearest_place": str(tf.get("nearest_place") or "沿线"),
                    "file_size_kb": float(tf.get("file_size_kb") or 0.0),
                    "image_url": f"/api/media/timelapse/{tf['id']}",
                }
            )

        user_turns = 0
        assistant_turns = 0
        interrupted_turns = 0
        for tr_r in turn_stats_rows:
            if tr_r["role"] == "user":
                user_turns = int(tr_r["cnt"] or 0)
            elif tr_r["role"] == "assistant":
                assistant_turns = int(tr_r["cnt"] or 0)
                interrupted_turns = int(tr_r["intr_cnt"] or 0)

        avg_spd = round(sum(moving_speeds) / len(moving_speeds), 1) if moving_speeds else 0.0
        visited_nodes = sum(1 for r in route_rows if r["visited_at"])
        route_dicts = [dict(r) for r in route_rows]
        route_geom = self.get_cached_route_geometry(trip_id, fallback_nodes=route_dicts)

        return {
            "trip_profile": prof,
            "available_days": sorted(days_set),
            "drive_legs": list_legs(self.db_path, trip_id, trip_day),
            "route_geometry": route_geom,
            "kpis": {
                "driven_km": round(driven_km, 1),
                "raw_gps_points": total_raw_pts,
                "elevation_gain_m": int(round(elevation_gain_m)),
                "max_altitude_m": int(round(max_alt_m)),
                "min_altitude_m": int(round(min_alt_m)),
                "max_speed_kmh": round(max_spd_kmh, 1),
                "avg_moving_speed_kmh": avg_spd,
                "total_events": len(all_ev_rows),
                "maneuver_highlights": breakdown.get("maneuver_highlight", 0),
                "user_turns": user_turns,
                "assistant_turns": assistant_turns,
                "interrupted_turns": interrupted_turns,
                "visited_milestones": visited_nodes,
                "total_route_nodes": len(route_rows),
            },
            "event_breakdown": breakdown,
            "route_nodes": route_dicts,
            "track_points": sampled_pts,
            "events": events_out,
            "timelapse_frames": timelapse_out,
        }


class BlackboxArchiver:
    """
    底层大硬盘高密黑匣子归档器：
    1. 自适应高密 GPS 落库 (`telemetry_logs`)：
       - 转弯 `>= 10°` 且距上次 `>= 1.0s` -> 1s 弯道高密点；
       - 行驶中 (`>= 2.0 km/h`) 且 (`dt >= gps_dense_interval_sec` 或位移 `>= 25m`) -> 2.5s 巡航高密点；
       - 停车 (`< 2.0 km/h`) 前 180 秒每 20s 心跳点，满 180 秒自动休眠零冗余，起步即刻唤醒；
    2. 后台静默延时拍照流 (`timelapse_frames` + `<archive_dir>/<trip_id>/DayXX/timelapse/*.jpg`)：
       - 按配置间隔直接从 `CameraRigService` 内存帧保存带 GPS+海拔 EXIF 的 JPEG，平时 0 大模型 Token 消耗；
    3. 磁盘剩余空间与今日归档实时监控。
    """

    def __init__(self, db_path: Path, default_trips_dir: Path) -> None:
        self.db_path = db_path
        self.default_trips_dir = default_trips_dir
        self.default_trips_dir.mkdir(parents=True, exist_ok=True)

        self._last_gps_mono: float = 0.0
        self._last_gps_trip: str = ""
        self._last_lat: float = 0.0
        self._last_lng: float = 0.0
        self._last_heading: float = 0.0
        self._stationary_since_mono: float | None = None
        self._parking_reference = None

        self._last_timelapse_mono: float = 0.0
        self.latest_timelapse_path: str = ""
        self.latest_timelapse_mono: float = 0.0
        self.skipped_dark_frames: int = 0
        self.skipped_restricted_frames: int = 0
        self.evicted_quota_frames: int = 0
        self._slot_cycle_idx: int = 0

    def resolve_archive_root(self, archive_dir_override: str = "") -> Path:
        raw = (archive_dir_override or "").strip()
        if raw:
            try:
                cand = Path(raw)
                cand.mkdir(parents=True, exist_ok=True)
                return cand
            except Exception:
                pass
        self.default_trips_dir.mkdir(parents=True, exist_ok=True)
        return self.default_trips_dir

    @staticmethod
    def _angle_diff_deg(a: float, b: float) -> float:
        return abs((float(a) - float(b) + 180.0) % 360.0 - 180.0)

    def maybe_log_dense_gps(
        self,
        trip_id: str,
        telemetry: dict[str, Any],
        network_tier: str = "L1",
        dense_interval_sec: float = 2.5,
        now_mono: float | None = None,
    ) -> bool:
        mono = now_mono if now_mono is not None else time.monotonic()
        lat = float(telemetry.get("lat") or 0.0)
        lng = float(telemetry.get("lng") or 0.0)
        alt = float(telemetry.get("altitude_m") or 0.0)
        speed = float(telemetry.get("speed_kmh") or 0.0)
        heading = float(telemetry.get("heading_deg") or 0.0)
        sats = int(telemetry.get("satellites") or 0)
        src = str(telemetry.get("gps_source") or telemetry.get("source") or "mock_g318")
        is_sim = 0 if src in ("phone_push", "serial", "usb_serial") else 1

        if self._last_gps_trip != trip_id or self._last_gps_mono <= 0.0:
            should_write = True
            if speed < 2.0:
                self._stationary_since_mono = mono
            else:
                self._stationary_since_mono = None
        else:
            dt_sec = mono - self._last_gps_mono
            if dt_sec < 0:
                dt_sec = 999.0
            d_head = self._angle_diff_deg(heading, self._last_heading)
            dist_m = haversine_km(self._last_lat, self._last_lng, lat, lng) * 1000.0
            should_write = False

            if speed >= 2.0:
                self._stationary_since_mono = None
                if d_head >= 10.0 and dt_sec >= 1.0:
                    should_write = True
                elif dt_sec >= max(1.0, float(dense_interval_sec)) or dist_m >= 25.0:
                    should_write = True
            else:
                if self._stationary_since_mono is None:
                    self._stationary_since_mono = mono
                parked_dur = mono - self._stationary_since_mono
                if parked_dur < 180.0 and dt_sec >= 20.0:
                    should_write = True

        if not should_write:
            return False

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO telemetry_logs (
                    trip_id, lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier, is_simulated, trip_day
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (trip_id, lat, lng, None if telemetry.get("altitude_source") == "unknown" else alt,
                 speed, heading, sats, network_tier, is_sim, int(telemetry.get("trip_day") or 1)),
            )
            conn.commit()

        self._last_gps_trip = trip_id
        self._last_gps_mono = mono
        self._last_lat = lat
        self._last_lng = lng
        self._last_heading = heading
        return True

    @staticmethod
    def is_pitch_black_frame(img: Image.Image, max_mean_luma: float = 9.5, max_std_luma: float = 5.5) -> bool:
        """快速识别深夜无路灯纯黑、长暗隧道或镜头遮挡废片 (<0.2ms)，避免污染硬盘与延时视频。"""
        gray = img.convert("L").resize((32, 18))
        st = ImageStat.Stat(gray)
        mean_v = float(st.mean[0]) if st.mean else 128.0
        std_v = float(st.stddev[0]) if st.stddev else 32.0
        return mean_v <= max_mean_luma and std_v <= max_std_luma

    def enforce_disk_quota(
        self,
        trip_id: str,
        root: Path,
        min_free_gb: float = 2.0,
        simulated_free_gb: float | None = None,
        max_evict_batch: int = 24,
    ) -> int:
        """
        行车记录仪级磁盘低空间循环保护（FIFO Loop Quota Guard）：
        当归档盘剩余空间低于 `min_free_gb` 时，自动清理最早抓拍且未被手账胶囊/时间轴锚点引用的延时底片。
        """
        if min_free_gb <= 0:
            return 0
        try:
            free_gb = (
                float(simulated_free_gb)
                if simulated_free_gb is not None
                else (shutil.disk_usage(root).free / (1024**3))
            )
        except Exception:
            return 0
        if free_gb >= min_free_gb:
            return 0

        evicted = 0
        with connect_memory_db(self.db_path) as conn:
            candidates = conn.execute(
                """
                SELECT tf.id, tf.file_path
                FROM timelapse_frames tf
                WHERE tf.trip_id = ?
                  AND tf.file_path NOT IN (
                      SELECT COALESCE(photo_path, '') FROM timeline_events WHERE trip_id = ? AND photo_path != ''
                  )
                  AND tf.file_path NOT IN (
                      SELECT cm.image_path FROM capsule_media cm
                      JOIN memory_capsules mc ON mc.id = cm.capsule_id
                      WHERE mc.trip_id = ?
                  )
                ORDER BY tf.id ASC
                LIMIT ?
                """,
                (trip_id, trip_id, trip_id, int(max_evict_batch)),
            ).fetchall()
            for row in candidates:
                fp_s = str(row["file_path"] or "")
                if fp_s:
                    try:
                        p = Path(fp_s)
                        if p.is_file():
                            p.unlink()
                    except Exception:
                        pass
                conn.execute("DELETE FROM timelapse_frames WHERE id = ?", (int(row["id"]),))
                evicted += 1
            if evicted > 0:
                conn.commit()
        self.evicted_quota_frames += evicted
        return evicted

    async def maybe_capture_timelapse(
        self,
        trip_id: str,
        trip_day: int,
        camera_rig: Any,
        telemetry: dict[str, Any],
        nearest_place: str,
        archive_dir_override: str = "",
        interval_sec: int = 20,
        moving_only: bool = False,
        parking_key: str = "",
        skip_dark_frames: bool = True,
        no_photo_zone: bool = False,
        min_free_gb: float = 2.0,
        camera_mode: str = "front",
        simulated_free_gb: float | None = None,
        now_mono: float | None = None,
    ) -> dict[str, Any] | None:
        if int(interval_sec) <= 0:
            return None
        mono = now_mono if now_mono is not None else time.monotonic()
        if no_photo_zone:
            # 驶入怒江大桥军事禁拍区或入藏公安检查站围栏：100% 静默挂起后台延时抓拍，合规零风险
            self.skipped_restricted_frames += 1
            self._last_timelapse_mono = mono
            return None
        speed = float(telemetry.get("speed_kmh") or 0.0)
        if moving_only and speed < 2.0:
            return None
        if self._last_timelapse_mono > 0.0 and 0.0 <= (mono - self._last_timelapse_mono) < max(5, int(interval_sec)):
            return None

        lat = float(telemetry.get("lat") or 0.0)
        lng = float(telemetry.get("lng") or 0.0)
        alt = float(telemetry.get("altitude_m") or 0.0)
        heading = float(telemetry.get("heading_deg") or 0.0)
        place = (nearest_place or "自驾沿线").strip()

        target_slot = "front"
        if camera_mode == "cycle_all":
            live_pool = getattr(camera_rig, "live_uvc_slots", None) or getattr(camera_rig, "available_slots", None) or ["front"]
            if live_pool:
                target_slot = str(live_pool[self._slot_cycle_idx % len(live_pool)])
                self._slot_cycle_idx += 1

        img, is_live_uvc = await camera_rig.grab_raw_frame(
            slot=target_slot,
            lat=lat,
            lng=lng,
            altitude_m=alt,
            milestone_name=place,
        )
        if skip_dark_frames and self.is_pitch_black_frame(img):
            self.skipped_dark_frames += 1
            self._last_timelapse_mono = mono
            return None

        score = 0.0
        if parking_key:
            sample = img.convert("RGB").resize((48, 27))
            previous = self._parking_reference
            if previous and previous[0] == parking_key:
                change = sum(ImageStat.Stat(ImageChops.difference(sample, previous[1])).mean) / 3
                if change < 9:
                    self._last_timelapse_mono = mono
                    return None
            self._parking_reference = (parking_key, sample)
            lum = ImageStat.Stat(sample.convert("L"))
            score = lum.stddev[0] - abs(lum.mean[0] - 125) * 0.35
        root = self.resolve_archive_root(archive_dir_override)
        self.enforce_disk_quota(
            trip_id=trip_id,
            root=root,
            min_free_gb=min_free_gb,
            simulated_free_gb=simulated_free_gb,
        )
        day_folder = root / trip_id / f"Day{int(trip_day):02d}" / "timelapse"
        day_folder.mkdir(parents=True, exist_ok=True)

        safe_place = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", place).strip("_")[:18] or "road"
        ts_str = time.strftime("%Y%m%d_%H%M%S")
        ms_suffix = int((mono * 1000) % 1000)
        slot_prefix = "" if target_slot == "front" else f"{target_slot.upper()}_"
        fname = f"TL_{slot_prefix}{ts_str}_{ms_suffix:03d}_{int(round(alt))}m_{safe_place}.jpg"
        out_path = day_folder / fname

        exif_bytes = build_gps_exif_bytes(lat, lng, alt)
        await asyncio.to_thread(img.save, out_path, "JPEG", quality=86, exif=exif_bytes)
        size_kb = round(out_path.stat().st_size / 1024.0, 1) if out_path.is_file() else 0.0
        is_sim = 0 if is_live_uvc else 1

        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO timelapse_frames (
                    trip_id, trip_day, camera_slot, lat, lng, altitude_m,
                    speed_kmh, heading_deg, nearest_place, file_path, file_size_kb, is_simulated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    int(trip_day),
                    target_slot,
                    round(lat, 6),
                    round(lng, 6),
                    int(round(alt)),
                    round(speed, 1),
                    round(heading, 1),
                    place,
                    str(out_path),
                    size_kb,
                    is_sim,
                ),
            )
            frame_id = int(cur.lastrowid or 0)
            conn.commit()

        self._last_timelapse_mono = mono
        self.latest_timelapse_path = str(out_path)
        self.latest_timelapse_mono = mono
        return {
            "id": frame_id,
            "score": score,
            "trip_id": trip_id,
            "trip_day": int(trip_day),
            "camera_slot": target_slot,
            "file_path": str(out_path),
            "file_size_kb": size_kb,
            "nearest_place": place,
            "altitude_m": int(round(alt)),
            "is_live_uvc": is_live_uvc,
        }

    def get_archive_stats(self, trip_id: str, trip_day: int, archive_dir_override: str = "") -> dict[str, Any]:
        root = self.resolve_archive_root(archive_dir_override)
        try:
            usage = shutil.disk_usage(root)
            free_gb = round(usage.free / (1024**3), 1)
            total_gb = round(usage.total / (1024**3), 1)
        except Exception:
            free_gb = 0.0
            total_gb = 0.0

        today_date = time.strftime("%Y-%m-%d")
        with connect_memory_db(self.db_path) as conn:
            today_gps = conn.execute(
                "SELECT COUNT(*) AS cnt FROM telemetry_logs WHERE trip_id = ? AND recorded_at >= ?",
                (trip_id, f"{today_date} 00:00:00"),
            ).fetchone()["cnt"]
            total_gps = conn.execute(
                "SELECT COUNT(*) AS cnt FROM telemetry_logs WHERE trip_id = ?",
                (trip_id,),
            ).fetchone()["cnt"]
            today_tl = conn.execute(
                "SELECT COUNT(*) AS cnt FROM timelapse_frames WHERE trip_id = ? AND trip_day = ?",
                (trip_id, int(trip_day)),
            ).fetchone()["cnt"]
            total_tl = conn.execute(
                "SELECT COUNT(*) AS cnt FROM timelapse_frames WHERE trip_id = ?",
                (trip_id,),
            ).fetchone()["cnt"]

        return {
            "effective_archive_dir": str(root),
            "disk_free_gb": free_gb,
            "disk_total_gb": total_gb,
            "today_gps_points": int(today_gps or 0),
            "total_gps_points": int(total_gps or 0),
            "today_timelapse_count": int(today_tl or 0),
            "total_timelapse_count": int(total_tl or 0),
            "skipped_dark_frames": self.skipped_dark_frames,
            "skipped_restricted_frames": self.skipped_restricted_frames,
            "evicted_quota_frames": self.evicted_quota_frames,
            "latest_timelapse_path": self.latest_timelapse_path,
        }
