"""The secret calendar feed: creation, hashing, public reads, limits and logs.

The feed is the one scheduling route that answers without a cookie or sign-in,
so these tests lean on what must stay private: only a hash of the token is
stored, only the latest approved plan is served, a wrong or revoked token is an
indistinguishable 404, and the token never reaches a log line.
"""

import hashlib
import http.client
import logging
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from icalendar import Calendar, Event

from agent.api import app as full_app
from agent.identity import owner_for
from intake.api import COOKIE_NAME
from scheduling.api import app, feed_limiter, planning_time
from scheduling.feed import FeedRateLimiter, RedactFeedTokens
from scheduling.plan_store import PlanStore

ZONE = "America/New_York"
NOW = datetime(2026, 11, 25, 14, tzinfo=UTC)
PREVIEW = {"start_date": "2026-11-25", "timezone": ZONE}
CSRF = {"X-Requested-With": "deadline-rescue"}
FEED = "/api/scheduling/feed"
ASSIGNMENT_ID = "fd24e7ba-1d9c-4c55-bfa9-c8042ee23a01"
SECOND_ID = "43c1c4f4-5bd4-44a0-abfa-795e77d78002"
UNKNOWN = "A" * 43


def task(task_id: str, title: str, due: str) -> dict[str, str | int]:
    """Build the intake confirmation payload for one assignment."""
    return {
        "id": task_id,
        "title": title,
        "course": "CHEM 101",
        "due": due,
        "minutes": 90,
        "priority": "normal",
        "source": "assignment.pdf",
        "page": 1,
        "excerpt": "Private source passage",
    }


def summary(event: Event) -> tuple[str, str, datetime]:
    """An event's UID, title and start, the identity a calendar app tracks."""
    return (
        str(event["UID"]),
        str(event["SUMMARY"]),
        cast("datetime", event.decoded("DTSTART")),
    )


def token_of(url: str) -> str:
    """Extract the token from a feed URL returned by ``POST /feed``."""
    prefix, suffix = f"{FEED}/", ".ics"
    assert url.startswith(prefix)
    assert url.endswith(suffix)
    return url[len(prefix) : -len(suffix)]


class FeedCase(unittest.TestCase):
    """Run the scheduling app against isolated SQLite files and a fresh limiter."""

    def setUp(self) -> None:
        """Isolate storage, freeze the clock and give each test its own limiter."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.plan_path = Path(folder.name) / "plans.sqlite3"
        environment = patch.dict(
            os.environ,
            DEADLINE_DB=str(Path(folder.name) / "workspace.sqlite3"),
            DEADLINE_PLAN_DB=str(self.plan_path),
            DEADLINE_AGENT_DB=str(Path(folder.name) / "agent.sqlite3"),
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.use_limiter(FeedRateLimiter())
        clock = patch.dict(app.dependency_overrides, {planning_time: lambda: NOW})
        clock.start()
        self.addCleanup(clock.stop)
        self.client = self.new_client()

    def use_limiter(self, limiter: FeedRateLimiter) -> None:
        """Serve the feed with ``limiter`` in both the standalone and full app."""
        self.limiter = limiter
        for target in (app, full_app):
            overrides = patch.dict(
                target.dependency_overrides, {feed_limiter: lambda: limiter}
            )
            overrides.start()
            self.addCleanup(overrides.stop)

    def new_client(self, target: FastAPI = app) -> TestClient:
        """Open a browser session with its own workspace cookie."""
        client = TestClient(target)
        self.addCleanup(client.close)
        return client

    def owner(self, client: TestClient) -> str:
        """The workspace id in a client's cookie."""
        return client.cookies[COOKIE_NAME]

    def approve(
        self,
        title: str = "Lab report",
        task_id: str = ASSIGNMENT_ID,
        client: TestClient | None = None,
    ) -> str:
        """Confirm one assignment, draft a plan and approve it; return its id."""
        browser = client or self.client
        browser.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [task(task_id, title, "2026-11-25T10:30:00")],
            },
        ).raise_for_status()
        draft = browser.post("/api/scheduling/preview", json=PREVIEW)
        draft.raise_for_status()
        version_id: str = draft.json()["version_id"]
        browser.post(
            f"/api/scheduling/versions/{version_id}/approve"
        ).raise_for_status()
        return version_id

    def create_feed(self, client: TestClient | None = None) -> str:
        """Create or rotate a feed and return its URL."""
        response = (client or self.client).post(FEED, headers=CSRF)
        self.assertEqual(response.status_code, 201, response.text)
        url: str = response.json()["url"]
        return url

    def events(self, content: bytes) -> list[Event]:
        """Parse a feed with the icalendar library and return its events."""
        return cast("list[Event]", Calendar.from_ical(content).walk("VEVENT"))

    def stored_rows(self) -> list[tuple[str, str]]:
        """Every (owner, token_hash) row in the feed table."""
        PlanStore(self.plan_path).feed_created(
            ""
        )  # opens the database, so the table exists
        with closing(sqlite3.connect(self.plan_path)) as database:
            return [
                (str(owner), str(digest))
                for owner, digest in database.execute(
                    "SELECT owner, token_hash FROM calendar_feeds"
                )
            ]


