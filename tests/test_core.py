import json
import os
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import config
import friends_manager
import tiktok_client
from config import Config, render_message
from main import load_targets_from_file


class RenderMessageTests(unittest.TestCase):
    def test_expands_tags_with_vn_time(self):
        fixed = datetime(2026, 12, 19, 6, 5, 9, tzinfo=config.VN_TZ)
        with mock.patch.object(config, "get_vn_now", return_value=fixed):
            out = render_message(
                "{time}|{date}|{hour}:{minute}:{second}|{nickname}|{username}",
                username="alice",
                nickname="Alice",
            )
        self.assertEqual(out, "06:05:09|19/12/2026|06:05:09|Alice|@alice")

    def test_nickname_defaults_to_username_and_empty_returns_fire(self):
        self.assertEqual(render_message("hi {nickname}", username="bob"), "hi bob")
        self.assertEqual(render_message(""), "🔥")


class FriendsManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.orig_json = friends_manager.FRIENDS_JSON
        self.orig_csv = friends_manager.FRIENDS_CSV
        friends_manager.FRIENDS_JSON = Path(self.tmp.name) / "friends.json"
        friends_manager.FRIENDS_CSV = Path(self.tmp.name) / "friends.csv"
        self.addCleanup(self._restore)

    def _restore(self):
        friends_manager.FRIENDS_JSON = self.orig_json
        friends_manager.FRIENDS_CSV = self.orig_csv

    def test_roundtrip_and_validation(self):
        ok, _ = friends_manager.add_friend("@alice", "Alice")
        self.assertTrue(ok)
        ok, _ = friends_manager.add_friend("alice", "dup")
        self.assertFalse(ok)
        ok, _ = friends_manager.add_friend("bad name!", "bad")
        self.assertFalse(ok)
        ok, _ = friends_manager.add_friend("bob_2", "Bob")
        self.assertTrue(ok)

        friends = friends_manager.load_friends()
        self.assertEqual([f["username"] for f in friends], ["alice", "bob_2"])
        self.assertTrue(friends_manager.FRIENDS_JSON.exists())
        self.assertTrue(friends_manager.FRIENDS_CSV.exists())

        # JSON + CSV stay in sync
        raw_csv = friends_manager.FRIENDS_CSV.read_text(encoding="utf-8")
        self.assertIn("bob_2", raw_csv)
        self.assertIn("Alice", raw_csv)

    def test_update_rejects_duplicate_and_remove(self):
        friends_manager.add_friend("alice", "Alice")
        friends_manager.add_friend("bob", "Bob")
        ok, _ = friends_manager.update_friend("alice", "bob")
        self.assertFalse(ok)
        ok, _ = friends_manager.update_friend("alice", "alice2", "Alice Two")
        self.assertTrue(ok)
        names = [f["username"] for f in friends_manager.load_friends()]
        self.assertEqual(names, ["alice2", "bob"])
        ok, _ = friends_manager.remove_friend("bob")
        self.assertTrue(ok)
        self.assertEqual([f["username"] for f in friends_manager.load_friends()], ["alice2"])

    def test_merge_scanned_preserves_disabled_state(self):
        existing = [
            {"username": "alice", "nickname": "Alice", "enabled": False, "status": "Đã gửi hôm nay"},
            {"username": "bob", "nickname": "Bob", "enabled": True, "status": "Chưa gửi"},
        ]
        merged = friends_manager.merge_scanned_friends(existing, ["alice", "carol", "ALICE", "carol"])
        by_name = {f["username"].lower(): f for f in merged}
        self.assertEqual(set(by_name), {"alice", "bob", "carol"})
        self.assertFalse(by_name["alice"]["enabled"])
        self.assertEqual(by_name["alice"]["status"], "Đã gửi hôm nay")
        self.assertTrue(by_name["carol"]["enabled"])


