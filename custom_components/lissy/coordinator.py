"""DataUpdateCoordinator for Lissy."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    LissyAuthError,
    LissyClient,
    LissyConnectionError,
    LissyResponseError,
    LoanItem,
    RenewResponse,
    RenewResult,
    parse_leihfrist,
)
from .const import DOMAIN, UPDATE_INTERVAL_HOURS

_LOGGER = logging.getLogger(__name__)

_RETRY_DELAYS = (5, 15)

type LissyConfigEntry = ConfigEntry[LissyCoordinator]


class CountedLoan(LoanItem, total=False):
    """A loan plus the integration's own renewal count.

    ``renewals`` is maintained by :class:`LissyCoordinator` — the scraper
    never sets it. It is always written explicitly (default ``0``) so that
    dict equality between an annotated list and ``self.data`` stays a
    reliable change signal for the snapshot skip-guard.
    """

    renewals: int


_STORAGE_VERSION = 2
# Migrations live in _LoanSnapshotStore._async_migrate_func: reading an older
# major version converts its shape instead of discarding it.


class _LoanSnapshotStore(Store[list[CountedLoan]]):
    """Snapshot storage that migrates older layouts instead of dropping them."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: list[CountedLoan],
    ) -> list[CountedLoan]:
        if old_major_version < 2:
            return [{**item, "renewals": item.get("renewals", 0)} for item in old_data]
        return old_data