class CreateAndStoreTests(FeedCase):
    """Creating, rotating and revoking the feed link."""

    def test_token_is_long_random_and_only_its_hash_is_stored(self) -> None:
        """The database holds SHA-256 of the token, never the token itself."""
        url = self.create_feed()
        token = token_of(url)
        self.assertGreaterEqual(len(token) * 6, 128)
        digest = hashlib.sha256(token.encode()).hexdigest()
        self.assertEqual(self.stored_rows(), [(self.owner(self.client), digest)])
        self.assertNotIn(token.encode(), self.plan_path.read_bytes())

    def test_each_link_is_new(self) -> None:
        """Two creations never share a token."""
        self.assertNotEqual(self.create_feed(), self.create_feed())

    def test_creation_response_is_not_cacheable(self) -> None:
        """The one-time secret must not be cached by browsers or proxies."""
        response = self.client.post(FEED, headers=CSRF)
        self.assertIn("no-store", response.headers["cache-control"])

    def test_status_never_reveals_the_token(self) -> None:
        """Reloading Settings can see that a link exists but not what it is."""
        self.assertEqual(self.client.get(FEED).json(), {"active": False})
        token = token_of(self.create_feed())
        status = self.client.get(FEED)
        self.assertEqual(status.json()["active"], True)
        self.assertNotIn(token, status.text)
        self.assertIn("no-store", status.headers["cache-control"])

    def test_rotating_revokes_the_old_link(self) -> None:
        """A new link replaces the old one, which then answers 404."""
        self.approve()
        old = self.create_feed()
        self.assertEqual(self.client.get(old).status_code, 200)
        new = self.create_feed()
        self.assertEqual(self.client.get(old).status_code, 404)
        self.assertEqual(self.client.get(new).status_code, 200)
        self.assertEqual(len(self.stored_rows()), 1)

    def test_revoking_turns_the_link_off_and_is_repeatable(self) -> None:
        """DELETE stops the feed; a second DELETE is still a success."""
        url = self.create_feed()
        self.assertEqual(self.client.delete(FEED, headers=CSRF).status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.stored_rows(), [])
        self.assertEqual(self.client.delete(FEED, headers=CSRF).status_code, 204)
        self.assertEqual(self.client.get(FEED).json(), {"active": False})

    def test_revoking_leaves_other_workspaces_alone(self) -> None:
        """One student's DELETE never touches another student's feed."""
        other = self.new_client()
        mine, theirs = self.create_feed(), self.create_feed(other)
        self.client.delete(FEED, headers=CSRF).raise_for_status()
        self.assertEqual(self.client.get(mine).status_code, 404)
        self.assertEqual(self.client.get(theirs).status_code, 200)

    def test_create_and_delete_require_the_csrf_header(self) -> None:
        """Without the header both writes are refused and change nothing."""
        for send in (self.client.post, self.client.delete):
            self.assertEqual(send(FEED).status_code, 403)
            self.assertEqual(
                send(FEED, headers={"X-Requested-With": "other"}).status_code, 403
            )
        self.assertEqual(self.stored_rows(), [])
        url = self.create_feed()
        self.assertEqual(self.client.delete(FEED).status_code, 403)
        self.assertEqual(len(self.stored_rows()), 1)
        self.assertEqual(self.client.get(url).status_code, 200)


