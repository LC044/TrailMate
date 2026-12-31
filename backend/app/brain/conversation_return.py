"""Trip-local conversation planning. Only approved subject names leave the selector."""
import asyncio
from collections import deque
import re
import time

from ..memory import connect_memory_db
from .presence import RISK
from .conversation import voice_cue

# Store only an explicit relationship and a bounded feeling, never names or raw quotes.
RELATIVE = re.compile(r"我(爸爸?|妈妈?|爷爷|奶奶|外公|外婆|姐姐|哥哥|朋友|女朋友|男朋友|爱人|孩子)(?!们)")
FEELING = re.compile("最爱听|最喜欢|很喜欢|特别喜欢|喜欢|很开心|开心|怀念|想念")

# A cue, a possible follow-up and a short observation suitable for steady cruise.
SUBJECTS = {
    "吃喝": ("藏餐|面馆|小吃|当地菜|美食|早餐|火锅|烧烤|咖啡|奶茶|酥油茶",
           "你旅行时会为了吃一顿喜欢的专门绕路吗？", "一趟旅行，有时就记住了一顿饭。"),
    "音乐": ("音乐|老歌|歌单|民谣|摇滚|演唱会", "这趟旅行要选一首主题曲，你会选哪首？", "有些歌，听着听着就跟一个地方连在一起了。"),
    "旅途摄影": ("拍照|摄影|照片|相机|明信片|胶卷", "今天的照片里，你最想洗出来的是哪张？", "照片里那些没摆好姿势的瞬间，往往最有意思。"),
    "旅行": ("第一次自驾|第一次旅行|上次旅行|老家|故乡|背包旅行|毕业旅行", "那时候最让你难忘的是什么？", "出门一趟，总会带回几个新故事。"),
    "风景": ("日出|日落|晚霞|云海|彩虹|湖泊|草原|海边|森林|星空|沙漠|瀑布|大海|山谷",
           "这样的风景，你更想拍下来，还是静静待一会儿？", "有些风景，过了好久才想起当时的颜色。"),
    "动物": ("牦牛|羊群|海鸥|小鹿|土拨鼠|小熊猫", "旅行路上遇到的小动物，哪次最有趣？", "旅行相册里偶尔闯进一只小动物，特别有意思。"),
    "人文": ("古城|古镇|博物馆|寺庙|古街|老街|集市|夜市", "你逛一个陌生地方，最喜欢从哪里开始？", "我喜欢老街上那些手写的小招牌。"),
}
SKIP = re.compile("不想|没想|不要|不喜欢|没去|别|忘掉|删除|提醒|帮我|打开|拍一|拍张|导航|设置|如果|假如|安静|密码|住址|电话|[0-9]{5}|[？?]|吗$")


