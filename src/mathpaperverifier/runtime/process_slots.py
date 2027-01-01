"""Bound controller-managed launches across nested worker pools."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count
from threading import Condition
import time

from ..core.contracts import Interrupted


launch_scope = ContextVar("launch_scope", default=None)


@contextmanager
def launch_priority(priority):
    """Only override this child's position in the shared process queue."""
    scope = launch_scope.get()
    if scope is None:
        yield
        return
    slots, _, work, emit = scope
    token = launch_scope.set((slots, priority, work, emit))
    try:
        yield
    finally:
        launch_scope.reset(token)


_proof_worker = ContextVar("core_proof_worker", default=False)


@contextmanager
def core_launch():
    """Mark only a leased proof subprocess. Priority alone conveys no privilege."""
    token = _proof_worker.set(True)
    try:
        with launch_priority(.5):
            yield
    finally:
        _proof_worker.reset(token)


def regional_launch(rank, count):
    """Order the first-page reads without changing their result order."""
    return launch_priority(1 + (1 + rank) / (count + 1))


class ProcessSlots:
    def __init__(self, limit, *, expect_lead=False):
        self.limit = limit
        self.expect_lead = expect_lead
        self.condition = Condition()
        self.waiting = set()
        self.active = 0
        self.native_active = 0
        self.core_active = 0
        self.core_windows = {}
        self.next_native = self.congested_until = 0.
        self.last_batch_start = None
        self.first_request = None
        self.lead_probe_until = 0.
        self.recent_starts = deque(maxlen=4)
        self.rate_limited_until = 0.
        self.sequence = count()
        self.preparing_authors = set()
        self.preparing_translations = set()
        self.reader_idle_since = None

    @property
    def native_limit(self):
        return self.limit - 1 if self.limit >= 5 else self.limit

    @property
    def core_reserved(self):
        # Keep room for the lead, two independent readers and (in larger
        # pools) the existing non-native compiler slot. Never grow a pool.
        return max(0, min(self.native_limit - 3, sum(self.core_windows.values())))

    @property
    def vacant_core(self):
        return max(0, self.core_reserved - self.core_active)

    @contextmanager
    def proof_window(self, width):
        key = object()
        with self.condition:
            self.core_windows[key] = max(0, width)
            count = self.core_reserved
            self.condition.notify_all()
        try:
            yield count
        finally:
            with self.condition:
                self.core_windows.pop(key, None)
                self.condition.notify_all()

    def spare_core(self):
        """Queued readers cannot consume a protected seat. Admission is still mandatory."""
        with self.condition:
            now = time.monotonic()
            if (now < self.congested_until or
                    self.rate_limited_until and now < self.rate_limited_until + 40.):
                return 0
            places = max(0, min(self.vacant_core, self.limit-self.active,
                                self.native_limit-self.native_active-len(self.preparing_translations)
                                -bool(self.preparing_authors)))
            return max(places, self.spare_native())

    def graph_width(self, requested):
        """Plan a balanced first wave. Do not reserve or bypass admission here."""
        with self.condition:
            available = self.native_limit - self.native_active
            # Absorb a queued tail into the other readers only when the
            # resulting mean workload grows by at most a quarter. Temporary
            # compiler activity and CLI backoff do not shrink the assignment.
            floor = (4 * requested + 4) // 5
            if self.core_reserved:
                # The proof window already covers running proof workers. A
                # queued lead/translator can also have a staging reservation.
                waiting = [t for t in self.waiting if t[2] and not (len(t)>4 and t[4])]
                staged = self.preparing_authors | self.preparing_translations
                queued = sum(len(t)<4 or t[3] not in staged for t in waiting)
                concurrent = (self.native_active - self.core_active + queued
                              + bool(self.preparing_authors) + len(self.preparing_translations))
                capacity = self.native_limit - max(self.core_active, self.core_reserved)
                return min(requested, max(1, capacity - max(1, concurrent)))
            return min(requested, max(floor, available))

    def reserve_translation(self, work):
        """A blind reading unlocks the round trip. A direct reader can finish in parallel."""
        with self.condition:
            self.reader_idle_since = None
            self.preparing_translations.add(work)
            self.condition.notify_all()

    def release_translation(self, work):
        with self.condition:
            self.preparing_translations.discard(work)
            self.condition.notify_all()

    def reserve_author(self, work):
        """Reserve a native seat during source staging, never a CPU process."""
        with self.condition:
            self.reader_idle_since = None
            self.preparing_authors.add(work)
            self.condition.notify_all()

    def release_author(self, work):
        with self.condition:
            self.preparing_authors.discard(work)
            self.condition.notify_all()

    def core_backlog(self):
        """Allow a finite queue extension only for occupied large pools.

        This never admits a worker. Provider backoff, small pools and stalled
        launch queues with free seats must not delay a local takeover.
        """
        with self.condition:
            now = time.monotonic()
            return bool(self.limit >= 8 and self.native_active >= self.native_limit - 1
                        and now >= self.congested_until
                        and not (self.rate_limited_until and now < self.rate_limited_until + 40.))

    def spare_native(self):
        """A hint for speculative authors. Admission still needs a real ticket."""
        with self.condition:
            now = time.monotonic()
            if (self.waiting or now < self.congested_until or
                    self.rate_limited_until and now < self.rate_limited_until + 40.):
                self.reader_idle_since = None
                return 0
            # In a large steady pool, a whole round of readers can keep the
            # next reader's spare place empty for minutes. A section can use
            # it after 30 seconds with no demand. The last compiler place,
            # all priority reservations and the real admission check remain.
            if (not self.vacant_core and self.limit >= 8 and self.active == self.native_active == self.limit - 2
                    and not self.preparing_authors and not self.preparing_translations):
                if self.reader_idle_since is None:
                    self.reader_idle_since = now
                return int(now - self.reader_idle_since >= 30.)
            self.reader_idle_since = None
            return max(0, self.limit - self.active - 2 - self.vacant_core - bool(self.preparing_authors)
                       - len(self.preparing_translations))

    def activity(self):
        # Only the first author can be running during the cold probe.
        with self.condition:
            if self.lead_probe_until:
                self.lead_probe_until = 0.
                self.condition.notify_all()

    def backoff(self, seconds, *, reason=None):
        """Ease new launches while the provider is overloaded. Never
        cancel, duplicate or advance the CLI's own scheduled retries."""
        with self.condition:
            now = time.monotonic()
            self.reader_idle_since = None
            self.congested_until = max(self.congested_until, now + seconds)
            if reason == "rate_limit":
                # Respect an observed HTTP 429 window for *new* launches.
                # Running clients keep their native retry policy unchanged.
                self.rate_limited_until = max(self.rate_limited_until, now + seconds)
            self.next_native = max(self.next_native, self.rate_limited_until, now + min(seconds, 2.))
            self.condition.notify_all()

    def _eligible(self, ticket, now):
        if not ticket[2]:
            return True
        if now < self.lead_probe_until:
            return False
        # A small late-bound reader may prepare its prompt before the
        # writer. Only coalesce the very first requests, with a hard bound.
        if (ticket[0] > (0 if self.expect_lead else 1) and self.first_request is not None and
                self.last_batch_start is None and now < self.first_request + (4. if self.expect_lead else 1.)):
            return False
        # Let the active CLI clients use their published retry window
        # before ramping new launches. No extra pause when the pool drained.
        if self.native_active and self.rate_limited_until and now < self.rate_limited_until + 8.:
            return False
        proof = len(ticket) > 4 and ticket[4]
        limit = self.native_limit - (0 if proof else self.vacant_core)
        if now < self.congested_until:
            limit = min(limit, max(2, (self.limit + 1) // 2))
        if self.preparing_authors and (len(ticket) < 4 or ticket[3] not in self.preparing_authors):
            # Readers can stage a prompt faster than a formal writer can
            # prepare and bind its Lean checkout. Keep one place open until
            # the author's native process starts or its candidate is adopted.
            limit = max(1, limit-1)
        work = ticket[3] if len(ticket) >= 4 else None
        if (self.preparing_translations and work not in self.preparing_translations
                and work not in self.preparing_authors and ticket[0] >= 1):
            # Only reserve places while prompts are being staged. Leave a
            # direct reader runnable even in the smallest saturated pool.
            limit = max(1,limit-len(self.preparing_translations))
        # Give the first wave time to report pressure before a large burst.
        # Compiler and publication tasks are always eligible independently.
        if (self.native_active >= 4 and
                ((self.last_batch_start is not None and now < self.last_batch_start + 10.) or
                 (len(self.recent_starts) == 4 and now < self.recent_starts[0] + 10.))):
            return False
        return self.native_active < limit and now >= self.next_native

    @contextmanager
    def acquire(self, priority, cancelled, *, native=False, work=None):
        queued = time.monotonic()
        first_lead = False
        with self.condition:
            proof = native and _proof_worker.get()
            ticket = (priority, next(self.sequence), native, work, proof)
            if native:
                self.reader_idle_since = None
            if native and self.first_request is None:
                self.first_request = queued
            self.waiting.add(ticket)
            try:
                while True:
                    if cancelled():
                        raise Interrupted("The assigned attempt was superseded while waiting for a process slot.")
                    now = time.monotonic()
                    first = min((t for t in self.waiting if self._eligible(t, now)), default=None)
                    if self.active < self.limit and ticket == first:
                        self.active += 1
                        if native:
                            self.preparing_authors.discard(work)
                            self.preparing_translations.discard(work)
                            first_lead = self.expect_lead and priority == 0 and self.last_batch_start is None
                            if first_lead:
                                self.lead_probe_until = now + 10.
                            if not self.native_active:
                                self.last_batch_start = now
                            self.native_active += 1
                            self.core_active += int(proof)
                            self.recent_starts.append(now)
                            recovering = self.rate_limited_until and now < self.rate_limited_until + 40.
                            self.next_native = now + (8. if recovering else 2. if first_lead else
                                                     1.5 if now < self.congested_until else .35)
                        break
                    self.condition.wait(.2)
            finally:
                self.waiting.remove(ticket)
                self.condition.notify_all()
        try:
            yield time.monotonic() - queued
        finally:
            with self.condition:
                self.active -= 1
                self.native_active -= int(native)
                self.core_active -= int(proof)
                if native and first_lead:
                    self.lead_probe_until = 0.
                self.condition.notify_all()