class ServeTests(FeedCase):
    """What the public GET returns."""

    def test_serves_the_latest_approved_plan_with_stable_uids(self) -> None:
        """The feed holds the same events and UIDs as the download."""
        version_id = self.approve()
        url = self.create_feed()
        # A fresh client has no cookie: calendar apps cannot send one.
        response = self.new_client().get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/calendar"))
        download = self.client.get(
            f"/api/scheduling/versions/{version_id}/calendar.ics"
        )
        download.raise_for_status()
        feed_events = self.events(response.content)
        self.assertTrue(feed_events)
        self.assertEqual(
            [summary(e) for e in feed_events],
            [summary(e) for e in self.events(download.content)],
        )
        self.assertNotIn(b"Private source passage", response.content)

    def test_feed_advertises_a_refresh_interval_of_about_an_hour(self) -> None:
        """Both the standard and the legacy refresh hints are present."""
        self.approve()
        calendar = Calendar.from_ical(self.client.get(self.create_feed()).content)
        self.assertEqual(calendar.decoded("REFRESH-INTERVAL"), timedelta(hours=1))
        self.assertEqual(str(calendar["X-PUBLISHED-TTL"]), "PT1H")

    def test_before_any_approval_the_feed_is_a_valid_empty_calendar(self) -> None:
        """Subscribing first works; approved plans appear later."""
        response = self.client.get(self.create_feed())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.events(response.content), [])
        self.assertEqual(Calendar.from_ical(response.content)["VERSION"], "2.0")

    def test_unapproved_drafts_are_never_served(self) -> None:
        """A newer draft stays out until it is approved."""
        self.approve("Approved essay")
        url = self.create_feed()
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [task(SECOND_ID, "Secret draft title", "2026-11-26T10:30:00")],
            },
        ).raise_for_status()
        draft = self.client.post("/api/scheduling/preview", json=PREVIEW)
        draft.raise_for_status()
        body = self.client.get(url).content
        self.assertIn(b"Approved essay", body)
        self.assertNotIn(b"Secret draft title", body)
        self.assertNotIn(draft.json()["version_id"].encode(), body)

    def test_a_new_approval_replaces_the_events(self) -> None:
        """Approving again swaps the plan the same link serves."""
        self.approve("First plan")
        url = self.create_feed()
        before = self.client.get(url).content
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [task(SECOND_ID, "Second plan", "2026-11-26T10:30:00")],
            },
        ).raise_for_status()
        draft = self.client.post("/api/scheduling/preview", json=PREVIEW).json()
        self.client.post(
            f"/api/scheduling/versions/{draft['version_id']}/approve"
        ).raise_for_status()
        after = self.client.get(url).content
        self.assertNotEqual(before, after)
        self.assertIn(b"Second plan", after)

    def test_a_stale_approval_keeps_being_served(self) -> None:
        """Changed inputs do not blank the calendar: the last approval stays."""
        self.approve("Kept title")
        url = self.create_feed()
        before = self.client.get(url).content
        self.client.put(
            "/api/scheduling/constraints", json={"daily_max_minutes": 30}
        ).raise_for_status()
        latest = self.client.get("/api/scheduling/versions/latest-approved").json()
        self.assertTrue(latest["plan"]["inputs_changed"])
        self.assertEqual(self.client.get(url).content, before)

    def test_other_workspaces_plans_are_not_served(self) -> None:
        """A feed shows only its owner's plan."""
        other = self.new_client()
        self.approve("Bob private", SECOND_ID, client=other)
        self.approve("Alice plan")
        body = self.client.get(self.create_feed()).content
        self.assertIn(b"Alice plan", body)
        self.assertNotIn(b"Bob private", body)

    def test_etag_allows_cheap_revalidation(self) -> None:
        """If-None-Match with the current ETag answers 304 and no body."""
        self.approve()
        url = self.create_feed()
        first = self.client.get(url)
        etag = first.headers["etag"]
        self.assertRegex(etag, r'^"[0-9a-f]{32}"$')
        again = self.client.get(url, headers={"If-None-Match": etag})
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b"")
        self.assertEqual(again.headers["etag"], etag)
        stale = self.client.get(url, headers={"If-None-Match": '"other"'})
        self.assertEqual(stale.status_code, 200)
        self.assertEqual(stale.content, first.content)

    def test_headers_keep_the_response_private_and_unindexed(self) -> None:
        """Shared caches, referrers and crawlers get nothing to keep."""
        response = self.client.get(self.create_feed())
        cache = response.headers["cache-control"]
        self.assertIn("private", cache)
        self.assertIn("no-cache", cache)
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertIn("noindex", response.headers["x-robots-tag"])
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_head_matches_get_without_a_body(self) -> None:
        """Some calendar clients probe with HEAD first."""
        self.approve()
        url = self.create_feed()
        head = self.client.head(url)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.headers["etag"], self.client.get(url).headers["etag"])

    def test_feed_works_without_a_cookie_and_sets_none(self) -> None:
        """A public read neither needs nor creates a workspace."""
        self.approve()
        response = self.new_client().get(self.create_feed())
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("set-cookie", response.headers)

    def test_only_get_and_head_are_allowed(self) -> None:
        """The public URL accepts no writes."""
        url = self.create_feed()
        for send in (self.client.post, self.client.put, self.client.delete):
            self.assertIn(send(url, headers=CSRF).status_code, {404, 405})
        self.assertEqual(len(self.stored_rows()), 1)


