"""multicam-viewer: which pictures of the live view are damaged, and packets that arrive out of order.

Each picture of the live view is built from the one before it, so a lost packet smears every picture
after it, not only its own. The smear goes at the next whole keyframe (an Osmo Nano sends one only when
asked) or, on cameras that refresh their pictures gradually (Action series, Pocket 3), about 1.5 s after
the last loss. Until then the last good picture is better kept on screen, but not for long: on a link
that keeps losing packets a smeared moving picture says more than a still one, so after HOLD_MAX the
pictures are shown again as they are."""

from __future__ import annotations

HOLD_MAX = 2.0      # seconds the last good picture is kept (the page says "Picture frozen" after 2.5)
HEAL = 1.7          # seconds without a loss after which a gradually refreshed picture is whole again


class Damage:
    """The state of one session's pictures. `heals`: the camera refreshes its pictures gradually."""

    def __init__(self, heals: bool = False) -> None:
        self.heals = heals
        self.since: float | None = None     # when the pictures became damaged, None while they are good
        self.last = 0.0                     # the latest loss
        self.losses = 0

    @property
    def damaged(self) -> bool:
        return self.since is not None

    def lost(self, now: float) -> None:
        self.losses += 1
        self.last = now
        if self.since is None:
            self.since = now

    def show(self, now: float, keyframe: bool = False) -> bool:
        """For each picture handed on: whether to show it. `keyframe`: a whole one."""
        if self.since is None:
            return True
        if keyframe or (self.heals and now - self.last >= HEAL):
            self.since = None
            return True
        return now - self.since >= HOLD_MAX


class Reorder:
    """Puts video packets back in order. Wi-Fi (a mesh above all) sometimes delivers two the wrong way
    round, or one twice, which would otherwise count as a lost packet. After a gap the packets that follow
    wait up to WAIT s, or until LIMIT of them are waiting, for the missing one. In order, nothing waits."""

    WAIT = 0.012
    LIMIT = 24
    BEHIND = 512        # this many packets behind is an old one, further is a new numbering

    def __init__(self, step: int = 8) -> None:
        self.step = step
        self._next: int | None = None
        self._held: dict[int, tuple] = {}
        self._since = 0.0
        self.saved = 0      # packets that came late but in time
        self.late = 0       # packets that came too late, or twice

    def add(self, seq: int, item: tuple, now: float) -> list[tuple]:
        """The packets that can be used now, in order."""
        if self._next is None or seq == self._next:
            if self._held:
                self.saved += 1
            self._next = (seq + self.step) & 0xFFFF
            return [item, *self._run()]
        ahead = ((seq - self._next) & 0xFFFF) // self.step
        if ahead >= 0x10000 // self.step - self.BEHIND:
            self.late += 1
            return []
        if ahead > self.LIMIT * 4:          # far away: a big loss or a new numbering, waiting is no use
            out = self.flush()
            self._next = (seq + self.step) & 0xFFFF
            return [*out, item]
        if not self._held:
            self._since = now
        self._held[seq] = item
        return self.flush() if len(self._held) >= self.LIMIT else self.due(now)

    def due(self, now: float) -> list[tuple]:
        """What has waited long enough."""
        return self.flush() if self._held and now - self._since >= self.WAIT else []

    def flush(self) -> list[tuple]:
        """Give up on the missing packets: everything held, in order."""
        base = self._next or 0
        seqs = sorted(self._held, key=lambda s: (s - base) & 0xFFFF)
        out = [self._held[s] for s in seqs]
        self._held.clear()
        if seqs:
            self._next = (seqs[-1] + self.step) & 0xFFFF
        return out

    def _run(self) -> list[tuple]:
        out = []
        while self._next in self._held:
            out.append(self._held.pop(self._next))
            self._next = (self._next + self.step) & 0xFFFF
        return out
