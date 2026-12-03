#!/usr/bin/env python3 -m pytest
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from plextraktsync.sync.WatchProgressPlugin import WatchProgressPlugin

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class FakeItem:
    def __init__(self, rating_key=1, last_viewed=None, view_offset=0, duration=3_600_000):
        self.ratingKey = rating_key
        self.lastViewedAt = last_viewed
        self.viewOffset = view_offset
        self.duration = duration
        self.updated = None
        self.marked = False

    def updateProgress(self, ms):
        self.updated = ms

    def markWatched(self):
        self.marked = True


class FakePlexItem:
    def __init__(self, item):
        self.item = item

    def progress_millis(self, pct):
        return int((pct / 100) * self.item.duration)


class FakeMedia:
    title_link = "item"

    def __init__(self, item):
        self.plex = FakePlexItem(item)


class FakeTrakt:
    def __init__(self, entry):
        self.watch_progress = SimpleNamespace(match=lambda m: entry)


class FakePlex:
    def __init__(self, playing=(), fail=False):
        self.playing = playing
        self.fail = fail

    @property
    def sessions(self):
        """A property, as on PlexApi."""
        if self.fail:
            raise ConnectionError("down")
        return [SimpleNamespace(ratingKey=k) for k in self.playing]


def entry(progress=40.0, paused=NOW - timedelta(hours=1)):
    return SimpleNamespace(progress=progress, paused_at=paused.strftime("%Y-%m-%dT%H:%M:%S.000Z"))


def naive_local(dt_utc):
    """What plexapi returns: naive datetime in the local timezone."""
    return dt_utc.astimezone().replace(tzinfo=None)


def run(item, e, plex=None, dry_run=False):
    plugin = WatchProgressPlugin(FakeTrakt(e), plex or FakePlex(), now=NOW)
    asyncio.run(plugin.sync_progress(FakeMedia(item), dry_run=dry_run))
    return plugin


def test_applies_recent_pause_newer_than_plex():
    item = FakeItem(last_viewed=naive_local(NOW - timedelta(days=2)))
    run(item, entry(progress=40.0))
    assert item.updated == 1_440_000


def test_applies_when_plex_never_played():
    item = FakeItem(last_viewed=None)
    run(item, entry(progress=10.0))
    assert item.updated == 360_000


def test_skips_when_plex_played_after_pause():
    item = FakeItem(last_viewed=naive_local(NOW - timedelta(minutes=10)))
    run(item, entry(paused=NOW - timedelta(hours=1)))
    assert item.updated is None


def test_skips_entries_older_than_max_age():
    item = FakeItem()
    run(item, entry(paused=NOW - timedelta(days=31)))
    assert item.updated is None


def test_applies_just_inside_max_age():
    item = FakeItem()
    run(item, entry(paused=NOW - timedelta(days=29)))
    assert item.updated is not None


@pytest.mark.parametrize("progress", [0.0, 1.0, 1.99])
def test_skips_stray_clicks(progress):
    item = FakeItem()
    run(item, entry(progress=progress))
    assert item.updated is None


def test_skips_item_playing_on_plex():
    item = FakeItem(rating_key=42)
    run(item, entry(), plex=FakePlex(playing=["42"]))
    assert item.updated is None


def test_other_item_playing_does_not_block():
    item = FakeItem(rating_key=42)
    run(item, entry(), plex=FakePlex(playing=["7"]))
    assert item.updated is not None


def test_fails_closed_when_sessions_unreadable():
    item = FakeItem()
    run(item, entry(), plex=FakePlex(fail=True))
    assert item.updated is None


def test_sessions_read_once_per_run():
    calls = []

    class CountingPlex(FakePlex):
        @property
        def sessions(self):
            calls.append(1)
            return []

    plugin = WatchProgressPlugin(FakeTrakt(entry()), CountingPlex(), now=NOW)
    for _ in range(3):
        asyncio.run(plugin.sync_progress(FakeMedia(FakeItem()), dry_run=True))
    assert len(calls) == 1


def test_dry_run_changes_nothing():
    item = FakeItem()
    run(item, entry(progress=40.0), dry_run=True)
    assert item.updated is None


def test_near_complete_marks_watched():
    item = FakeItem()
    run(item, entry(progress=99.5))
    assert item.marked and item.updated is None


def test_no_trakt_entry_is_noop():
    item = FakeItem()
    plugin = WatchProgressPlugin(FakeTrakt(None), FakePlex(), now=NOW)
    asyncio.run(plugin.sync_progress(FakeMedia(item)))
    assert item.updated is None and not item.marked
