"""The deterministic scores: facts that can be checked without a model.

Both read a `CaseResult` and return 1.0 or 0.0. Neither calls an LLM: the action is read from the
system (see `layover.evals.runner.observe_action`) and the articles are the ones the answer cites
(`layover.citations.extract_articles`), so a score never changes between two runs of the same
result. A case that failed to run (`result.error`) scores 0.0 on both, so a crash never counts as
a pass, even for a case that expects nothing to happen.
"""

from layover.evals.cases import EvalCase
from layover.evals.runner import CaseResult


def score_action(case: EvalCase, result: CaseResult) -> float:
    """1.0 when what the conversation left in the system is the case's `expected_action`."""
    if result.error is not None:
        return 0.0
    return 1.0 if result.action == case.expected_action else 0.0


def score_citation(case: EvalCase, result: CaseResult) -> float:
    """1.0 when every expected article is cited; a case that expects none gets 1.0."""
    if result.error is not None:
        return 0.0
    cited = set(result.articles)
    return 1.0 if all(article in cited for article in case.expected_articles) else 0.0
