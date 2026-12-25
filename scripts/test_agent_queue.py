"""Tests for the agent work queue. Run: python scripts/test_agent_queue.py"""

import unittest
from urllib.parse import urlsplit

from agent_queue import BLOCKED, CLAIMED, READY, REVIEW, Queue, QueueError, marker


class FakeGitHub:
    def __init__(self):
        self.issues = {}
        self.comments = {}
        self.next_id = 1
        self.before_post = None

    def add_issue(self, number, *labels):
        self.issues[number] = {
            "number": number,
            "title": f"issue {number}",
            "state": "open",
            "labels": [{"name": name} for name in labels],
        }
        self.comments[number] = []

    def add_comment(self, number, body, association="OWNER"):
        self.comments[number].append(
            {
                "id": self.next_id,
                "body": body,
                "author_association": association,
                "created_at": "2026-01-01T00:00:00Z",
            }
        )
        self.next_id += 1

    def __call__(self, path, method="GET", body=None):
        parts = urlsplit(path).path.split("/")[3:]
        if parts == ["issues"]:
            return list(self.issues.values())
        number = int(parts[1])
        if len(parts) == 2:
            return self.issues[number]
        if parts[2] == "labels":
            self.issues[number]["labels"] = [{"name": n} for n in body["labels"]]
            return None
        if method == "POST":
            if self.before_post:
                hook, self.before_post = self.before_post, None
                hook()
            self.add_comment(number, body["body"])
            return None
        return self.comments[number]

    def labels(self, number):
        return {label["name"] for label in self.issues[number]["labels"]}


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.github = FakeGitHub()
        self.queue = Queue(self.github, "o/r")

    def test_next_follows_priority_then_number(self):
        self.github.add_issue(1, READY)
        self.github.add_issue(2, READY, "priority: high")
        self.github.add_issue(3, "bug")
        self.assertEqual(self.queue.next("codex")["start"], 2)

    def test_claim_excludes_the_other_agent(self):
        self.github.add_issue(1, READY, "bug")
        self.queue.claim(1, "codex")
        self.assertEqual(self.github.labels(1), {CLAIMED, "bug"})
        with self.assertRaises(QueueError):
            self.queue.claim(1, "claude")
        self.assertIsNone(self.queue.next("claude")["start"])
        self.assertEqual(self.queue.next("codex")["resume"], 1)

    def test_simultaneous_claim_has_one_winner(self):
        self.github.add_issue(1, READY)
        self.github.before_post = lambda: self.github.add_comment(
            1, marker("claim", "codex", token="first")
        )
        with self.assertRaises(QueueError):
            self.queue.claim(1, "claude")
        self.assertEqual(self.queue.claim_of(1)["agent"], "codex")

    def test_outsider_comment_cannot_claim_or_release(self):
        self.github.add_issue(1, READY)
        self.github.add_comment(1, marker("claim", "codex", token="x"), "NONE")
        self.queue.claim(1, "claude")
        self.github.add_comment(1, marker("release", "claude"), "NONE")
        self.assertEqual(self.queue.claim_of(1)["agent"], "claude")

    def test_unapproved_issue_cannot_be_claimed(self):
        self.github.add_issue(1, "bug")
        with self.assertRaises(QueueError):
            self.queue.claim(1, "codex")

    def test_review_limit_stops_new_work(self):
        self.github.add_issue(1, REVIEW)
        self.github.add_issue(2, READY)
        self.assertIsNone(self.queue.next("codex", review_limit=1)["start"])
        self.assertEqual(self.queue.next("codex", review_limit=2)["start"], 2)

    def test_review_rework_block_and_requeue(self):
        self.github.add_issue(1, READY)
        self.queue.claim(1, "claude")
        self.queue.review(1, "claude", 9)
        self.assertEqual(self.queue.next("claude")["follow_up"], [1])
        self.queue.rework(1, "claude")
        self.queue.block(1, "claude", "仕様の判断")
        self.assertEqual(self.github.labels(1), {BLOCKED})
        self.assertIsNone(self.queue.claim_of(1))

    def test_release_of_another_agent_needs_force(self):
        self.github.add_issue(1, READY)
        self.queue.claim(1, "codex")
        with self.assertRaises(QueueError):
            self.queue.release(1, "claude", "stale", force=False)
        self.queue.release(1, "claude", "stale", force=True)
        self.queue.claim(1, "claude")


if __name__ == "__main__":
    unittest.main()
