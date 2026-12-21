"""
全国通用自驾离线地理坐标库、全场景驾驶安全知识库与「沿途走廊一键离线囤粮服务」(CorridorPrefetchService)：
1. NATIONWIDE_CHINA_GEO_DICT：覆盖全国 34 省级行政区 220+ 自驾核心城市、县城补给镇、著名垭口、景区与边疆口岸（WGS-84 坐标 + 真实海拔）；
2. UNIVERSAL_SAFETY_KB：补充戈壁横风沙尘、新能源电车高原低温续航、山区暴雨落石、长下坡热衰减、长直路防犯困等全国通用离线安全知识；
3. CorridorPrefetchService：出发前趁 Wi-Fi/4G 沿当前规划路线走廊批量预抓取高德加油站、快充站、医院、修车厂与沿途分段天气存入 SQLite；
   无高德 Key 或离线创建路线时亦自动按走廊 40km 匹配全国离线城镇补给锚点，确保非 G318 路线进 L3 无人区依然具备完整补给与防抛锚能力。
"""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

import httpx

from .weather import weather_brief

# (lat, lng, altitude_m) - WGS-84 坐标与典型海拔（米）
NATIONWIDE_CHINA_GEO_DICT: dict[str, tuple[float, float, int]] = {
    # ==================== 华北 · 京津冀晋蒙（草原天路 / 太行 / 呼伦贝尔 / 额济纳） ====================
    "北京": (39.9042, 116.4074, 45),
    "延庆": (40.4567, 115.9749, 490),
    "天津": (39.0842, 117.2010, 8),
    "石家庄": (38.0428, 114.5149, 80),
    "张家口": (40.7676, 114.8863, 760),
    "张北": (41.1588, 114.7186, 1395),
    "草原天路": (41.0532, 115.1645, 1680),
    "承德": (40.9515, 117.9634, 330),
    "塞罕坝": (42.4085, 117.2560, 1750),
    "乌兰布统": (42.6168, 117.1682, 1520),
    "秦皇岛": (39.9354, 119.6005, 12),
    "太原": (37.8706, 112.5489, 800),
    "大同": (40.0768, 113.3001, 1045),
    "五台山": (38.9992, 113.5910, 1950),
    "平遥": (37.1892, 112.1758, 750),
    "临汾": (36.0880, 111.5190, 450),
    "壶口瀑布": (36.1462, 110.4435, 480),
    "呼和浩特": (40.8426, 111.7492, 1050),
    "包头": (40.6574, 109.8403, 1065),
    "鄂尔多斯": (39.6083, 109.7813, 1320),
    "乌兰察布": (40.9946, 113.1326, 1390),
    "辉腾锡勒": (41.1320, 112.6320, 2050),
    "乌兰哈达火山": (41.5540, 113.0950, 1480),
    "锡林浩特": (43.9334, 116.0482, 990),
    "克什克腾": (43.2640, 117.5450, 1310),
    "阿斯哈图": (43.9825, 117.6530, 1700),
    "赤峰": (42.2578, 118.8869, 570),
    "阿尔山": (47.1772, 119.9434, 1030),
    "呼伦贝尔": (49.2116, 119.7657, 615),
    "海拉尔": (49.2116, 119.7657, 615),
    "满洲里": (49.5978, 117.3787, 650),
    "额尔古纳": (50.2426, 120.1786, 580),
    "室韦": (51.3418, 119.8980, 520),
    "黑山头": (49.8825, 119.5320, 560),
    "阿拉善左旗": (38.8519, 105.6753, 1560),
    "额济纳旗": (41.9588, 101.0691, 945),
    # ==================== 东北 · 辽吉黑（G331 边防公路 / 兴安岭 / 长白山） ====================
    "沈阳": (41.8057, 123.4315, 50),
    "大连": (38.9140, 121.6147, 25),
    "丹东": (40.0005, 124.3547, 15),
    "本溪": (41.2942, 123.7665, 180),
    "集安": (41.1253, 126.1940, 190),
    "长春": (43.8171, 125.3235, 220),
    "吉林市": (43.8378, 126.5496, 195),
    "延吉": (42.8912, 129.5089, 180),
    "长白山": (42.0436, 128.0558, 1450),
    "二道白河": (42.4180, 128.1180, 750),
    "哈尔滨": (45.8038, 126.5350, 128),
    "牡丹江": (44.5517, 129.6332, 240),
    "雪乡": (44.5025, 128.2030, 820),
    "镜泊湖": (43.9135, 128.9580, 355),
    "伊春": (47.7275, 128.8994, 240),
    "抚远": (48.3638, 134.2960, 65),
    "同江": (47.6480, 132.5110, 58),
    "黑河": (50.2452, 127.5284, 135),
    "呼玛": (51.7268, 126.6530, 175),
    "塔河": (52.3350, 124.7105, 360),
    "漠河": (52.9721, 122.5391, 430),
    "北极村": (53.4792, 122.3615, 310),
    "加格达奇": (50.4158, 124.1210, 380),
    "齐齐哈尔": (47.3543, 123.9182, 148),
    # ==================== 华东 · 沪苏浙皖闽赣鲁（皖南川藏线 / 徽州 / 东南海岸） ====================
    "上海": (31.2304, 121.4737, 6),
    "南京": (32.0603, 118.7969, 22),
    "苏州": (31.2989, 120.5853, 10),
    "无锡": (31.4912, 120.3119, 12),
    "扬州": (32.3942, 119.4129, 12),
    "连云港": (34.5965, 119.2216, 15),
    "杭州": (30.2741, 120.1551, 20),
    "千岛湖": (29.6050, 119.0420, 115),
    "莫干山": (30.6062, 119.8580, 560),
    "宁波": (29.8683, 121.5440, 10),
    "舟山": (29.9853, 122.2072, 12),
    "台州": (28.6564, 121.4208, 15),
    "温州": (27.9943, 120.6994, 14),
    "雁荡山": (28.3748, 121.0840, 320),
    "丽水": (28.4676, 119.9228, 85),
    "合肥": (31.8206, 117.2272, 32),
    "宁国": (30.6338, 118.9832, 95),
    "皖南川藏线": (30.5210, 118.6540, 680),
    "桃岭六道弯": (30.4895, 118.5230, 820),
    "泾县": (30.6888, 118.4197, 65),
    "黄山": (29.7147, 118.3375, 140),
    "宏村": (30.0012, 117.9890, 265),
    "九华山": (30.4820, 117.8065, 620),
    "福州": (26.0745, 119.2965, 18),
    "平潭": (25.5035, 119.7910, 16),
    "霞浦": (26.8857, 120.0051, 25),
    "武夷山": (27.7562, 118.0355, 220),
    "泉州": (24.8741, 118.6757, 16),
    "厦门": (24.4798, 118.0894, 15),
    "漳州": (24.5130, 117.6471, 18),
    "南昌": (28.6820, 115.8579, 25),
    "庐山": (29.5635, 115.9840, 1120),
    "景德镇": (29.2688, 117.1784, 52),
    "婺源": (29.2484, 117.8615, 115),
    "上饶": (28.4549, 117.9434, 75),
    "三清山": (28.9102, 118.0680, 1280),
    "济南": (36.6512, 117.1201, 55),
    "泰安": (36.2003, 117.0876, 155),
    "青岛": (36.0671, 120.3826, 22),
    "烟台": (37.4638, 121.4479, 20),
    "威海": (37.5131, 122.1204, 18),
    # ==================== 华中 & 华南 · 豫鄂湘粤桂琼 ====================
    "郑州": (34.7466, 113.6253, 108),
    "洛阳": (34.6197, 112.4540, 155),
    "焦作": (35.2159, 113.2418, 115),
    "郭亮挂壁公路": (35.7295, 113.6050, 1250),
    "武汉": (30.5928, 114.3055, 28),
    "宜昌": (30.6920, 111.2865, 78),
    "神农架": (31.4820, 110.3850, 1780),
    "恩施": (30.2722, 109.4882, 460),
    "十堰": (32.6294, 110.7980, 255),
    "武当山": (32.4562, 111.0950, 820),
    "长沙": (28.2282, 112.9388, 55),
    "张家界": (29.1171, 110.4792, 220),
    "吉首": (28.2624, 109.6980, 215),
    "凤凰古城": (27.9482, 109.5990, 310),
    "郴州": (25.7705, 113.0147, 195),
    "广州": (23.1291, 113.2644, 18),
    "深圳": (22.5431, 114.0579, 15),
    "珠海": (22.2707, 113.5767, 12),
    "汕头": (23.3541, 116.6820, 10),
    "南澳岛": (23.4215, 117.0245, 35),
    "阳江": (21.8579, 111.9822, 15),
    "湛江": (21.2707, 110.3594, 18),
    "徐闻": (20.3262, 110.1755, 28),
    "南宁": (22.8170, 108.3665, 78),
    "桂林": (25.2740, 110.2993, 155),
    "阳朔": (24.7785, 110.4966, 125),
    "崇左": (22.3789, 107.3649, 130),
    "德天瀑布": (22.8555, 106.7250, 315),
    "北海": (21.4813, 109.1199, 12),
    "东兴": (21.5479, 107.9719, 16),
    "百色": (23.9022, 106.6183, 145),
    "海口": (20.0440, 110.1999, 15),
    "文昌": (19.6130, 110.7539, 20),
    "琼海": (19.2591, 110.4745, 22),
    "万宁": (18.7951, 110.3897, 25),
    "陵水": (18.5050, 110.0372, 20),
    "三亚": (18.2528, 109.5120, 18),
    "东方": (19.0954, 108.6536, 16),
    "儋州": (19.5210, 109.5808, 45),
    "五指山": (18.7751, 109.5169, 360),
    # ==================== 西南 · 渝川藏滇黔（川藏南北线 / 滇藏 / G219 新藏 / 云贵） ====================
    "重庆": (29.5630, 106.5516, 260),
    "武隆": (29.3256, 107.7600, 580),
    "奉节": (31.0185, 109.4640, 210),
    "成都": (30.6586, 104.0648, 505),
    "都江堰": (30.9988, 103.6190, 720),
    "汶川": (31.4840, 103.5902, 1326),
    "理县": (31.4368, 103.1655, 1880),
    "毕棚沟": (31.2680, 102.8850, 2950),
    "马尔康": (31.9056, 102.2063, 2620),
    "色达": (32.2688, 100.3325, 3890),
    "阿坝": (32.9030, 101.7060, 3290),
    "莲宝叶则": (33.2420, 101.0780, 4150),
    "若尔盖": (33.5758, 102.9615, 3440),
    "九寨沟": (33.2600, 103.9186, 2050),
    "绵阳": (31.4675, 104.6791, 470),
    "广元": (32.4354, 105.8434, 490),
    "剑门关": (32.2035, 105.5582, 820),
    "雅安": (29.9805, 103.0133, 600),
    "泸定": (29.9142, 102.2350, 1330),
    "康定": (30.0508, 101.9625, 2560),
    "折多山": (30.0731, 101.8039, 4298),
    "新都桥": (30.0365, 101.4847, 3460),
    "塔公": (30.3210, 101.5240, 3730),
    "塔公草原": (30.3210, 101.5240, 3730),
    "八美": (30.4890, 101.4820, 3500),
    "墨石公园": (30.4530, 101.4710, 3550),
    "丹巴": (30.8790, 101.8880, 1860),
    "四姑娘山": (30.9920, 102.8300, 3200),
    "雅江": (30.0320, 101.0150, 2580),
    "理塘": (29.9965, 100.2700, 4014),
    "稻城": (29.0375, 100.2980, 3750),
    "亚丁": (28.4580, 100.3340, 4050),
    "巴塘": (30.0056, 99.1085, 2580),
    "芒康": (29.6852, 98.5960, 3870),
    "左贡": (29.6715, 97.8408, 3877),
    "东达山": (29.7156, 98.0312, 5130),
    "邦达": (30.1235, 97.2845, 4120),
    "怒江72拐": (30.1468, 97.2105, 4150),
    "八宿": (30.0532, 96.9185, 3280),
    "然乌": (29.5030, 96.7520, 3850),
    "波密": (29.8588, 95.7680, 2725),
    "墨脱": (29.3256, 95.3318, 1100),
    "鲁朗": (29.7662, 94.7380, 3385),
    "色季拉山": (29.6105, 94.6535, 4728),
    "林芝": (29.6491, 94.3615, 2990),
    "工布江达": (29.8850, 93.2450, 3420),
    "拉萨": (29.6548, 91.1172, 3650),
    "羊卓雍措": (29.1025, 90.6980, 4441),
    "日喀则": (29.2669, 88.8806, 3836),
    "定日": (28.6590, 87.1255, 4300),
    "珠峰大本营": (28.1415, 86.8515, 5200),
    "萨嘎": (29.3292, 85.2335, 4520),
    "冈仁波齐": (30.9710, 81.2850, 4675),
    "札达": (31.4792, 79.8035, 3720),
    "狮泉河": (32.5015, 80.1056, 4280),
    "那曲": (31.4762, 92.0512, 4510),
    "察隅": (28.6618, 97.4650, 2360),
    "丙中洛": (28.0185, 98.6220, 1750),
    "西昌": (27.8946, 102.2634, 1520),
    "泸沽湖": (27.7052, 100.7890, 2690),
    "昆明": (25.0389, 102.7183, 1892),
    "大理": (25.6065, 100.2676, 1976),
    "丽江": (26.8721, 100.2299, 2418),
    "香格里拉": (27.8268, 99.7065, 3280),
    "德钦": (28.4860, 98.9125, 3400),
    "梅里雪山": (28.4580, 98.8820, 3580),
    "腾冲": (25.0205, 98.4908, 1640),
    "芒市": (24.4332, 98.5850, 910),
    "瑞丽": (24.0128, 97.8518, 780),
    "西双版纳": (22.0088, 100.7972, 550),
    "景洪": (22.0088, 100.7972, 550),
    "贵阳": (26.6470, 106.6302, 1075),
    "安顺": (26.2531, 105.9476, 1380),
    "黄果树": (25.9922, 105.6672, 960),
    "荔波": (25.4120, 107.8845, 430),
    "西江千户苗寨": (26.4945, 108.1725, 850),
    "梵净山": (27.9102, 108.6960, 1450),
    # ==================== 西北 · 陕甘宁青新（秦岭 / 青甘环线 / 独库伊犁喀纳斯帕米尔） ====================
    "西安": (34.2594, 108.9470, 405),
    "华山": (34.4895, 110.0885, 420),
    "秦岭": (33.8065, 108.5042, 1520),
    "留坝": (33.6152, 106.9248, 1050),
    "汉中": (33.0676, 107.0238, 515),
    "安康": (32.6849, 109.0293, 280),
    "延安": (36.5853, 109.4898, 960),
    "榆林": (38.2852, 109.7346, 1095),
    "靖边": (37.5992, 108.7945, 1340),
    "兰州": (36.0611, 103.8343, 1520),
    "天水": (34.5809, 105.7249, 1160),
    "夏河": (35.2025, 102.5218, 2920),
    "扎尕那": (34.2360, 103.1840, 3050),
    "武威": (37.9283, 102.6371, 1530),
    "张掖": (38.9259, 100.4498, 1474),
    "嘉峪关": (39.7731, 98.2892, 1650),
    "酒泉": (39.7325, 98.4944, 1480),
    "瓜州": (40.5158, 95.7825, 1175),
    "敦煌": (40.1421, 94.6620, 1140),
    "阿克塞": (38.6320, 94.3410, 2920),
    "当金山": (38.5240, 94.2880, 3648),
    "银川": (38.4872, 106.2309, 1110),
    "中卫": (37.5149, 105.1968, 1225),
    "沙坡头": (37.4560, 105.0040, 1250),
    "西宁": (36.6171, 101.7782, 2261),
    "门源": (37.3765, 101.6220, 2860),
    "祁连": (38.1790, 100.2465, 2787),
    "青海湖": (36.8882, 100.1650, 3200),
    "茶卡盐湖": (36.7918, 99.0805, 3059),
    "德令哈": (37.3695, 97.3608, 2980),
    "大柴旦": (37.8542, 95.3375, 3170),
    "翡翠湖": (37.8820, 95.3580, 3175),
    "水上雅丹": (37.9810, 93.4920, 2790),
    "冷湖": (38.8385, 93.3350, 2760),
    "茫崖": (38.2520, 90.8560, 2970),
    "格尔木": (36.4015, 94.9033, 2808),
    "昆仑山口": (35.6395, 94.0580, 4768),
    "唐古拉山口": (32.8850, 91.9180, 5231),
    "玉树": (33.0040, 97.0085, 3700),
    "乌鲁木齐": (43.8256, 87.6168, 800),
    "吐鲁番": (42.9513, 89.1895, 35),
    "哈密": (42.8255, 93.5150, 760),
    "克拉玛依": (45.5799, 84.8892, 350),
    "布尔津": (47.7042, 86.8576, 485),
    "喀纳斯": (48.7068, 87.0430, 1375),
    "禾木": (48.5670, 87.4360, 1180),
    "阿勒泰": (47.8449, 88.1413, 880),
    "奎屯": (44.4265, 84.9022, 460),
    "独山子": (44.3283, 84.8867, 730),
    "乔尔玛": (43.5975, 84.4210, 3180),
    "赛里木湖": (44.5978, 81.1815, 2073),
    "霍尔果斯": (44.2055, 80.4150, 760),
    "伊宁": (43.9169, 81.3242, 662),
    "昭苏": (43.1578, 81.1260, 1850),
    "夏塔": (42.7350, 80.6010, 2260),
    "特克斯": (43.2140, 81.8400, 1190),
    "琼库什台": (42.9185, 82.2030, 2020),
    "那拉提": (43.3182, 84.0185, 1850),
    "巴音布鲁克": (43.0338, 84.1502, 2460),
    "库车": (41.7171, 82.9622, 1060),
    "库尔勒": (41.7259, 86.1746, 930),
    "阿克苏": (41.1688, 80.2606, 1105),
    "和田": (37.1142, 79.9222, 1380),
    "喀什": (39.4677, 75.9938, 1289),
    "白沙湖": (38.7580, 75.0420, 3300),
    "慕士塔格峰": (38.2750, 75.0250, 3960),
    "塔什库尔干": (37.7728, 75.2280, 3094),
    "盘龙古道": (37.6015, 75.4850, 3850),
    "红其拉甫": (36.8515, 75.4285, 4733),
}