class ScanFriendStateTests(unittest.TestCase):
    def test_scan_only_adds_new_friends_and_never_reenables(self):
        class FakeItem:
            def __init__(self, username):
                self.username = username
                self.text = f"{username}\nBạn đã gửi một nhãn dán"

        class FakeDriver:
            current = None
            def execute_script(self, script, *args):
                if "click()" in script and args:
                    self.current = args[0].username
                return None
            def find_elements(self, *args, **kwargs):
                return []
            def find_element(self, *args, **kwargs):
                class Body:
                    text = ""
                return Body()

        class FakeClient(tiktok_client.TikTokClient):
            def __init__(self, driver):
                self.driver = driver
                self.history = None
                self.last_scan_found = []
            def navigate_to_inbox(self):
                return True
            def get_conversation_elements(self):
                return [FakeItem("alice"), FakeItem("carol")]
            def extract_username_from_conversation(self, element=None):
                if element is not None:
                    return element.username
                return self.driver.current

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            orig_json, orig_csv = friends_manager.FRIENDS_JSON, friends_manager.FRIENDS_CSV
            orig_sleep = tiktok_client.time.sleep
            friends_manager.FRIENDS_JSON = tmp_path / "friends.json"
            friends_manager.FRIENDS_CSV = tmp_path / "friends.csv"
            tiktok_client.time.sleep = lambda *_: None
            try:
                friends_manager.save_friends([
                    {"username": "alice", "nickname": "Alice", "enabled": False, "status": "Đã gửi hôm nay"},
                    {"username": "bob", "nickname": "Bob", "enabled": True, "status": "Chưa gửi"},
                ])
                client = FakeClient(FakeDriver())
                result = client.scan_all_friends(scroll_rounds=0, streak_only=False)
                self.assertEqual(set(result), {"alice", "bob", "carol"})
                by_name = {f["username"]: f for f in friends_manager.load_friends()}
                self.assertFalse(by_name["alice"]["enabled"])
                self.assertEqual(by_name["alice"]["status"], "Đã gửi hôm nay")
                self.assertFalse(by_name["carol"]["enabled"])  # curated list: new scan stays off
                # Fresh list: new scan entries start enabled
                friends_manager.save_friends([])
                client2 = FakeClient(FakeDriver())
                client2.scan_all_friends(scroll_rounds=0, streak_only=False)
                self.assertTrue(all(f["enabled"] for f in friends_manager.load_friends()))
            finally:
                friends_manager.FRIENDS_JSON, friends_manager.FRIENDS_CSV = orig_json, orig_csv
                tiktok_client.time.sleep = orig_sleep


class StreakHistoryTests(unittest.TestCase):
    def test_sent_today_uses_vn_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist_file = Path(tmp) / "history.json"
            fixed = datetime(2026, 12, 19, 23, 30, tzinfo=config.VN_TZ)
            with mock.patch.object(tiktok_client, "get_vn_now", return_value=fixed):
                h = tiktok_client.StreakHistory(hist_file)
                self.assertFalse(h.has_sent_today("@Alice"))
                h.mark_sent_today("@Alice", "Streak")
                self.assertTrue(h.has_sent_today("alice"))
                self.assertIn("2026-12-19", json.loads(hist_file.read_text(encoding="utf-8")))
                # Reload from disk
                h2 = tiktok_client.StreakHistory(hist_file)
                self.assertTrue(h2.has_sent_today("ALICE"))


class LoadTargetsFileTests(unittest.TestCase):
    def test_csv_respects_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "friends.csv"
            p.write_text(
                "Username,Nickname,Enabled,Status\n"
                "alice,Alice,True,x\n"
                "bob,Bob,False,y\n"
                "#comment,c,True,z\n"
                ",empty,True,w\n",
                encoding="utf-8",
            )
            self.assertEqual(load_targets_from_file(p), ["alice"])

    def test_json_list_and_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "friends.json"
            p.write_text(json.dumps([
                {"username": "@alice", "enabled": True},
                {"username": "bob", "enabled": False},
                "carol",
            ]), encoding="utf-8")
            self.assertEqual(load_targets_from_file(p), ["alice", "carol"])
            p.write_text(json.dumps({"friends": ["@dave", "erin"]}), encoding="utf-8")
            self.assertEqual(load_targets_from_file(p), ["dave", "erin"])


