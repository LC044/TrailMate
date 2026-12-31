"""Local P2 selection. Eligibility and safety remain outside the scoring function."""
from collections import deque

# label, scene relevance / 25, shared history / 20, urgency / 10
PROFILES = {
    "personal_thought": ("随想", 11, 14, 0),
    "drive_note": ("行驶变化", 24, 8, 8),
    "agent_result": ("委托进度", 16, 16, 5),
    "conversation_return": ("接着聊", 18, 17, 5),
    "morning_departure_brief": ("启程", 18, 2, 8),
    "scout_periodic_discovery": ("窗外发现", 25, 5, 10),
    "scout_tunnel_exit": ("出隧道", 25, 6, 10),
    "geofence_p2_scenic": ("沿途地标", 24, 3, 9),
    "cognition_offer": ("惦记的事", 22, 18, 8),
    "mealtime_town_prompt": ("沿途饭点", 20, 0, 6),
    "sunset_golden_hour": ("日落时分", 21, 0, 8),
    "travel_story": ("共同经历", 13, 17, 3),
    "travel_wish": ("旅途心愿", 10, 8, 2),
    "silence_p2_icebreak": ("随口聊聊", 6, 4, 0),
    "cruise_aside": ("巡航短句", 16, 4, 1),
}
SCENES = ("scout_periodic_discovery", "scout_tunnel_exit")
CRUISE = (
    "这段路的节奏，倒像一首慢歌。",
    "行李里最不占地方的，是一路攒下的故事。",
    "公路电影里，我最喜欢这种没台词的长镜头。",
    "忽然觉得，车窗也是一张很长的明信片。",
    "我给这段旅程起了个名字，叫慢慢抵达。",
    "有些路，光是一起走过就值得记一笔。",
)


class Initiative:
    def __init__(self):
        self.events = deque(maxlen=256)
        self.pause_until = 0
        self.pause_reason = ""
        self.history = deque(maxlen=8)
        self.ranking = []
        self.last = {}
        self.response = None
        self.visual = None
        self.interrupts = deque(maxlen=2)
        self.turns = deque(maxlen=8)
        self.airtime = deque(maxlen=32)
        self.last_question = 0
        self.last_exchange = 0
        self.reserved_until = 0

    def pause(self, now, duration, reason):
        if now + duration >= self.pause_until:
            self.pause_until, self.pause_reason = now + duration, reason
            self.visual = None
            self.note(reason)

    def user(self, text, now, replying):
        if not text:
            return
        if replying:
            self.events.append((now, "reply", "回应"))
        if replying and text.strip("。！ ，") in ("嗯", "哦", "好", "行", "知道了"):
            self.reserved_until = now + 900
            self.pause(now, 300, "简短回应，留点安静")
        elif len(text) >= 5:
            self.turns.append(now)
            if replying:
                self.last_exchange = now
                self.reserved_until = 0

    def pace(self, now):
        if now < self.reserved_until:
            return 1.5
        if sum(0 <= now - t < 1200 for t in self.turns) >= 3:
            return 0.85
        return 1

    def seconds(self, now):
        return sum(duration for t, duration in self.airtime if 0 <= now - t < 600)

    def note(self, message):
        if not self.history or self.history[0] != message:
            self.history.appendleft(message)

    def choose(self, candidates, buddy, now, silence):
        ranked = []
        for c in candidates:
            label, scene, memory, urgency = PROFILES[c.trigger_type]
            topic = c.topic or label
            weight = buddy.topic_scores.get(topic, 0) if buddy else 0
            fresh = min(15, max(0, (now - self.last.get(topic, now - 1800)) / 120))
            need = min(10, max(0, silence * 0.8))
            score = round(scene + memory + urgency + 10 + 3 * weight + fresh + need)
            if c.trigger_type in SCENES:
                score += 10
            if weight <= -2 or (fresh < 2 and c.trigger_type != "cognition_offer"):
                score = 0
            ranked.append((score, label, c))
        ranked.sort(key=lambda row: -row[0])
        if ranked:
            self.ranking = [{"label": label, "score": score} for score, label, _ in ranked]
        if ranked and ranked[0][0] >= 38:
            return ranked[0][2]
        self.note("暂无合适话题" if not ranked else "话题重复或兴趣偏低")
        return None

    def heard(self, candidate, now):
        label = PROFILES[candidate.trigger_type][0]
        topic = candidate.topic or label
        self.last[topic] = now
        self.response = (topic, now)
        self.events.append((now, "heard", label))
        self.note("已播出 · " + label)