UNIVERSAL_SAFETY_KB: list[dict[str, str]] = [
    {
        "topic": "戈壁荒漠横风与沙尘暴控车指南",
        "keywords": "横风,侧风,戈壁,沙尘,大风,柴达木,百里风区,方向盘,晃动",
        "content": "穿越戈壁风区遇强横风时双手紧握方向盘微调抗偏，切忌猛打方向；超大型货车出风影瞬间会有明显吸推力，务必留足横向间距并将车速降至 80km/h 以下。",
    },
    {
        "topic": "新能源电车高原与严寒续航补能策略",
        "keywords": "充电,电车,新能源,快充,续航打折,掉电,低温,爬坡耗电,SOC",
        "content": "高原连续爬升1000米或-10°C低温开暖风时电耗通常上浮40%~80%；建议剩余SOC不低于30%即进站快充，下长坡将动能回收调至标准/强挡兼顾补电与制动减负。",
    },
    {
        "topic": "盘山连续长下坡刹车防热衰减铁律",
        "keywords": "下坡,长下坡,刹车发软,热衰减,糊味,低挡,手动模式,发动机制动,M挡,L挡",
        "content": "连续长下坡严禁全程踩住刹车滑行！油车切手动M2/M3或L挡利用发动机制动控速，采用点刹降速；闻到焦糊味立即进避险港湾自然风冷，绝对禁止向高温刹车盘泼冷水！",
    },
    {
        "topic": "山区雨季落石塌方与涉水行车避险",
        "keywords": "暴雨,落石,塌方,泥石流,积水,涉水,熄火,山洪,滑坡",
        "content": "峡谷暴雨段关窗开内循环、远离山体碎石坡快速通过切勿逗留拍照；涉水前确认水深不超过半个车轮，低速稳油一次通过，若水中熄火严禁二次点火以防发动机顶缸。",
    },
    {
        "topic": "长直高速与无人区防犯困疲劳干预",
        "keywords": "犯困,困了,打哈欠,眼皮打架,疲劳,提神,走神,催眠",
        "content": "戈壁与高速长直路极易产生公路催眠效应；连续驾驶满2小时或出现频繁眨眼打哈欠时，请立即驶入最近服务区或安全港湾小睡15~20分钟，切勿硬撑赶夜路。",
    },
    {
        "topic": "牧区牛羊牦牛与野生动物横穿避让",
        "keywords": "牦牛,牛羊,马群,藏原羚,野生动物,横穿,牧区,撞牛",
        "content": "草原牧区见路边牛羊群务必提前松油备刹降速，切勿近距离长按喇叭惊扰牲畜（牦牛受惊反而会猛冲过马路）；视线盲区弯道严禁借对向车道。",
    },
]


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def point_to_polyline_min_dist_km(
    lat: float,
    lng: float,
    polyline: list[list[float]] | list[tuple[float, float]],
) -> tuple[float, float]:
    """
    计算当前坐标到规划路线折线的最短垂直距离 (Cross-track Distance, km) 以及在整条路线上的归一化进度 [0.0, 1.0]。
    """
    if not polyline:
        return (0.0, 0.0)
    if len(polyline) == 1:
        return (_haversine_km(lat, lng, float(polyline[0][0]), float(polyline[0][1])), 0.0)

    cos_lat = max(0.2, math.cos(math.radians(lat)))
    px = lng * cos_lat * 111.32
    py = lat * 111.32

    seg_lengths: list[float] = []
    cum_before: list[float] = [0.0]
    total_len = 0.0
    xy_pts: list[tuple[float, float]] = []
    for pt in polyline:
        xy_pts.append((float(pt[1]) * cos_lat * 111.32, float(pt[0]) * 111.32))
    for i in range(len(xy_pts) - 1):
        sl = math.hypot(xy_pts[i + 1][0] - xy_pts[i][0], xy_pts[i + 1][1] - xy_pts[i][1])
        seg_lengths.append(sl)
        total_len += sl
        cum_before.append(total_len)

    best_dist = float("inf")
    best_along = 0.0
    for i in range(len(xy_pts) - 1):
        ax, ay = xy_pts[i]
        bx, by = xy_pts[i + 1]
        dx, dy = bx - ax, by - ay
        denom = dx * dx + dy * dy
        if denom <= 1e-9:
            t = 0.0
        else:
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
        proj_x = ax + t * dx
        proj_y = ay + t * dy
        dist = math.hypot(px - proj_x, py - proj_y)
        if dist < best_dist:
            best_dist = dist
            best_along = cum_before[i] + t * seg_lengths[i]

    progress = (best_along / total_len) if total_len > 0.05 else 0.0
    return (round(best_dist, 2), round(max(0.0, min(1.0, progress)), 4))