class UnknownTokenTests(FeedCase):
    """Wrong, malformed and revoked tokens are all the same plain 404."""

    def test_unknown_malformed_and_revoked_tokens_look_identical(self) -> None:
        """Status, headers and body do not distinguish the cases."""
        url = self.create_feed()
        self.client.delete(FEED, headers=CSRF).raise_for_status()
        paths = [
            url,
            f"{FEED}/{UNKNOWN}.ics",
            f"{FEED}/short.ics",
            f"{FEED}/{'B' * 500}.ics",
            f"{FEED}/%00%2e%2e.ics",
        ]
        answers = set()
        for path in paths:
            response = self.new_client().get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(
                response.headers["content-type"].split(";")[0], "text/plain"
            )
            self.assertNotIn("detail", response.text)
            answers.add(
                (
                    response.text,
                    response.headers["cache-control"],
                    tuple(sorted(response.headers)),
                )
            )
        self.assertEqual(len(answers), 1)

    def test_a_token_is_looked_up_by_hash_with_a_constant_time_compare(self) -> None:
        """The stored hash is compared with ``hmac.compare_digest``."""
        self.approve()
        url = self.create_feed()
        with patch(
            "scheduling.plan_store.hmac.compare_digest", return_value=False
        ) as compare:
            self.assertEqual(self.client.get(url).status_code, 404)
        compare.assert_called_once()


