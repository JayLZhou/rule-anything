"""rule-anything: turn any policy into checked, enforced rules for AI agents."""

__version__ = "0.2.0"

from .dsl import Call  # noqa: E402
from .rules import Rule, RuleSet, Verdict  # noqa: E402

__all__ = ["Call", "Rule", "RuleSet", "Verdict", "__version__"]