class ConversationReturn:
    def __init__(self, buddy):
        self.buddy = buddy
        self.recent = deque(maxlen=12)
        self.prepared = []
        self.draft = None
        self.version = 0
        self.next_check = 0
        self.model_after = 0
        self.agent_enabled = False
        self.details = {}

    def clear(self):
        self.draft = None
        self.next_check = 0
        self.details.clear()
        self.recent.clear()
        self.prepared.clear()
        self.version += 1

    def observe(self, text, day, now):
        if re.search("别|忘掉|不要|不喜欢|不想|重置|换个话题|说完了|聊完了", text):
            self.clear()
            with connect_memory_db(self.buddy.db, nonblocking=True) as conn:
                conn.execute("DELETE FROM companion_notes WHERE trip_id=? AND kind='conversation_subject' "
                             "AND instr(?,tag)>0", (self.buddy.trip, text))
            return
        if (SKIP.search(text) or RISK.search(text) or len(text) < 5
                or voice_cue(text) == "倾听" or not self.buddy.rapport.permits(text)):
            return
        if re.search("去世|过世|不在了|难过|想家|隐私|保密", text):
            return
        for topic, (pattern, _, _) in SUBJECTS.items():
            hit = re.search(pattern, text)
            if hit and self.buddy.rapport.allows(hit[0]) and self.buddy.topic_scores.get(topic, 0) > -2:
                self.version += 1
                self.prepared.clear()
                self.next_check = 0
                unfinished = bool(re.search("下次再|回头再|待会再|等会再|一会儿再|还没说完", text))
                self.recent.append((day, hit[0], topic, now, unfinished))
                clause = next(s for s in re.split("[，。！？；,]", text) if hit[0] in s)
                people = RELATIVE.findall(clause)
                feeling = FEELING.search(clause)
                # Bind a person only when the feeling directly follows that person.
                person = people[0] if len(people) == 1 and re.search(
                    "我" + people[0] + r"(?:以前|小时候|一直|也|特别|很)*(?:最爱听|最喜欢|喜欢)", clause
                ) else ""
                detail = (person, feeling[0] if feeling and "不" not in clause else "")
                self.details[hit[0]] = detail
                self.buddy.save(day, "conversation_subject", hit[0], "|".join((topic, *detail)), nonblocking=True)
                break

    def collect(self, day, now, context):
        options = []
        with connect_memory_db(self.buddy.db) as conn:
            if self.agent_enabled:
                wall = int(time.time()*1000)
                rows = conn.execute("""SELECT word,subject,section,agent_topics.expires_at FROM agent_topics
                    JOIN agent_evidence USING(evidence_id) WHERE agent_topics.trip_id=? AND day=?
                    AND revoked_at IS NULL AND heard_at IS NULL AND agent_topics.expires_at>?
                    ORDER BY agent_topics.expires_at DESC LIMIT 3""",(self.buddy.trip,day,wall)).fetchall()
                for word,subject,section,end in rows:
                    if (subject in SUBJECTS and re.fullmatch(SUBJECTS[subject][0],word)
                            and section and section in context):
                        options.append((day,word,subject,now+(end-wall)/1000,False,context))
            history = conn.execute(
                "SELECT day,tag,body FROM companion_notes WHERE trip_id=? AND kind='conversation_subject' "
                "AND day BETWEEN ? AND ? ORDER BY id DESC LIMIT 48",
                (self.buddy.trip, max(1, day - 7), day - 1)
            ).fetchall()
            used = {r[0] for r in conn.execute(
                "SELECT tag FROM companion_notes WHERE trip_id=? AND kind='conversation_used'", (self.buddy.trip,)
            )}
        for d, word, topic, timestamp, pending in reversed(self.recent.copy()):
            if d == day and 0 <= now - timestamp < 2700 and word not in used:
                options.append((day, word, topic, timestamp + 2700, pending, ""))
        for _, word, body in history:
            topic, _, detail = body.partition("|")
            if word in context and word not in used and topic in SUBJECTS and re.fullmatch(SUBJECTS[topic][0], word):
                options.append((day, word, topic, now + 900, False, context, detail))
        unique = {}
        for row in options:
            unique.setdefault(row[1], row)
        options = list(unique.values())
        options.sort(key=lambda row: (row[4], self.buddy.topic_scores.get(row[2], 0)), reverse=True)
        return options[:4]

    @staticmethod
    def context(bb):
        if bb.gps_unavailable or bb.off_route:
            return ""
        return bb.current_section + " " + str((bb.nearest_milestone or {}).get("name", ""))

    async def prepare(self, bb, now, rank=None):
        if now < self.next_check or now < self.buddy.rest_until:
            return
        self.next_check = now + 120
        version = self.version
        rows = await asyncio.to_thread(self.collect, bb.trip_day, now, self.context(bb))
        if version != self.version:
            return
        if self.prepared:
            preferred = self.prepared[0][1]
            rows.sort(key=lambda row: (row[4], row[1] == preferred), reverse=True)
        draft = self.draft
        if rows and not rows[0][4] and rank and now >= self.model_after:
            self.model_after = now + 900
            subjects = "、".join(f"{i+1}.{r[1]}" for i, r in enumerate(rows))
            prompt = (
                f"可选名词：{subjects}。选其中一个名词，以该名词开头，像朋友接着上次的话随口说个具体细节，不编造见闻或经历，不写比喻和鸡汤，"
                "只写八至二十个汉字，不用人称代词，不提问，不给建议。"
                "只输出一行，格式为编号|名词和感想。"
            )
            try:
                raw, _ = await rank(prompt, temperature=0, max_tokens=60, local_only=True)
            except (TimeoutError, OSError):
                raw = ""
            index, _, line = raw.strip().partition("|")
            if index.strip() in [str(i + 1) for i in range(len(rows))]:
                rows.insert(0, rows.pop(int(index.strip()) - 1))
                word = rows[0][1]
                line = line.strip(" 。").replace(" ", "")
                line = line.replace(word + "|", word + "，", 1)
                if (line.startswith(word) and re.fullmatch("[一-鿿，]{8,22}", line) and not RISK.search(line)
                        and not re.search("看|刚|昨天|今天|之前|上次|我们|咱|你|我|车|路|开|停|走|前方|窗|转|变道|并线|加油|刹|油门|方向|危险|安全|速|注意|驾驶|请|快|别|要|吗|呢|吧|应该|必须|提醒|指令|操作", line)):
                    draft = (word, line + "。")
        if version == self.version:
            for row in rows:
                if len(row) == 7 and row[1] not in self.details:
                    person, _, feeling = row[6].partition("|")
                    self.details[row[1]] = (
                        person if RELATIVE.fullmatch("我" + person) else "",
                        feeling if FEELING.fullmatch(feeling) else "",
                    )
            self.prepared = [row[:6] for row in rows]
            self.draft = draft

    def pick(self, bb, now, ask, *, unfinished_only=False):
        for day, word, topic, end, pending, context in self.prepared:
            if unfinished_only and not pending:
                continue
            if (day != bb.trip_day or now >= end or context and context != self.context(bb)
                    or self.buddy.topic_scores.get(topic, 0) <= -2 or not self.buddy.rapport.allows(word)
                    or self.buddy.get(day, "conversation_used", word)):
                continue
            _, invitation, aside = SUBJECTS[topic]
            if pending and not ask:
                continue
            intro = f"之前你提过{word}，" if context or end - now < 1800 else f"刚才你提到{word}，"
            if pending:
                line = intro + "那个故事后来怎么样了？"
            elif ask:
                line = intro + invitation
            else:
                line = f"说起{word}，" + aside
            if self.draft and self.draft[0] == word and self.buddy.rapport.allows(self.draft[1]):
                aside = self.draft[1]
                if not ask:
                    line = aside
            person, feeling = self.details.get(word, ("", ""))
            if person and feeling:
                if not self.buddy.rapport.permits(person):
                    continue
                aside = f"说到{word}，我想起你提过你{person}。"
                line = f"说起{word}，你和你{person}有什么特别的回忆吗？" if ask else aside
                if ask and word in ("老歌", "民谣", "摇滚", "音乐"):
                    line = f"你说你{person}喜欢听{word}，你们以前常一起听吗？"
            elif feeling in ("开心", "很开心", "怀念", "想念") and ask:
                line = intro + f"说到{feeling}，你最先想起的是哪一刻？"
            if self.buddy.rapport.permits(line) and self.buddy.rapport.permits(aside):
                return topic, word, line, aside

    def heard(self, day, word):
        self.buddy.save(day, "conversation_used", word, "1")
        if self.agent_enabled:
            with connect_memory_db(self.buddy.db, nonblocking=True) as conn:
                conn.execute("""UPDATE agent_topics SET heard_at=? WHERE trip_id=? AND day=? AND word=?
                    AND heard_at IS NULL""",(int(time.time()*1000),self.buddy.trip,day,word))
        self.version += 1
        self.prepared = [row for row in self.prepared if row[1] != word]
        self.recent = deque((row for row in self.recent if row[1] != word), maxlen=12)