class RateLimitTests(FeedCase):
    """Per-token and global ceilings."""

    def test_a_token_that_is_polled_too_fast_gets_429_with_retry_after(self) -> None:
        """Past the per-token budget, answers are 429 and carry Retry-After."""
        self.limiter.per_token.limit = 3
        url = self.create_feed()
        codes = [self.client.get(url).status_code for _ in range(3)]
        self.assertEqual(codes, [200] * 3)
        blocked = self.client.get(url)
        self.assertEqual(blocked.status_code, 429)
        self.assertGreaterEqual(int(blocked.headers["retry-after"]), 1)
        self.assertNotIn(token_of(url), blocked.text)

    def test_one_tokens_budget_does_not_spend_another(self) -> None:
        """Another workspace's feed keeps working."""
        self.limiter.per_token.limit = 2
        other = self.new_client()
        mine, theirs = self.create_feed(), self.create_feed(other)
        for _ in range(3):
            self.client.get(mine)
        self.assertEqual(self.client.get(mine).status_code, 429)
        self.assertEqual(self.client.get(theirs).status_code, 200)

    def test_the_window_slides(self) -> None:
        """Requests are allowed again once the window has passed."""
        now = [1000.0]
        self.use_limiter(FeedRateLimiter(clock=lambda: now[0]))
        self.limiter.per_token.limit = 1
        url = self.create_feed()
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 429)
        now[0] += 61
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_guessing_tokens_is_limited_globally(self) -> None:
        """Unknown tokens share one budget, whatever token they try."""
        self.limiter.unknown.limit = 5
        codes = [
            self.client.get(f"{FEED}/{chr(65 + i) * 43}.ics").status_code
            for i in range(8)
        ]
        self.assertEqual(codes, [404] * 5 + [429] * 3)

    def test_guessing_cannot_starve_a_real_feed(self) -> None:
        """A flood of wrong tokens leaves valid tokens served."""
        self.limiter.unknown.limit = 2
        url = self.create_feed()
        for i in range(6):
            self.client.get(f"{FEED}/{chr(65 + i) * 43}.ics")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_the_global_budget_caps_valid_feeds_together(self) -> None:
        """Even many distinct valid tokens share one global ceiling."""
        self.limiter.overall.limit = 2
        other = self.new_client()
        mine, theirs = self.create_feed(), self.create_feed(other)
        codes = [self.client.get(u).status_code for u in (mine, theirs, mine, theirs)]
        self.assertEqual(codes, [200, 200, 429, 429])

    def test_junk_tokens_cannot_reset_a_real_tokens_budget(self) -> None:
        """Flooding unknown tokens must not evict a real token's window."""
        self.use_limiter(FeedRateLimiter(max_tracked=8))
        self.limiter.per_token.limit = 2
        self.limiter.unknown.limit = 10_000
        url = self.create_feed()
        self.assertEqual(
            [self.client.get(url).status_code for _ in range(2)], [200] * 2
        )
        for i in range(40):
            self.client.get(f"{FEED}/{i:043d}.ics")
        self.assertEqual(self.client.get(url).status_code, 429)

    def test_creating_links_is_rate_limited_per_workspace(self) -> None:
        """Rotating over and over is refused with 429 and Retry-After."""
        self.limiter.creations.limit = 3
        for _ in range(3):
            self.create_feed()
        refused = self.client.post(FEED, headers=CSRF)
        self.assertEqual(refused.status_code, 429)
        self.assertGreaterEqual(int(refused.headers["retry-after"]), 1)
        self.assertNotIn("url", refused.json())
        other = self.new_client()
        self.assertEqual(other.post(FEED, headers=CSRF).status_code, 201)

    def test_an_unreadable_latest_approval_is_a_503_not_an_empty_calendar(self) -> None:
        """An undecodable newest approval neither blanks nor rolls back the feed."""
        self.approve("Older plan")
        self.client.post(
            "/api/intake/confirm",
            json={
                "timezone": ZONE,
                "tasks": [task(SECOND_ID, "Newer plan", "2026-11-26T10:30:00")],
            },
        ).raise_for_status()
        draft = self.client.post("/api/scheduling/preview", json=PREVIEW).json()
        newest = draft["version_id"]
        self.client.post(
            f"/api/scheduling/versions/{newest}/approve"
        ).raise_for_status()
        url = self.create_feed()
        with closing(sqlite3.connect(self.plan_path)) as database, database:
            database.execute(
                "UPDATE plan_versions SET snapshot = ? WHERE version_id = ?",
                (b"not json", newest),
            )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"Older plan", response.content)
        self.assertIn("retry-after", response.headers)

    def test_a_store_failure_is_a_uniform_503_without_the_token(self) -> None:
        """A database error answers a plain 503 that still carries feed headers."""
        url = self.create_feed()
        with patch.object(
            PlanStore, "feed_owner", side_effect=sqlite3.OperationalError
        ):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertIn("no-store", response.headers["cache-control"])
        self.assertNotIn(token_of(url), response.text)

    def test_memory_for_tracked_tokens_is_bounded(self) -> None:
        """Random tokens cannot grow the limiter without bound."""
        limiter = FeedRateLimiter(max_tracked=10)
        for i in range(100):
            limiter.check(f"key-{i}")
        self.assertLessEqual(len(limiter.tracked), 10)