class LissyCoordinator(DataUpdateCoordinator[list[CountedLoan]]):
    """Coordinator that persists a snapshot of the last successful loan list.

    Each persisted loan carries its ``renewals`` count. The snapshot is
    loaded during setup and seeded into ``self.data`` before the first
    refresh runs, giving the first post-restart poll a previous state to
    compare against: renewals that happened while HA was offline are
    detected by diffing due dates against the seeded snapshot, and a
    redundant write is skipped when nothing changed. The platforms are
    forwarded only after the first refresh (standard HA order), so snapshot
    state never surfaces on the sensors during startup itself.
    """

    def __init__(
        self, hass: HomeAssistant, client: LissyClient, entry: LissyConfigEntry
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=UPDATE_INTERVAL_HOURS),
            config_entry=entry,
        )
        self.client = client
        # Account restrictions from the last scrape, e.g. an expired tariff
        # ("Keine Fristverlängerung") — refreshed on every poll below.
        self.restrictions: tuple[str, ...] = ()
        self._snapshot_store: _LoanSnapshotStore = _LoanSnapshotStore(
            hass, _STORAGE_VERSION, f"{DOMAIN}_loans_{entry.entry_id}"
        )
        self._persist_task: asyncio.Task[None] | None = None
        # Serializes renewals against periodic polls. Without it, a poll
        # scraping between a renewal landing server-side and the renewed
        # state being pushed counts the renewal heuristically, and the
        # authoritative increment in async_renew stacks on top of it —
        # one renewal, count +2, persisted forever.
        self._renew_refresh_lock = asyncio.Lock()
        # Raw per-item outcome of the most recent renew() call on this
        # account, so automations can report *why* an item failed after
        # the service raises under ``continue_on_error`` (the exception
        # text is lost). Account-wide, not per-item-last-attempt: a renew
        # that doesn't target this item still clears its attributes.
        self.last_renew: list[RenewResult] | None = None

    async def async_load_snapshot(self) -> list[CountedLoan] | None:
        """Load the persisted loan-list snapshot, if any.

        A storage failure must not fail entry setup — log and start empty;
        the next successful poll re-persists the full state.
        """
        try:
            data: list[CountedLoan] | None = await self._snapshot_store.async_load()
        except Exception:
            _LOGGER.warning(
                "Failed to load loan snapshot from storage — starting empty",
                exc_info=True,
            )
            return None
        if data is None:
            return None
        # Defensive normalization so items without the key (e.g. from a
        # hand-edited or partially written file) still compare equal after
        # annotation instead of forcing one spurious persist per restart.
        return [{**item, "renewals": item.get("renewals", 0)} for item in data]

    async def _async_persist_snapshot(self, loans: list[CountedLoan]) -> None:
        await self._snapshot_store.async_save(loans)

    def _annotate(
        self, loans: list[LoanItem], renewed_ids: set[str] | None = None
    ) -> list[CountedLoan]:
        """Return counted *copies* of ``loans``; inputs are never mutated.

        Counts carry over from ``self.data``. A count increments when the
        media ID is in ``renewed_ids`` (authoritative renew-service results)
        or — for everything else — when its parsed due date moved *forward*
        relative to ``self.data`` (polls, and external website renewals
        surfacing in a renew response). Renewals extend dates, so only a
        later date counts: a backward move indicates stale data — e.g. a
        poll scraped seconds before a concurrent renew landed — and must
        not inflate the count. Comparing parsed dates rather than raw
        strings keeps format drift such as ``30.6.2026`` vs ``30.06.2026``
        from counting as a renewal; dates that fail to parse are likewise
        never treated as movement.
        """
        prev_data = self.data or []
        prev_counts = {loan["media_id"]: loan.get("renewals", 0) for loan in prev_data}
        prev_due = {loan["media_id"]: loan["due_date"] for loan in prev_data}
        counted: list[CountedLoan] = []
        for item in loans:
            media_id = item["media_id"]
            old_due = prev_due.get(media_id)
            count = prev_counts.get(media_id, 0)
            if renewed_ids is not None and media_id in renewed_ids:
                count += 1
            elif old_due is not None:
                old_parsed = parse_leihfrist(old_due)
                new_parsed = parse_leihfrist(item["due_date"])
                if (
                    old_parsed is not None
                    and new_parsed is not None
                    and new_parsed > old_parsed
                ):
                    count += 1
            counted.append({**item, "renewals": count})
        return counted

    def _schedule_snapshot_persist(self, loans: list[CountedLoan]) -> None:
        """Persist ``loans`` in the background when it differs from ``self.data``.

        This is a no-op when the data hasn't changed, so the 4-hour poll
        cadence doesn't write to disk when nothing moved. ``Store.async_save``
        stages the most recent data synchronously and serializes the actual
        write behind an internal write lock (consuming the staged data once),
        so overlapping persist tasks — e.g. a poll and a renew landing close
        together — coalesce: the newest data is what ends up on disk.
        """
        if loans == self.data:
            return
        self._persist_task = self.hass.async_create_background_task(
            self._async_persist_snapshot(loans),
            f"{DOMAIN} persist snapshot",
        )

    async def async_renew(self, targets: set[str] | None) -> RenewResponse:
        """Renew loans, annotate and push the fresh loan list atomically.

        ``renew`` already fetches the fresh loan list, so its result is
        reused instead of triggering a second login + scrape; annotation
        embeds the authoritative renewal results before the state update
        dispatches so listeners never see stale counts.

        Runs under the same lock as polls (see ``_renew_refresh_lock``):
        that is what keeps a concurrent poll from double-counting the
        renewal this method is about to record.
        """
        async with self._renew_refresh_lock:
            # Invalidate the previous outcome before the attempt: if this
            # call dies (connection error, auth failure) the sensors must
            # not keep advertising stale reasons from an earlier run. The
            # listener refresh rewrites the cached state immediately, so
            # blueprint templates reading the attributes right after a
            # failure see "no reason", not the previous attempt's. Only
            # notify when something actually changes to avoid a redundant
            # state dispatch on every successful renew.
            if self.last_renew is not None:
                self.last_renew = None
                self.async_update_listeners()
            result = await self.client.renew(targets)
            # Stash the raw outcome before dispatch so item sensors expose
            # the server reason even though the service raises afterwards
            # (lost under ``continue_on_error`` in automations).
            self.last_renew = result["renewed"]
            counted = self.async_record_renewals(result["renewed"], result["list"])
            self.async_set_updated_data(counted)
            return result

    async def _fetch_loans(self) -> list[LoanItem]:
        """Fetch loans, retrying transient connection errors with delays.

        On every success the account restrictions (e.g. an expired tariff)
        scraped alongside are stored on the coordinator so entities can
        surface them — including clearing them once the tariff is renewed.
        """
        for attempt, delay in enumerate((*_RETRY_DELAYS, None)):
            try:
                page = await self.client.list_loans()
            except LissyAuthError as e:
                raise ConfigEntryAuthFailed from e
            except LissyResponseError as e:
                # Caught before LissyConnectionError: subclass, not transient.
                raise UpdateFailed(str(e)) from e
            except LissyConnectionError as e:
                if delay is None:
                    raise UpdateFailed(str(e)) from e
                _LOGGER.warning(
                    "Lissy refresh failed (attempt %d/%d), retrying in %ds: %s",
                    attempt + 1,
                    len(_RETRY_DELAYS) + 1,
                    delay,
                    e,
                )
                await asyncio.sleep(delay)
            else:
                self.restrictions = tuple(page.get("restrictions") or ())
                return page["loans"]
        raise AssertionError("unreachable")

    async def _async_update_data(self) -> list[CountedLoan]:
        # The whole fetch (including retry sleeps) holds the renew lock so a
        # concurrent renew still cannot interleave and double-count. Renew
        # waits behind the lock for at most sum(_RETRY_DELAYS) on an outage.
        async with self._renew_refresh_lock:
            loans = await self._fetch_loans()
            counted = self._annotate(loans)
            self._schedule_snapshot_persist(counted)
            return counted

    def async_record_renewals(
        self, renewed: list[RenewResult], loans: list[LoanItem]
    ) -> list[CountedLoan]:
        """Annotate freshly fetched loans with authoritative renewal results.

        Returns the counted list; push it with
        :meth:`async_set_updated_data` so listeners see the incremented
        counts. Items outside this renewal whose due date moved forward
        are counted by the same heuristic as polls, catching renewals done
        externally on the library's website.
        """
        return self._annotate(
            loans,
            renewed_ids={result["media_id"] for result in renewed if result["renewed"]},
        )

    @callback
    def async_set_updated_data(self, data: list[CountedLoan]) -> None:
        """Persist pushed data (e.g. from the renew service) before updating.

        Callers must pass annotated lists (see :meth:`async_record_renewals`
        or the poll path) so stored counts are carried, not reset.
        """
        self._schedule_snapshot_persist(data)
        super().async_set_updated_data(data)

    @callback
    def async_set_restored_data(self, data: list[CountedLoan]) -> None:
        """Seed ``self.data`` from storage without persisting or claiming success.

        Used during setup so the first post-restart poll has a previous loan
        list to compare against. Only ``self.data`` is assigned: no listener
        dispatch (none are registered yet) and ``last_update_success`` is left
        untouched so the first real refresh determines availability.
        """
        self.data = data

    async def async_shutdown(self) -> None:
        """Cancel any in-flight snapshot persistence, then shut down the base."""
        if self._persist_task is not None and not self._persist_task.done():
            self._persist_task.cancel()
            try:
                await self._persist_task
            except asyncio.CancelledError:
                pass
        await super().async_shutdown()