class CookieTests(unittest.TestCase):
    def test_save_cookies_atomic_and_private(self):
        import browser

        class FakeDriver:
            def get_cookies(self):
                return [{"name": "sessionid", "value": "x", "domain": ".tiktok.com", "path": "/"}]

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.json"
            self.assertTrue(browser.save_cookies(FakeDriver(), path))
            self.assertTrue(path.exists())
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[0]["name"], "sessionid")

    def test_load_cookies_fails_when_none_accepted(self):
        import browser

        class FakeDriver:
            def __init__(self):
                self.cookies = []
            def get(self, url):
                pass
            def execute_script(self, *a):
                return "complete"
            def add_cookie(self, cookie):
                if cookie.get("name") != "sessionid":
                    raise Exception("rejected")
                self.cookies.append(cookie)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.json"
            path.write_text(json.dumps([{"name": "junk", "value": "1"}]), encoding="utf-8")
            d = FakeDriver()
            with mock.patch.object(Config, "TIKTOK_SESSION_ID", ""), mock.patch.object(Config, "TIKTOK_COOKIE_RAW", ""):
                self.assertFalse(browser.load_cookies(d, path))


class NewDmUiTests(unittest.TestCase):
    def setUp(self):
        orig_sleep = tiktok_client.time.sleep
        tiktok_client.time.sleep = lambda *_: None
        self.addCleanup(setattr, tiktok_client.time, "sleep", orig_sleep)

    def _client(self, driver):
        client = tiktok_client.TikTokClient(driver, None)
        client.history = None
        return client

    def test_get_conversation_elements_prefers_dm_new_selector(self):
        class Item:
            def is_displayed(self):
                return True

        class Driver:
            def __init__(self):
                self.queries = []
            def find_elements(self, by, pattern):
                self.queries.append(pattern)
                if pattern == '[data-e2e="dm-new-conversation-item"]':
                    return [Item(), Item()]
                return []

        d = Driver()
        items = self._client(d).get_conversation_elements(timeout=0)
        self.assertEqual(len(items), 2)
        self.assertEqual(d.queries[0], '[data-e2e="dm-new-conversation-item"]')

    def test_current_chat_username_parses_header(self):
        class Header:
            def __init__(self, text, shown=True):
                self.text = text
                self.shown = shown
            def is_displayed(self):
                return self.shown

        class Driver:
            def __init__(self, headers):
                self.headers = headers
            def find_elements(self, by, pattern):
                return self.headers if pattern == 'p[data-e2e="chat-uniqueid"]' else []

        self.assertEqual(self._client(Driver([Header("@alice")]))._current_chat_username(), "alice")
        self.assertIsNone(self._client(Driver([Header("@hidden", False)]))._current_chat_username())
        self.assertIsNone(self._client(Driver([Header("")]))._current_chat_username())

    def test_extract_username_waits_for_header_change_after_click(self):
        class Item:
            def get_attribute(self, name):
                return "0:1:1:2"

        class Header:
            def __init__(self, text):
                self.text = text
            def is_displayed(self):
                return True

        class Driver:
            def __init__(self):
                self.active = "olduser"
            def find_elements(self, by, pattern):
                if pattern == '[data-e2e="dm-new-conversation-list"]':
                    return [object()]
                if pattern == 'p[data-e2e="chat-uniqueid"]':
                    return [Header("@" + self.active)]
                return []
            def execute_script(self, script, *args):
                if "click()" in script:
                    self.active = "newuser"
                return None

        self.assertEqual(
            self._client(Driver()).extract_username_from_conversation(Item()), "newuser"
        )


if __name__ == "__main__":
    unittest.main()