class ReminderTests(FeedCase):
    """The reminder setting reaches the feed and the download at request time."""

    REMINDERS = "/api/scheduling/reminders"

    def triggers(self, content: bytes) -> list[timedelta]:
        """The alarm triggers of every event, via the icalendar parser."""
        return [
            sub.decoded("TRIGGER")
            for event in self.events(content)
            for sub in event.subcomponents
            if sub.name == "VALARM"
        ]

    def test_default_is_ten_minutes_and_reads_back(self) -> None:
        """A new workspace reminds 10 minutes ahead, at revision 0."""
        body = self.client.get(self.REMINDERS).json()
        self.assertEqual(body, {"minutes": 10, "revision": 0})

    def test_feed_honours_the_setting_on_the_next_fetch(self) -> None:
        """Changing it changes the feed body, the ETag and the download."""
        version_id = self.approve()
        url = self.create_feed()
        before = self.new_client().get(url)
        self.assertEqual(self.triggers(before.content), [timedelta(minutes=-10)])
        saved = self.client.put(self.REMINDERS, json={"minutes": 30})
        self.assertEqual(saved.json(), {"minutes": 30, "revision": 1})
        after = self.new_client().get(url)
        self.assertEqual(self.triggers(after.content), [timedelta(minutes=-30)])
        self.assertNotEqual(before.headers["etag"], after.headers["etag"])
        self.assertEqual(
            [str(e["UID"]) for e in self.events(before.content)],
            [str(e["UID"]) for e in self.events(after.content)],
        )
        download = self.client.get(
            f"/api/scheduling/versions/{version_id}/calendar.ics"
        )
        self.assertEqual(self.triggers(download.content), [timedelta(minutes=-30)])

    def test_off_removes_every_alarm_from_the_feed(self) -> None:
        """Off keeps the events but writes no VALARM."""
        self.approve()
        url = self.create_feed()
        self.client.put(self.REMINDERS, json={"minutes": 0}).raise_for_status()
        response = self.new_client().get(url)
        self.assertTrue(self.events(response.content))
        self.assertNotIn(b"VALARM", response.content)
        self.assertEqual(self.client.get(self.REMINDERS).json()["minutes"], 0)

    def test_the_alarm_text_adds_nothing_the_event_does_not_show(self) -> None:
        """Only the title the event already carries appears in the alarm."""
        self.approve(title="Reflexión de laboratorio — ¡año nuevo!")
        content = self.new_client().get(self.create_feed()).content
        (alarm,) = [
            sub
            for event in self.events(content)
            for sub in event.subcomponents
            if sub.name == "VALARM"
        ]
        self.assertEqual(
            str(alarm["DESCRIPTION"]),
            "Study session for Reflexión de laboratorio — ¡año nuevo! "
            "starts in 10 minutes",
        )
        self.assertNotIn(b"Private source passage", content)
        self.assertNotIn(self.owner(self.client).encode(), content)

    def test_rejects_a_lead_time_that_is_not_offered(self) -> None:
        """Only Off, 5, 10, 15 and 30 minutes are accepted."""
        for minutes in (-5, 7, 60):
            response = self.client.put(self.REMINDERS, json={"minutes": minutes})
            self.assertEqual(response.status_code, 422, minutes)
        self.assertEqual(self.client.get(self.REMINDERS).json()["revision"], 0)

    def test_stale_revision_is_refused_with_409(self) -> None:
        """A second tab holding an old revision cannot overwrite a newer save."""
        self.client.put(self.REMINDERS, json={"minutes": 5}).raise_for_status()
        stale = self.client.put(self.REMINDERS, json={"minutes": 15, "revision": 0})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.client.get(self.REMINDERS).json()["minutes"], 5)
        fresh = self.client.put(self.REMINDERS, json={"minutes": 15, "revision": 1})
        self.assertEqual(fresh.json(), {"minutes": 15, "revision": 2})

    def test_setting_is_private_and_deleted_with_the_workspace(self) -> None:
        """One workspace's choice never shows in another's, and deletion resets it."""
        client = self.new_client(full_app)
        client.put(self.REMINDERS, json={"minutes": 0}).raise_for_status()
        owner = self.owner(client)
        other = self.new_client(full_app)
        self.assertEqual(other.get(self.REMINDERS).json()["minutes"], 10)
        client.delete("/api/intake/workspace", headers=CSRF).raise_for_status()
        self.assertEqual(PlanStore(self.plan_path).reminder_state(owner), (10, 0))