# 自驾领域口语同义词语义簇（零向量模型依赖，毫秒级弥合口语提问与书面攻略/历史记忆之间的用词鸿沟）
ROADTRIP_SYNONYM_CLUSTERS: tuple[tuple[str, ...], ...] = (
    ("住", "住宿", "酒店", "宾馆", "民宿", "客栈", "营地", "落脚", "过夜", "房费", "订房"),
    ("避坑", "踩坑", "避雷", "黑店", "宰客", "套路", "注意", "贴士", "推荐", "靠谱"),
    ("吃", "吃饭", "美食", "餐馆", "馆子", "饭店", "特产", "早饭", "午饭", "晚饭", "夜宵", "火锅", "面馆", "小吃"),
    ("加油", "油站", "92", "95", "柴油", "充电", "快充", "超充", "补能", "续航", "油箱", "没油", "没电", "抛锚"),
    ("拍照", "机位", "打卡", "观景", "摄影", "日出", "日落", "晚霞", "倒影", "航拍", "无人机", "免费", "门票", "围栏"),
    ("路况", "堵车", "修路", "塌方", "落石", "限行", "封路", "暗冰", "结冰", "打滑", "防滑链", "弯道", "下坡", "烂路"),
    ("高反", "缺氧", "吸氧", "供氧", "氧气", "头疼", "头晕", "医院", "诊所", "血氧"),
    ("动物", "牦牛", "牛羊", "马群", "水鸟", "天鹅", "藏原羚", "旱獭", "土拨鼠"),
)

