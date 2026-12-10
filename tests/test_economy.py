import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bakufu import economy as game
from bakufu.db import Database, GameError


class EconomyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "bakufu.sqlite"
        self.db = Database(self.path)
        self.db.initialize(123)
        game.install(self.db)
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO players(user_id, han, joined_at) VALUES (?, ?, ?)",
                [(101, "加賀藩", 0), (102, "加賀藩", 0), (103, "仙台藩", 0)],
            )

    def test_stipend_renews_at_jst_midnight(self):
        instant = 15 * 3600  # Epoch day 0 at 15:00 UTC is day 1 at 00:00 JST.
        self.assertEqual(game.collect_stipend(self.db, 101, 11, at=instant - 2), 120)
        with self.assertRaises(GameError):
            game.collect_stipend(self.db, 101, 12, at=instant - 1)
        self.assertEqual(game.collect_stipend(self.db, 101, 13, at=instant), 120)
        self.assertEqual(game.wallet(self.db, 101, at=instant)["coins"], 240)
        self.assertFalse(game.wallet(self.db, 101, at=instant)["stipend_ready"])

    def test_single_payout_under_competing_duties(self):
        def competing(interaction):
            try:
                return game.serve(self.db, 101, "新田開発", interaction, at=3000)
            except GameError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(competing, (10, 11)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(game.wallet(self.db, 101)["coins"], 80)
        self.assertEqual(game.domain_book(self.db, 101), ("加賀藩", 2, (10, 40, 0)))
        self.assertEqual(game.castle_book(self.db)[0], 10)
        self.assertEqual(game.serve(self.db, 101, "街道整備", 12, at=3000 + game.COOLDOWN).pay, 93)

    def test_donation_and_replayed_interaction_do_not_overdraw(self):
        game.collect_stipend(self.db, 101, 10)
        game.donate(self.db, 101, "所属藩", 90, 11)
        with self.assertRaises(GameError):
            game.donate(self.db, 101, "所属藩", 10, 11)
        with self.assertRaises(GameError):
            game.donate(self.db, 101, "ディスコード城", 31, 12)
        self.assertEqual(game.wallet(self.db, 101)["coins"], 30)
        self.assertEqual(game.wallet(self.db, 101)["contributions"], 90)
        self.assertEqual(game.domain_book(self.db, 101)[2], (90, 0, 0))
        self.assertEqual(game.castle_book(self.db)[0], 0)

    def test_local_improvement_benefits_only_its_members(self):
        for uid in (101, 102):
            game.collect_stipend(self.db, uid, uid)
            game.donate(self.db, uid, "所属藩", 75, uid + 1000)
        level, cost = game.upgrade(self.db, 102, 101, game.HAN_FACILITY, 50)
        self.assertEqual((level, cost), (1, 150))
        self.assertEqual(game.domain_book(self.db, 102)[2], (0, 0, 1))
        with self.assertRaises(GameError):
            game.upgrade(self.db, 103, 101, game.HAN_FACILITY, 51)
        self.assertEqual(game.serve(self.db, 101, "新田開発", 52).rice, 45)
        self.assertEqual(game.serve(self.db, 103, "新田開発", 53).rice, 40)
        self.assertEqual(game.leaderboard(self.db, "藩の石高"), [("加賀藩", 45), ("仙台藩", 40)])

    def test_central_improvement_checks_owner_and_survives_reopen(self):
        for uid in (101, 102, 103):
            game.collect_stipend(self.db, uid, uid, at=3600)
            game.donate(self.db, uid, "ディスコード城", 120, uid + 1000, at=3601)
        with self.assertRaises(GameError):
            game.upgrade(self.db, 102, 101, "勘定所", 10, at=3602)
        self.assertEqual(game.upgrade(self.db, 101, 101, "勘定所", 11, at=3602), (1, 350))
        reopened = Database(self.path)
        reopened.initialize(123)
        game.install(reopened)
        self.assertEqual(game.castle_book(reopened)[0], 10)
        self.assertEqual(game.collect_stipend(reopened, 102, 12, at=86400), 130)
        result = game.serve(reopened, 103, "商いの取締り", 13, at=86400)
        self.assertEqual((result.pay, result.han_tax, result.castle_tax), (109, 13, 13))
        self.assertEqual(game.leaderboard(reopened, "個人の寄進"), [(101, 120), (102, 120), (103, 120)])

    def test_membership_and_input_validation(self):
        for op in (
            lambda: game.wallet(self.db, 405),
            lambda: game.serve(self.db, 405, "新田開発", 20),
            lambda: game.collect_stipend(self.db, 405, 21),
            lambda: game.donate(self.db, 101, "所属藩", 0, 22),
            lambda: game.donate(self.db, 101, "架空の藩", 2, 23),
        ):
            with self.subTest(op=op), self.assertRaises(GameError):
                op()
        self.assertEqual(game.castle_book(self.db)[0], 0)

    def test_edicts_apply_prospectively_with_fixed_domain_share(self):
        self.assertEqual(game.current_edict(self.db).tax_rate, 10)
        before = game.serve(self.db, 101, "街道整備", 1, at=10)
        self.assertEqual((before.pay, before.han_tax, before.castle_tax), (93, 11, 11))
        game.issue_edict(self.db, 101, 101, 30, "城下の再建", 2, at=20)
        maximum = game.serve(self.db, 102, "街道整備", 3, at=30)
        self.assertEqual((maximum.pay, maximum.han_tax, maximum.castle_tax), (70, 11, 34))
        latest = game.issue_edict(self.db, 101, 101, 0, "藩士の暮らしを支援", 4, at=40)
        reopened = Database(self.path)
        game.install(reopened)
        self.assertEqual(game.current_edict(reopened), latest)
        self.assertEqual((latest.reason, latest.issuer, latest.issued_at), ("藩士の暮らしを支援", 101, 40))
        minimum = game.serve(reopened, 103, "街道整備", 5, at=50)
        self.assertEqual((minimum.pay, minimum.han_tax, minimum.castle_tax), (104, 11, 0))
        self.assertEqual(game.castle_book(reopened)[0], 45)
        self.assertEqual(game.wallet(reopened, 101)["coins"], before.pay)

    def test_invalid_unauthorized_and_duplicate_edicts_preserve_latest(self):
        for issuer, rate, reason in (
            (102, 30, "任免権のみ"), (101, -1, "範囲外"), (101, 31, "範囲外"),
            (101, 20, "  "), (101, 20, "税" * 141),
        ):
            with self.subTest(issuer=issuer, rate=rate, reason=reason), self.assertRaises(GameError):
                game.issue_edict(self.db, issuer, 101, rate, reason, 31, at=10)
        self.assertEqual(game.current_edict(self.db).tax_rate, 10)
        game.issue_edict(self.db, 101, 101, 12, "最初の定め", 31, at=15)
        latest = game.issue_edict(self.db, 101, 101, 24, "普請を進める", 32, at=20)
        with self.assertRaises(GameError):
            game.issue_edict(self.db, 101, 101, 12, "最初の定め", 31, at=25)
        self.assertEqual(game.current_edict(self.db), latest)
