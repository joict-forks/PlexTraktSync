from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from plextraktsync.factory import logging
from plextraktsync.media.Media import Media
from plextraktsync.plugin import hookimpl

if TYPE_CHECKING:
    from plextraktsync.plex.PlexApi import PlexApi
    from plextraktsync.trakt.TraktApi import TraktApi

    from .plugin.SyncPluginInterface import Sync, SyncConfig


def parse_paused_at(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class WatchProgressPlugin:
    """
    Copy Trakt playback progress (the "paused" list) into Plex.

    Trakt keeps a paused entry until the item is scrobbled as finished, which
    can be months, and this runs on every sync. Applying every entry
    unconditionally would keep resurrecting old resume points and rewind
    positions that Plex has since moved past, so an entry is applied only when
    it is the most recent thing that happened to the item:

    - its progress is at least `min_progress` (smaller is a stray click),
    - it was paused within `max_age`,
    - it was paused after Plex last played the item,
    - the item is not playing on Plex right now.
    """

    logger = logging.getLogger(__name__)

    max_age = timedelta(days=30)
    min_progress = 2.0

    def __init__(self, trakt: TraktApi, plex: PlexApi | None = None, now: datetime | None = None):
        self.trakt = trakt
        self.plex = plex
        self._now = now
        self._playing: set[int] | None = None
        self._playing_loaded = False

    @staticmethod
    def enabled(config: SyncConfig):
        return config.sync_playback_status

    @classmethod
    def factory(cls, sync: Sync):
        return cls(sync.trakt, sync.plex)

    @property
    def now(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    @property
    def playing_keys(self) -> set[int] | None:
        """Rating keys playing on Plex now, or None if that cannot be read."""
        if not self._playing_loaded:
            self._playing_loaded = True
            if self.plex is None:
                self._playing = set()
            else:
                try:
                    self._playing = {int(s.ratingKey) for s in self.plex.sessions}
                except Exception as e:
                    self.logger.warning(f"Not syncing watch progress: cannot read Plex sessions: {e}")
                    self._playing = None

        return self._playing

    def skip_reason(self, m: Media, p) -> str | None:
        if p.progress < self.min_progress:
            return f"progress {p.progress:.2f}% is below {self.min_progress}%"

        paused_at = parse_paused_at(p.paused_at)
        if paused_at is None:
            return "Trakt entry has no paused_at"
        if self.now - paused_at > self.max_age:
            return f"paused {paused_at:%Y-%m-%d}, older than {self.max_age.days} days"

        last_viewed = m.plex.item.lastViewedAt
        if last_viewed is not None:
            # plexapi returns naive local time; astimezone() reads it as such
            last_viewed = last_viewed.astimezone(timezone.utc)
            if paused_at <= last_viewed:
                return f"Plex played it at {last_viewed:%Y-%m-%d %H:%M}Z, after the Trakt pause"

        playing = self.playing_keys
        if playing is None:
            return "Plex sessions unavailable"
        if int(m.plex.item.ratingKey) in playing:
            return "playing on Plex right now"

        return None

    @hookimpl
    async def walk_movie(self, movie: Media, dry_run: bool):
        await self.sync_progress(movie, dry_run=dry_run)

    @hookimpl
    async def walk_episode(self, episode: Media, dry_run: bool):
        await self.sync_progress(episode, dry_run=dry_run)

    async def sync_progress(self, m: Media, dry_run=False):
        p = self.trakt.watch_progress.match(m)
        if not p:
            return

        reason = self.skip_reason(m, p)
        if reason:
            self.logger.debug(f"{m.title_link}: Skip progress: {reason}", extra={"markup": True})
            return

        progress = m.plex.progress_millis(p.progress)
        if progress == 0.0:
            self.logger.warning(
                f"{m.title_link}: Skip progress, setting to 0 will not work",
                extra={"markup": True},
            )
            return

        view_offset = timedelta(milliseconds=m.plex.item.viewOffset)
        progress_offset = timedelta(milliseconds=progress)

        # Check if progress is at or very close to 100% (≥ 99%)
        if p.progress >= 99.0:
            self.logger.info(
                f"{m.title_link}: Marking as fully watched (progress: {p.progress:.02F}%)",
                extra={"markup": True},
            )
            if not dry_run:
                m.plex.item.markWatched()
        else:
            self.logger.info(
                f"{m.title_link}: Set watch progress to {p.progress:.02F}%: {view_offset} -> {progress_offset}",
                extra={"markup": True},
            )
            if not dry_run:
                m.plex.item.updateProgress(progress)