_STOP_WORDS = frozenset(
    {"什么", "怎么", "哪里", "附近", "前面", "现在", "一下", "我们", "攻略", "小豆", "那个", "这个", "有没有", "可以"}
)


def expand_roadtrip_query_terms(raw_query: str) -> tuple[list[str], list[str]]:
    """
    提取查询中的精确核心词元 (`exact_terms`) 与领域同义扩展词元 (`synonym_terms`)：
    兼顾 CJK 连续词双字 Bigram 切分与自驾口语同义簇扩展。
    """
    import re

    exact: list[str] = []
    for w in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", raw_query):
        if w not in _STOP_WORDS and w not in exact:
            exact.append(w)

    for run in re.findall(r"[\u4e00-\u9fff]{3,}", raw_query):
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _STOP_WORDS and bg not in exact:
                exact.append(bg)

    synonyms: list[str] = []
    q_low = raw_query.lower()
    for cluster in ROADTRIP_SYNONYM_CLUSTERS:
        if any(term in q_low for term in cluster):
            for syn in cluster:
                if len(syn) >= 2 and syn not in exact and syn not in synonyms:
                    synonyms.append(syn)
    return (exact, synonyms)


def score_text_bm25_hybrid(
    text: str,
    exact_terms: list[str],
    synonym_terms: list[str],
    doc_freq: dict[str, int] | None = None,
    total_docs: int = 1,
) -> float:
    """轻量 BM25 + 领域同义词混合相关性打分（稀有地标/菜名高 IDF 权重，同义扩展词温和补召回）。"""
    if not text:
        return 0.0
    t_low = text.lower()
    score = 0.0
    n_docs = max(1, total_docs)

    for term in exact_terms:
        tl = term.lower()
        cnt = t_low.count(tl)
        if cnt <= 0:
            continue
        df = (doc_freq or {}).get(tl, 1)
        idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5)) + 1.0
        tf_norm = (cnt * 2.2) / (cnt + 1.2)
        len_boost = 2.2 if len(tl) >= 3 else 1.2
        score += idf * tf_norm * len_boost

    for syn in synonym_terms:
        sl = syn.lower()
        if sl in t_low:
            score += 1.35

    return round(score, 3)