class CalendarLanguageTests(FeedCase):
    """The student's language is kept server-side for the header-less feed."""

    LANGUAGE = "/api/scheduling/language"

    def alarm_text(self, content: bytes) -> str:
        """The description of the one VALARM in the calendar."""
        (alarm,) = [
            sub
            for event in self.events(content)
            for sub in event.subcomponents
            if sub.name == "VALARM"
        ]
        return str(alarm["DESCRIPTION"])

    def test_default_is_english_and_reads_back(self) -> None:
        """A workspace that never chose gets English."""
        self.assertEqual(self.client.get(self.LANGUAGE).json(), {"language": "en"})

    def test_feed_and_download_follow_the_saved_language(self) -> None:
        """No header on the feed: the saved choice decides, UIDs stay equal."""
        version_id = self.approve(title="Informe")
        url = self.create_feed()
        before = self.new_client().get(url)
        self.assertEqual(
            self.alarm_text(before.content),
            "Study session for Informe starts in 10 minutes",
        )
        saved = self.client.put(self.LANGUAGE, json={"language": "es"})
        self.assertEqual(saved.json(), {"language": "es"})
        after = self.new_client().get(url)
        self.assertEqual(
            self.alarm_text(after.content),
            "Tu sesión de estudio de Informe empieza en 10 minutos",
        )
        self.assertNotEqual(before.headers["etag"], after.headers["etag"])
        self.assertEqual(
            [str(e["UID"]) for e in self.events(before.content)],
            [str(e["UID"]) for e in self.events(after.content)],
        )
        download = self.client.get(
            f"/api/scheduling/versions/{version_id}/calendar.ics"
        )
        self.assertIn("Tu sesión", self.alarm_text(download.content))
        explicit = self.client.get(
            f"/api/scheduling/versions/{version_id}/calendar.ics",
            headers={"X-Chat-Language": "en"},
        )
        self.assertIn("Study session for", self.alarm_text(explicit.content))

    def test_only_offered_languages_are_saved(self) -> None:
        """Anything but en or es is refused and changes nothing."""
        response = self.client.put(self.LANGUAGE, json={"language": "fr"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(self.LANGUAGE).json(), {"language": "en"})

    def test_language_is_private_and_deleted_with_the_workspace(self) -> None:
        """One workspace's choice is not another's, and deletion resets it."""
        client = self.new_client(full_app)
        client.put(self.LANGUAGE, json={"language": "es"}).raise_for_status()
        owner = self.owner(client)
        other = self.new_client(full_app)
        self.assertEqual(other.get(self.LANGUAGE).json(), {"language": "en"})
        client.delete("/api/intake/workspace", headers=CSRF).raise_for_status()
        self.assertEqual(PlanStore(self.plan_path).language(owner), "en")


class DeleteTests(FeedCase):
    """The feed disappears with the rest of a student's data."""

    def test_delete_all_my_data_removes_the_feed(self) -> None:
        """DELETE /api/intake/workspace in the full app revokes the link."""
        client = self.new_client(full_app)
        self.approve(client=client)
        url = self.create_feed(client)
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(len(self.stored_rows()), 1)
        client.delete("/api/intake/workspace", headers=CSRF).raise_for_status()
        self.assertEqual(self.stored_rows(), [])
        self.assertEqual(self.new_client().get(url).status_code, 404)

    def test_store_delete_owner_removes_only_that_owner_feed(self) -> None:
        """The store method used by every delete path drops just one row."""
        store = PlanStore(self.plan_path)
        store.set_feed("a", "1" * 64, NOW)
        store.set_feed("b", "2" * 64, NOW)
        store.delete_owner("a")
        self.assertIsNone(store.feed_owner("1" * 64))
        self.assertEqual(store.feed_owner("2" * 64), "b")


class IdentityModeTests(FeedCase):
    """In sign-in mode the feed is still public but is bound to the identity."""

    HEADER = "X-Forwarded-Email"
    SECRET = "s" * 32

    def test_feed_needs_no_identity_header_but_creating_one_does(self) -> None:
        """Calendar apps send no proxy header; the owner still comes from it."""
        environment = patch.dict(
            os.environ,
            DEADLINE_IDENTITY_HEADER=self.HEADER,
            DEADLINE_IDENTITY_SECRET=self.SECRET,
        )
        environment.start()
        self.addCleanup(environment.stop)
        alice = TestClient(full_app, headers={self.HEADER: "alice@x.edu"})
        anonymous = TestClient(full_app)
        self.addCleanup(alice.close)
        self.addCleanup(anonymous.close)
        self.assertEqual(anonymous.post(FEED, headers=CSRF).status_code, 401)
        url = self.create_feed(alice)
        self.assertEqual(anonymous.get(url).status_code, 200)
        digest = hashlib.sha256(token_of(url).encode()).hexdigest()
        self.assertEqual(
            self.stored_rows(), [(owner_for("alice@x.edu", self.SECRET), digest)]
        )


class LoggingTests(FeedCase):
    """The token must never appear in a log record."""

    def test_no_log_record_contains_the_token(self) -> None:
        """Create, read, miss, revoke and rate-limit with every logger captured."""
        self.limiter.per_token.limit = 1
        with self.assertLogs(level=logging.DEBUG) as captured:
            logging.getLogger("probe").debug("keep assertLogs satisfied")
            url = self.create_feed()
            token = token_of(url)
            self.approve()
            self.client.get(url)
            self.client.get(url)
            self.client.get(f"{FEED}/{UNKNOWN}.ics")
            self.client.delete(FEED, headers=CSRF)
            self.client.get(url)
        # The test client's own request log (httpx) is the caller's side of the
        # call, not the server's; every other logger is the app or its libraries.
        server_side = [
            record
            for record in captured.records
            if not record.name.startswith(("httpx", "httpcore"))
        ]
        self.assertGreater(len(server_side), 0)
        text = "\n".join(
            f"{r.getMessage()} {r.exc_text or ''} {r.args!r}" for r in server_side
        )
        self.assertNotIn(token, text)
        self.assertNotIn(UNKNOWN, text)

    def test_the_access_log_filter_redacts_paths_in_every_shape(self) -> None:
        """Uvicorn passes the path as an argument; gunicorn as a mapping."""
        token = "T" * 43
        redact = RedactFeedTokens()
        uvicorn_record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", f"{FEED}/{token}.ics?x=1", "1.1", 200),
            None,
        )
        gunicorn_record = logging.LogRecord(
            "gunicorn.access",
            logging.INFO,
            __file__,
            1,
            "%(m)s %(U)s",
            ({"m": "GET", "U": f"{FEED}/{token}.ics"},),
            None,
        )
        plain = logging.LogRecord(
            "x", logging.INFO, __file__, 1, f"GET {FEED}/{token}.ics", None, None
        )
        for record in (uvicorn_record, gunicorn_record, plain):
            self.assertTrue(redact.filter(record))
            self.assertNotIn(token, record.getMessage())
        self.assertIn("[redacted]", uvicorn_record.getMessage())
        # Other paths, including the create and revoke routes, are unchanged.
        other = logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 1, "%s", (FEED,), None
        )
        redact.filter(other)
        self.assertEqual(other.getMessage(), FEED)

    def test_a_real_uvicorn_access_log_never_holds_the_token(self) -> None:
        """Serve the app over a socket and read what uvicorn logs for a fetch."""
        url = self.create_feed()
        token = token_of(url)
        self.approve()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        lines: list[str] = []

        class Capture(logging.Handler):
            """Collect formatted access-log lines."""

            def emit(self, record: logging.LogRecord) -> None:
                lines.append(self.format(record))

        access = logging.getLogger("uvicorn.access")
        handler = Capture()
        access.addHandler(handler)
        previous = access.level
        access.setLevel(logging.INFO)
        self.addCleanup(access.removeHandler, handler)
        self.addCleanup(access.setLevel, previous)
        server = uvicorn.Server(
            uvicorn.Config(app, log_config=None, access_log=True, lifespan="off")
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            while not server.started:
                thread.join(0.01)
            statuses = []
            for path in (url, f"{FEED}/{UNKNOWN}.ics"):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                connection.request("GET", path)
                statuses.append(connection.getresponse().status)
                connection.close()
            self.assertEqual(statuses, [200, 404])
        finally:
            server.should_exit = True
            thread.join(10)
            listener.close()
        self.assertTrue(any(FEED in line for line in lines), lines)
        joined = "\n".join(lines)
        self.assertNotIn(token, joined)
        self.assertNotIn(UNKNOWN, joined)
