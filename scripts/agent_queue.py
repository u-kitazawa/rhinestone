"""GitHub Issues work queue shared by coding agents (Codex, Claude Code).

Usage is documented in docs/agent-workflow.md. Requires an authenticated `gh`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from typing import Any

READY = "queue:ready"
CLAIMED = "queue:claimed"
REVIEW = "queue:review"
BLOCKED = "queue:blocked"
STATES = (READY, CLAIMED, REVIEW, BLOCKED)

LABELS = {
    READY: ("0e8a16", "Approved for an agent to start"),
    CLAIMED: ("fbca04", "An agent is working on this"),
    REVIEW: ("1d76db", "Pull request is waiting for human review"),
    BLOCKED: ("d93f0b", "Waiting for a human decision"),
}
PRIORITIES = ("P0", "priority: high")
# The repository is public: comments from anyone else must not affect ownership.
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
REVIEW_LIMIT = 3
MARKER = re.compile(r"^<!-- agent-queue (\{.*?\}) -->", re.MULTILINE)

Json = Any
Api = Callable[..., Json]


class QueueError(Exception):
    pass


def gh_api(path: str, method: str = "GET", body: Json = None) -> Json:
    command = ["gh", "api", "--method", method, path]
    if body is not None:
        command += ["--input", "-"]
    result = subprocess.run(
        command,
        input=None if body is None else json.dumps(body),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        raise QueueError(f"gh api {method} {path} failed: {result.stderr.strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def paginate(api: Api, path: str) -> list[Json]:
    items: list[Json] = []
    separator = "&" if "?" in path else "?"
    page = 1
    while True:
        batch = api(f"{path}{separator}per_page=100&page={page}")
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def marker(action: str, agent: str, **extra: Json) -> str:
    data = {"action": action, "agent": agent, **extra}
    return f"<!-- agent-queue {json.dumps(data, sort_keys=True)} -->"


def current_claim(comments: Sequence[Json]) -> dict[str, Json] | None:
    """Return the winning claim: the oldest one since the last release."""
    claim: dict[str, Json] | None = None
    for comment in sorted(comments, key=lambda item: item["id"]):
        if comment.get("author_association") not in TRUSTED:
            continue
        match = MARKER.search(comment.get("body") or "")
        if match is None:
            continue
        data = json.loads(match.group(1))
        if data["action"] == "release":
            claim = None
        elif data["action"] == "claim" and claim is None:
            claim = {**data, "since": comment["created_at"]}
    return claim


def label_names(issue: Json) -> set[str]:
    return {label["name"] for label in issue["labels"]}


def priority(issue: Json) -> tuple[int, int]:
    names = label_names(issue)
    rank = next(
        (index for index, name in enumerate(PRIORITIES) if name in names),
        len(PRIORITIES),
    )
    return rank, issue["number"]


class Queue:
    def __init__(self, api: Api, repo: str) -> None:
        self.api = api
        self.base = f"repos/{repo}"

    def issues(self) -> list[Json]:
        items = paginate(self.api, f"{self.base}/issues?state=open")
        return sorted(
            (
                item
                for item in items
                if "pull_request" not in item and label_names(item) & set(STATES)
            ),
            key=priority,
        )

    def claim_of(self, number: int) -> dict[str, Json] | None:
        path = f"{self.base}/issues/{number}/comments"
        return current_claim(paginate(self.api, path))

    def comment(self, number: int, body: str) -> None:
        self.api(f"{self.base}/issues/{number}/comments", "POST", {"body": body})

    def set_state(self, issue: Json, state: str) -> None:
        names = sorted(label_names(issue) - set(STATES) | {state})
        self.api(
            f"{self.base}/issues/{issue['number']}/labels", "PUT", {"labels": names}
        )

    def open_issue(self, number: int) -> Json:
        issue = self.api(f"{self.base}/issues/{number}")
        if issue["state"] != "open" or "pull_request" in issue:
            raise QueueError(f"#{number} is not an open issue")
        return issue

    def status(self) -> list[dict[str, Json]]:
        rows: list[dict[str, Json]] = []
        for issue in self.issues():
            names = label_names(issue)
            claim = self.claim_of(issue["number"])
            rows.append(
                {
                    "number": issue["number"],
                    "title": issue["title"],
                    "state": next(state for state in STATES if state in names),
                    "agent": claim and claim["agent"],
                    "claimed_at": claim and claim["since"],
                }
            )
        return rows

    def next(self, agent: str, review_limit: int = REVIEW_LIMIT) -> dict[str, Json]:
        rows = self.status()
        mine = [row for row in rows if row["agent"] == agent]
        in_review = [row for row in rows if row["state"] == REVIEW]
        result: dict[str, Json] = {
            "follow_up": [r["number"] for r in mine if r["state"] == REVIEW],
            "resume": next(
                (r["number"] for r in mine if r["state"] in (CLAIMED, READY)), None
            ),
            "start": None,
        }
        if result["resume"] is None and len(in_review) < review_limit:
            result["start"] = next(
                (
                    r["number"]
                    for r in rows
                    if r["state"] == READY and r["agent"] is None
                ),
                None,
            )
        return result

    def claim(self, number: int, agent: str) -> None:
        issue = self.open_issue(number)
        if READY not in label_names(issue):
            raise QueueError(f"#{number} is not labelled {READY}")
        owner = self.claim_of(number)
        if owner is not None:
            raise QueueError(f"#{number} is already claimed by {owner['agent']}")
        token = uuid.uuid4().hex
        self.comment(
            number, f"{marker('claim', agent, token=token)}\n{agent} が着手します。"
        )
        # Two agents may post at once. Comment ids order them; re-read to decide.
        winner = self.claim_of(number)
        if winner is None or winner.get("token") != token:
            raise QueueError(f"#{number} was claimed first by another run")
        self.set_state(issue, CLAIMED)

    def require_owner(self, number: int, agent: str) -> Json:
        issue = self.open_issue(number)
        owner = self.claim_of(number)
        if owner is None or owner["agent"] != agent:
            raise QueueError(f"#{number} is not claimed by {agent}")
        return issue

    def review(self, number: int, agent: str, pr: int) -> None:
        issue = self.require_owner(number, agent)
        self.comment(number, f"PR #{pr} を作成・更新しました。レビュー待ちです。")
        self.set_state(issue, REVIEW)

    def rework(self, number: int, agent: str) -> None:
        self.set_state(self.require_owner(number, agent), CLAIMED)

    def block(self, number: int, agent: str, reason: str) -> None:
        issue = self.require_owner(number, agent)
        self.comment(
            number, f"{marker('release', agent)}\n人の判断が必要です: {reason}"
        )
        self.set_state(issue, BLOCKED)

    def release(self, number: int, agent: str, reason: str, force: bool) -> None:
        if force:
            issue = self.open_issue(number)
        else:
            issue = self.require_owner(number, agent)
        self.comment(number, f"{marker('release', agent)}\n解放します: {reason}")
        self.set_state(issue, READY)

    def setup_labels(self) -> list[str]:
        existing = {x["name"] for x in paginate(self.api, f"{self.base}/labels")}
        created: list[str] = []
        for name, (color, description) in LABELS.items():
            if name not in existing:
                body = {"name": name, "color": color, "description": description}
                self.api(f"{self.base}/labels", "POST", body)
                created.append(name)
        return created


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--repo", default="u-kitazawa/rhinestone")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("setup-labels")
    for name in ("next", "claim", "review", "rework", "block", "release"):
        command = commands.add_parser(name)
        command.add_argument("--agent", required=True, choices=("codex", "claude"))
        if name != "next":
            command.add_argument("number", type=int)
        if name == "review":
            command.add_argument("--pr", type=int, required=True)
        if name in ("block", "release"):
            command.add_argument("--reason", required=True)
        if name == "release":
            command.add_argument("--force", action="store_true")
    return root


def run(args: argparse.Namespace, queue: Queue) -> Json:
    if args.command == "status":
        return queue.status()
    if args.command == "setup-labels":
        return {"created": queue.setup_labels()}
    if args.command == "next":
        return queue.next(args.agent)
    if args.command == "claim":
        queue.claim(args.number, args.agent)
    elif args.command == "review":
        queue.review(args.number, args.agent, args.pr)
    elif args.command == "rework":
        queue.rework(args.number, args.agent)
    elif args.command == "block":
        queue.block(args.number, args.agent, args.reason)
    else:
        queue.release(args.number, args.agent, args.reason, args.force)
    return {"ok": True, "number": args.number}


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        output = run(args, Queue(gh_api, args.repo))
    except QueueError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
