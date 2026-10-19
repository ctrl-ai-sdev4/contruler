"""Dempster-Shafer belief layer (rev.2 §67, successor to the noisy-OR fusion).

WHY A BELIEF FUNCTION AND NOT A PROBABILITY

The previous combiner produced one number per axis and could not distinguish
"weak evidence for PERSONAL" from "no idea whether it is PERSONAL". Those two
states must be told apart, because the dynamic stage treats them differently:
the first is a weak signal to propagate, the second is a hole to be filled by
observation. A belief function carries the second state explicitly as mass on
the frame itself (ignorance), so nothing has to be invented to fill it.

It also stops the scores from pretending to be calibrated. Every weight in this
project is an uncalibrated prototype value (principle 9), so the honest output
of combining them is an interval [Bel, Pl], not a point estimate.

THE MULTI-LABEL PROBLEM, AND WHY THE FRAMES ARE BINARY

Dempster-Shafer assumes exactly one hypothesis in the frame is true. Five of the
eight axes violate that: send_gmail_message really is READ *and* COMMUNICATE.
Putting both in one frame makes them mutually exclusive, so combination treats
them as conflicting and Yager's rule moves the whole mass to ignorance -- the
classification disappears.

So a set-valued axis is modelled as a family of INDEPENDENT BINARY FRAMES, one
per candidate: {PRESENT, ABSENT}. Each candidate is decided on its own evidence
and several can hold at once. Only genuinely exclusive axes (cardinality,
privilege level) use a single multi-valued frame.

SUBSUMPTION FALLS OUT OF THE CANDIDATE SET

Candidates are two-layered: a category and its types. A category-level claim
("READ" from an OAuth scope) supports the category candidate; a type-level claim
("READ.READ_CONTENT" from a description keyword) supports the category AND the
type. The type therefore accumulates support from both and outranks its
siblings, which is what the old Group/most_specific machinery did by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

PRESENT = "PRESENT"
FRAME = "THETA"          # mass not committed to any hypothesis: ignorance


# --- mass functions ------------------------------------------------------

@dataclass
class Mass:
    """A mass assignment over a frame. Keys are hypotheses; FRAME is ignorance.

    Masses always sum to 1.0. A Mass with m[FRAME] == 1.0 is total ignorance,
    which is the correct state for an axis no analyzer spoke about.
    """

    m: dict[str, float] = field(default_factory=lambda: {FRAME: 1.0})

    @classmethod
    def vacuous(cls) -> "Mass":
        return cls({FRAME: 1.0})

    @classmethod
    def simple(cls, hypothesis: str, weight: float) -> "Mass":
        """A simple support function: weight on one hypothesis, the rest ignorance."""
        w = max(0.0, min(1.0, weight))
        return cls({hypothesis: w, FRAME: 1.0 - w})

    def discount(self, alpha: float) -> "Mass":
        """Shafer discounting: an unreliable source keeps only alpha of its mass.

        This is what the source trust order means formally. NAME_HEURISTIC with
        alpha 0.4 cannot reach high belief no matter how many rules agree, which
        is the property the max_weight table was approximating.

        >>> Mass.simple("A", 1.0).discount(0.4).m["A"]
        0.4
        """
        a = max(0.0, min(1.0, alpha))
        out = {h: a * v for h, v in self.m.items() if h != FRAME}
        out[FRAME] = 1.0 - sum(out.values())
        return Mass(out)

    def bel(self, hypothesis: str) -> float:
        """Belief: mass that necessarily supports the hypothesis."""
        return self.m.get(hypothesis, 0.0)

    def pl(self, hypothesis: str) -> float:
        """Plausibility: belief plus everything not committed against it."""
        against = sum(v for h, v in self.m.items()
                      if h not in (hypothesis, FRAME))
        return 1.0 - against

    def ignorance(self) -> float:
        return self.m.get(FRAME, 0.0)

    def betp(self, hypothesis: str, frame_size: int) -> float:
        """Pignistic probability: ignorance shared equally, used only to pick a
        winner on an exclusive frame. Never reported as a confidence."""
        n = max(1, frame_size)
        return self.bel(hypothesis) + self.ignorance() / n


def combine_yager(masses: Sequence[Mass]) -> Mass:
    """Yager's rule: combine, and send conflicting mass to ignorance.

    Dempster's rule renormalizes conflict away, which makes two sources that
    flatly disagree produce a confident third answer (Zadeh's counterexample).
    Yager instead admits that disagreement means we know less. That matches this
    project's stance that an unknown is not a safe value -- conflict must lower
    belief, never manufacture it.

    >>> round(combine_yager([Mass.simple("A", 0.5), Mass.simple("A", 0.5)]).bel("A"), 4)
    0.75
    """
    if not masses:
        return Mass.vacuous()

    acc = masses[0]
    for nxt in masses[1:]:
        out: dict[str, float] = {}
        conflict = 0.0
        for h1, v1 in acc.m.items():
            for h2, v2 in nxt.m.items():
                product = v1 * v2
                if h1 == FRAME and h2 == FRAME:
                    out[FRAME] = out.get(FRAME, 0.0) + product
                elif h1 == FRAME:
                    out[h2] = out.get(h2, 0.0) + product
                elif h2 == FRAME:
                    out[h1] = out.get(h1, 0.0) + product
                elif h1 == h2:
                    out[h1] = out.get(h1, 0.0) + product
                else:
                    conflict += product          # -> ignorance, not renormalized
        out[FRAME] = out.get(FRAME, 0.0) + conflict
        acc = Mass(out)
    return acc


# --- binary frame, used for every candidate of a set-valued axis ---------

def binary_support(weights_alphas: Iterable[tuple[float, float]]) -> Mass:
    """Combine several discounted supports for one candidate being PRESENT.

    Each entry is (rule_weight, source_alpha). Nothing ever argues that a
    candidate is ABSENT -- the absence of evidence is ignorance, not denial,
    so ABSENT mass stays 0 and Pl(PRESENT) stays 1.0. That asymmetry is
    deliberate: a static reading of metadata can fail to see a capability, but
    it can never prove one is missing.
    """
    masses = [Mass.simple(PRESENT, w).discount(a) for w, a in weights_alphas]
    return combine_yager(masses) if masses else Mass.vacuous()


@dataclass
class Verdict:
    """The decision for one candidate, with the interval that produced it."""

    candidate: str
    bel: float
    pl: float
    ignorance: float
    asserted: bool
    sources: tuple[str, ...] = ()

    def to_json(self) -> dict:
        return {"bel": round(self.bel, 4), "pl": round(self.pl, 4),
                "ignorance": round(self.ignorance, 4),
                "sources": list(self.sources)}


def decide_multilabel(support: dict[str, list[tuple[float, float]]],
                      threshold: float,
                      sources: dict[str, list[str]] | None = None) -> list[Verdict]:
    """Decide every candidate of a set-valued axis on its own binary frame."""
    sources = sources or {}
    out = []
    for candidate, entries in support.items():
        mass = binary_support(entries)
        out.append(Verdict(
            candidate=candidate,
            bel=mass.bel(PRESENT),
            pl=mass.pl(PRESENT),
            ignorance=mass.ignorance(),
            asserted=mass.bel(PRESENT) >= threshold,
            sources=tuple(dict.fromkeys(sources.get(candidate, ()))),
        ))
    out.sort(key=lambda v: (-v.bel, v.candidate))
    return out


def decide_exclusive(support: dict[str, list[tuple[float, float]]],
                     sources: dict[str, list[str]] | None = None
                     ) -> tuple[Verdict | None, list[Verdict]]:
    """Decide a genuinely exclusive axis on one shared frame.

    Returns (winner, all verdicts). The winner is the highest pignistic
    probability; ties leave the winner None so the caller can record AMBIGUOUS
    rather than pick arbitrarily.
    """
    sources = sources or {}
    masses = [Mass.simple(c, w).discount(a)
              for c, entries in support.items() for w, a in entries]
    combined = combine_yager(masses)
    size = max(1, len(support))

    verdicts = [Verdict(candidate=c,
                        bel=combined.bel(c),
                        pl=combined.pl(c),
                        ignorance=combined.ignorance(),
                        asserted=False,
                        sources=tuple(dict.fromkeys(sources.get(c, ()))))
                for c in support]
    verdicts.sort(key=lambda v: (-combined.betp(v.candidate, size), v.candidate))

    if not verdicts:
        return None, []
    best = verdicts[0]
    tied = [v for v in verdicts
            if abs(combined.betp(v.candidate, size)
                   - combined.betp(best.candidate, size)) < 1e-9]
    if len(tied) > 1:
        return None, verdicts
    best.asserted = True
    return best, verdicts
