import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from bakufu import council
from bakufu.db import Database, GameError


class CouncilTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "bakufu.sqlite3"
        self.db = Database(self.path)
        self.db.initialize(123)
        council.install(self.db)
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO players(user_id, han, joined_at) VALUES (?, ?, 1)",
                ((10, "水戸藩"), (20, "尾張藩"), (30, "紀州藩")),
            )
        clock = patch("bakufu.council.time.time", return_value=1_000_000)
        self.now = clock.start()
        self.addCleanup(clock.stop)

    def test_deadline_vote_switch_and_decision_persist(self):
        number = council.submit(self.db, 10, "備蓄計画", "城に米を備えたい。")
        council.vote(self.db, 10, number, "for")
        council.vote(self.db, 20, number, "against")
        council.vote(self.db, 20, number, "for")
        with self.assertRaises(GameError):
            council.decide(self.db, 1, 1, number, "adopted", "賛成多数")
        self.now.return_value += council.VOTING_SECONDS
        with self.assertRaises(GameError):
            council.vote(self.db, 30, number, "against")
        with self.assertRaises(GameError):
            council.decide(self.db, 10, 1, number, "adopted", "賛成多数")
        council.decide(self.db, 1, 1, number, "adopted", "賛成多数")
        with self.assertRaises(GameError):
            council.decide(self.db, 1, 1, number, "rejected", "変更")
        row = council.detail(Database(self.path), number)
        self.assertEqual((row["state"], row["reason"], row["resolved_by"]), ("adopted", "賛成多数", 1))
        self.assertEqual((row["votes_for"], row["votes_against"]), (2, 0))

    def test_only_author_can_withdraw_and_new_submission_possible(self):
        with self.assertRaises(GameError):
            council.submit(self.db, 99, "藩未所属", "本文")
        with self.assertRaises(GameError):
            council.submit(self.db, 10, "   ", "本文")
        number = council.submit(self.db, 10, "議案", "本文")
        with self.assertRaises(GameError):
            council.vote(self.db, 99, number, "for")
        with self.assertRaises(GameError):
            council.withdraw(self.db, 20, number)
        council.withdraw(self.db, 10, number)
        with self.assertRaises(GameError):
            council.vote(self.db, 10, number, "for")
        new_number = council.submit(self.db, 10, "第二案", "本文")
        self.assertGreater(new_number, number)
        self.now.return_value += council.VOTING_SECONDS
        rows, more, _ = council.list_petitions(self.db, "awaiting", 1)
        self.assertEqual(([p["id"] for p in rows], more), ([new_number], False))
        with self.assertRaises(GameError):
            council.withdraw(self.db, 10, new_number)

    def test_concurrent_submissions_by_one_player_create_one_petition(self):
        def attempt(title):
            try:
                return council.submit(self.db, 10, title, "本文")
            except GameError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(attempt, ("議案一", "議案二")))
        self.assertEqual(sum(number is not None for number in ids), 1)
        rows, _, _ = council.list_petitions(self.db, "voting", 1)
        self.assertEqual(len(rows), 1)

    def test_pages_return_unique_entries(self):
        for i in range(council.PAGE_SIZE + 2):
            council.submit(self.db, 10, f"議案{i}", "本文")
            self.now.return_value += council.VOTING_SECONDS
        first, more, _ = council.list_petitions(self.db, "awaiting", 1)
        second, remaining, _ = council.list_petitions(self.db, "awaiting", 2)
        self.assertTrue(more)
        self.assertFalse(remaining)
        ids = [row["id"] for row in first + second]
        self.assertEqual(ids, list(range(council.PAGE_SIZE + 2, 0, -1)))
