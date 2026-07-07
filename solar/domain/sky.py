"""Pure sky-classification logic: probabilities → decision, and smoothing (REQUIREMENTS §7, FR2).

Two pure pieces, shared by every classifier implementation (the classifier *interface* lives
with the other hardware ports in ``adapters/base.py``):

  1. :func:`collapse` — reduces the model's 12 class probabilities to a clear/cloudy decision.
  2. :class:`SkySmoother` — because a single frame can be noisy (a passing bird, a glare),
     recent results are reduced to a majority value so one odd frame can't flap the
     recommendation (§7).
"""

import logging
from collections import Counter, deque

from solar.domain.models import SkyCondition, SkyResult

logger = logging.getLogger(__name__)

# The label of the clear-sky class in the trained model (the other classes are cloud genera).
CLEAR_LABEL = "clear"


def collapse(probabilities: list[float], labels: list[str]) -> SkyResult:
    """Reduce the model's per-class probabilities to a clear/cloudy decision + genus context.

    The 12-class model outputs ``clear`` + 11 CCSN genera. For the *decision* we collapse to
    clear vs cloudy (P(clear) vs the rest), which is a robust boundary; for *context* we also
    report the single most likely cloud genus when cloudy (A1+context, §7). Pure and
    numpy-free, so it is unit-tested directly on synthetic probabilities (§16).
    """
    clear_index = labels.index(CLEAR_LABEL)
    p_clear = probabilities[clear_index]
    if p_clear >= 0.5:
        return SkyResult(condition=SkyCondition.CLEAR, confidence=p_clear, cloud_type=None)
    # Cloudy: confidence is P(any cloud) = 1 − P(clear); the genus is the top non-clear class.
    genus_index = max(
        (i for i in range(len(labels)) if i != clear_index),
        key=lambda i: probabilities[i],
    )
    return SkyResult(
        condition=SkyCondition.CLOUDY, confidence=1.0 - p_clear, cloud_type=labels[genus_index])


class SkySmoother:
    """Reduces a rolling window of recent classifications to a stable, smoothed result (§7).

    The smoothed condition is the majority vote over the window; the confidence is the mean
    confidence of the frames that voted for the winning condition.
    """

    def __init__(self, window_size: int = 5) -> None:
        self._results: deque[SkyResult] = deque(maxlen=window_size)

    def clear(self) -> None:
        """Forget all recent frames (used when the demo injects a new scenario)."""
        self._results.clear()

    def add(self, result: SkyResult) -> SkyResult:
        """Record a new frame result and return the current smoothed result."""
        self._results.append(result)
        return self.smoothed()

    def smoothed(self) -> SkyResult:
        """The majority condition over the window, with that group's mean confidence and the
        most common cloud genus among those frames (context only)."""
        if not self._results:
            # Defensive: callers add before reading, but keep a sane default.
            return SkyResult(SkyCondition.CLOUDY, confidence=0.0)
        votes = Counter(result.condition for result in self._results)
        winner, _ = votes.most_common(1)[0]
        winning = [r for r in self._results if r.condition is winner]
        confidence = sum(r.confidence for r in winning) / len(winning)
        genera = Counter(r.cloud_type for r in winning if r.cloud_type is not None)
        cloud_type = genera.most_common(1)[0][0] if genera else None
        return SkyResult(condition=winner, confidence=confidence, cloud_type=cloud_type)
