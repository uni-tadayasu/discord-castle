from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bakufu import clans, roles
from bakufu.db import Database, GameError


class ClanTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "clans.sqlite3"
        self.db = Database(self.path)
        self.db.initialize(1024)
        roles.install(self.db)

    def test_names_and_readings_map_to_same_han(self):
        for han in clans.CATALOG.values():
            for name in (han.name, han.kana, *han.aliases):
                with self.subTest(name=name):
                    self.assertEqual(clans.get_han(name), han)
        self.assertEqual(clans.get_han("ｵﾜﾘ").name, "尾張藩")
        self.assertIn(clans.get_han("大垣"), clans.matching_han("オオガ"))
        self.assertEqual([han.name for han in clans.matching_han("沖縄")], ["琉球藩"])
        with self.assertRaises(GameError):
            clans.get_han("")

    def test_cannot_overwrite_enrollment_with_join_or_invalid_transfer(self):
        clans.enroll(self.db, 81, "紀伊藩", now=1000)
        with self.assertRaises(GameError):
            clans.enroll(self.db, 81, "加納藩", now=2000)
        with self.assertRaises(GameError):
            clans.transfer(self.db, 81, "架空の藩", now=1000 + clans.TRANSFER_INTERVAL)
        self.assertEqual(tuple(clans.enrollment(self.db, 81)), ("紀州藩", 1000))
        with self.assertRaises(GameError):
            clans.transfer(self.db, 82, "加賀", now=2000)

    def test_transfer_at_seven_days_updates_existing_row_and_persists(self):
        first = 8000
        unlock = first + clans.TRANSFER_INTERVAL
        clans.enroll(self.db, 81, "土佐", now=first)
        with self.assertRaises(GameError):
            clans.transfer(self.db, 81, "薩摩藩", now=unlock - 1)
        self.assertEqual(clans.transfer(self.db, 81, "薩摩", now=unlock)[0], "土佐藩")
        reopened = Database(self.path)
        reopened.initialize(1024)
        self.assertEqual(tuple(clans.enrollment(reopened, 81)), ("薩摩藩", unlock))
        with self.assertRaises(GameError):
            clans.transfer(reopened, 81, "土佐", now=unlock + 60)
        self.assertEqual(clans.roster(reopened, "土佐")[1], 0)
        self.assertEqual(clans.roster(reopened, "薩摩")[1], 1)

    def test_roster_paginates_and_orders_tied_entries(self):
        for user_id in reversed(range(1, clans.ROSTER_PAGE_SIZE + 2)):
            clans.enroll(self.db, user_id, "水戸", now=0)
        clans.enroll(self.db, 99, "会津", now=0)
        _, total, pages, rows = clans.roster(self.db, "水戸", page=2)
        self.assertEqual(total, clans.ROSTER_PAGE_SIZE + 1)
        self.assertEqual(pages, 2)
        self.assertEqual([row["user_id"] for row in rows], [total])
        with self.assertRaises(GameError):
            clans.roster(self.db, "水戸", page=3)