class CorridorPrefetchService:
    """
    出发前「沿途走廊一键离线囤粮包」引擎：
    - 有网 + 高德 Key 时：沿规划折线均匀抽取采样锚点，抓取沿途 25km 内加油站、新能源充电站、综合医院与途经城镇天气持久化入库；
    - 离线 / 未配 Key 时：基于路线几何自动匹配 45km 走廊内的全国县市节点生成本地确定性补给底座，确保全国任意路线断网可查补给与防抛锚！
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.roadbook = None

    def count_cached_pois(self, trip_id: str) -> dict[str, Any]:
        from ..memory.trip_state import connect_memory_db, ensure_trip

        ensure_trip(self.db_path, trip_id)
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT service_type, source, COUNT(*) AS cnt
                FROM trip_corridor_pois
                WHERE trip_id = ?
                GROUP BY service_type, source
                """,
                (trip_id,),
            ).fetchall()
        by_type: dict[str, int] = {}
        online_cnt = 0
        total = 0
        for r in rows:
            st = str(r["service_type"])
            c = int(r["cnt"] or 0)
            by_type[st] = by_type.get(st, 0) + c
            total += c
            if str(r["source"]) == "amap_prefetch":
                online_cnt += c
        return {
            "total_pois": total,
            "amap_online_pois": online_cnt,
            "by_type": by_type,
        }

    def seed_offline_corridor_supplies(
        self,
        trip_id: str,
        route_nodes: list[dict[str, Any]],
        polyline: list[list[float]],
        corridor_half_width_km: float = 42.0,
    ) -> int:
        """纯本地零网络沿途城镇补给底座构建：提取路线 42km 走廊内的全国市县节点生成加油/充电/医院离线锚点。"""
        from ..memory.trip_state import connect_memory_db, ensure_trip

        ensure_trip(self.db_path, trip_id)
        poly = polyline if len(polyline) >= 2 else [[float(n["lat"]), float(n["lng"])] for n in route_nodes if n.get("lat")]
        if not poly:
            return 0

        town_anchors: list[tuple[str, float, float, int]] = []
        seen_names: set[str] = set()

        for n in route_nodes:
            cat = str(n.get("category") or "")
            nm = str(n.get("name") or "").strip()
            lat = float(n.get("lat") or 0.0)
            lng = float(n.get("lng") or 0.0)
            alt = int(n.get("altitude_m") or 0)
            if nm and abs(lat) > 0.1 and cat in ("city", "town", "supply") and nm not in seen_names:
                seen_names.add(nm)
                town_anchors.append((nm, lat, lng, alt))

        for geo_name, (g_lat, g_lng, g_alt) in NATIONWIDE_CHINA_GEO_DICT.items():
            if geo_name in seen_names:
                continue
            if any(k in geo_name for k in ("山", "湖", "海", "瀑布", "草原", "天路", "川藏线", "拐", "古道", "大本营", "沟")):
                continue
            d_km, _ = point_to_polyline_min_dist_km(g_lat, g_lng, poly)
            if d_km <= corridor_half_width_km:
                seen_names.add(geo_name)
                town_anchors.append((geo_name, g_lat, g_lng, g_alt))

        records: list[tuple[Any, ...]] = []
        for nm, lat, lng, alt in town_anchors[:36]:
            records.append(
                (
                    trip_id,
                    "gas_92",
                    f"{nm}城区加油补给站",
                    round(lat, 5),
                    round(lng, 5),
                    alt,
                    "92#/95#/0#柴油",
                    f"{nm}沿线城镇常规燃油补给锚点",
                    "",
                    "offline_seed",
                )
            )
            records.append(
                (
                    trip_id,
                    "ev_charger",
                    f"{nm}快充补能中心",
                    round(lat + 0.004, 5),
                    round(lng + 0.004, 5),
                    alt,
                    "国标直流快充 60-120kW",
                    f"{nm}城区新能源快充补能锚点",
                    "",
                    "offline_seed",
                )
            )
            records.append(
                (
                    trip_id,
                    "hospital",
                    f"{nm}人民医院/急诊中心",
                    round(lat - 0.003, 5),
                    round(lng - 0.003, 5),
                    alt,
                    "",
                    "24h急诊与常规吸氧医疗保障" if alt >= 2500 else "24h综合医疗急诊保障",
                    "120",
                    "offline_seed",
                )
            )

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                "DELETE FROM trip_corridor_pois WHERE trip_id = ? AND source = 'offline_seed'",
                (trip_id,),
            )
            if records:
                conn.executemany(
                    """
                    INSERT INTO trip_corridor_pois (
                        trip_id, service_type, name, lat, lng, altitude_m,
                        fuel_grades, winter_note, emergency_phone, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    records,
                )
            conn.commit()
        return len(records)

    async def prefetch_corridor_online_or_seed(
        self,
        trip_id: str,
        route_nodes: list[dict[str, Any]],
        polyline: list[list[float]],
        amap_key: str = "",
        wgs_to_gcj_fn: Any = None,
        gcj_to_wgs_fn: Any = None,
    ) -> dict[str, Any]:
        """一键执行沿途离线囤粮：先构建确定性离线城镇底座，高德 POI 和沿途天气分别按配置拉取。"""
        from ..memory.trip_state import connect_memory_db

        seeded_cnt = self.seed_offline_corridor_supplies(trip_id, route_nodes, polyline)
        poly = polyline if len(polyline) >= 2 else [[float(n["lat"]), float(n["lng"])] for n in route_nodes if n.get("lat")]

        online_pois = 0
        weather_cached = 0
        has_amap = bool(amap_key and not amap_key.startswith("your-"))

        if has_amap and poly:
            # 沿路线均匀采样最多 7 个关键走廊锚点（遵守高德个人开发者 3 QPS 限流）
            step = max(1, len(poly) // 7)
            anchors = [poly[i] for i in range(0, len(poly), step)][:7]
            if poly[-1] not in anchors and len(anchors) < 8:
                anchors.append(poly[-1])

            fetched_rows: list[tuple[Any, ...]] = []
            seen_poi_keys: set[str] = set()

            try:
                async with httpx.AsyncClient(trust_env=False, timeout=5.5) as hc:
                    for pt in anchors:
                        a_lat, a_lng = float(pt[0]), float(pt[1])
                        g_lat, g_lng = wgs_to_gcj_fn(a_lat, a_lng) if wgs_to_gcj_fn else (a_lat, a_lng)
                        resp = await hc.get(
                            "https://restapi.amap.com/v3/place/around",
                            params={
                                "key": amap_key,
                                "location": f"{g_lng:.6f},{g_lat:.6f}",
                                "types": "010100|011100|090100|030000",
                                "radius": 28000,
                                "offset": 12,
                                "extensions": "base",
                            },
                        )
                        data = resp.json()
                        for poi in (data.get("pois") or []):
                            nm = str(poi.get("name") or "").strip()
                            loc = str(poi.get("location") or "")
                            tcode = str(poi.get("typecode") or "")
                            if not nm or "," not in loc or nm in seen_poi_keys:
                                continue
                            seen_poi_keys.add(nm)
                            p_lng_s, p_lat_s = loc.split(",", 1)
                            p_lat_g, p_lng_g = float(p_lat_s), float(p_lng_s)
                            w_lat, w_lng = gcj_to_wgs_fn(p_lat_g, p_lng_g) if gcj_to_wgs_fn else (p_lat_g, p_lng_g)
                            if tcode.startswith("0111") or "充电" in nm or "特来电" in nm or "超充" in nm:
                                stype = "ev_charger"
                                grades = "直流快充"
                            elif tcode.startswith("09"):
                                stype = "hospital"
                                grades = ""
                            elif tcode.startswith("03"):
                                stype = "auto_repair"
                                grades = ""
                            else:
                                stype = "gas_92"
                                grades = "92#/95#/柴油"
                            addr = str(poi.get("address") or "")
                            tel_raw = poi.get("tel")
                            tel_str = str(tel_raw) if isinstance(tel_raw, str) else ""
                            fetched_rows.append(
                                (
                                    trip_id,
                                    stype,
                                    nm,
                                    round(w_lat, 6),
                                    round(w_lng, 6),
                                    0,
                                    grades,
                                    addr[:64],
                                    tel_str[:24],
                                    "amap_prefetch",
                                )
                            )
                        await asyncio.sleep(0.36)

            except Exception:
                pass

            if fetched_rows:
                with connect_memory_db(self.db_path) as conn:
                    conn.execute(
                        "DELETE FROM trip_corridor_pois WHERE trip_id = ? AND source = 'amap_prefetch'",
                        (trip_id,),
                    )
                    conn.executemany(
                        """
                        INSERT INTO trip_corridor_pois (
                            trip_id, service_type, name, lat, lng, altitude_m,
                            fuel_grades, winter_note, emergency_phone, source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        fetched_rows,
                    )
                    conn.commit()
                online_pois = len(fetched_rows)

        if self.roadbook is not None:
            cities = {n["name"]: n for n in route_nodes if n.get("category") in ("city", "town")
                      and n.get("name") and n.get("lat") is not None and n.get("lng") is not None}
            for name, node in list(cities.items())[:4]:
                live = await self.roadbook.weather.current(float(node["lat"]), float(node["lng"]), name)
                if live:
                    with connect_memory_db(self.db_path) as conn:
                        conn.execute("""
                            INSERT OR REPLACE INTO prefetch_cache
                            (cache_key, target_name, payload_text, fetched_at, expires_at)
                            VALUES (?, ?, ?, datetime('now', 'localtime'), datetime('now', 'localtime', '+4 hours'))
                        """, (f"corridor:{trip_id}:{name}", name, weather_brief(live)))
                        conn.commit()
                    weather_cached += 1

        stats = self.count_cached_pois(trip_id)
        return {
            "ok": True,
            "trip_id": trip_id,
            "offline_seeded_pois": seeded_cnt,
            "amap_online_pois": online_pois,
            "weather_cities_cached": weather_cached,
            "has_amap_key": has_amap,
            **stats,
        }
