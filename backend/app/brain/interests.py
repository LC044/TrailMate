"""Only bounded, opt-in topic scores can cross trips. No locations, utterances or health data."""

import sqlite3

from ..memory import connect_memory_db

TOPICS = ("snow", "meal", "daylight")


class Interests:
    def __init__(self, store):
        self.store = store
        self.weights = {}
        if store:
            try:
                with connect_memory_db(store.db) as conn:
                    self.weights = dict(conn.execute("SELECT topic,weight FROM topic_feedback"))
            except sqlite3.Error:
                pass

    def enable(self, enabled):
        try:
            with connect_memory_db(self.store.db, nonblocking=True) as conn:
                if enabled:
                    conn.executemany(
                        "INSERT OR IGNORE INTO topic_feedback(topic) VALUES (?)", [(t,) for t in TOPICS]
                    )
                else:
                    conn.execute("DELETE FROM topic_feedback")
                weights = dict(conn.execute("SELECT topic,weight FROM topic_feedback"))
            self.weights = weights
            return True
        except sqlite3.Error:
            return False

    def adjust(self, topic, change):
        if topic not in self.weights:
            return
        try:
            with connect_memory_db(self.store.db, nonblocking=True) as conn:
                conn.execute(
                    "UPDATE topic_feedback SET weight=max(-3,min(3,weight+?)) WHERE topic=?", (change, topic)
                )
                weights = dict(conn.execute("SELECT topic,weight FROM topic_feedback"))
            self.weights = weights
        except sqlite3.Error:
            pass
