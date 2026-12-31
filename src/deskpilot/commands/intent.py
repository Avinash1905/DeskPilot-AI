"""Natural-language intent classifier using weighted keywords and patterns."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from deskpilot.core.exceptions import IntentClassificationError

_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset({"the", "a", "an", "to", "for", "of", "in", "on", "my", "me", "please", "can", "you"})


@dataclass(frozen=True, slots=True)
class IntentRule:
    """Declarative scoring rule for a single command intent."""

    intent: str
    description: str
    keywords: frozenset[str] = field(default_factory=frozenset)
    phrases: tuple[str, ...] = ()
    patterns: tuple[re.Pattern[str], ...] = ()
    weight: float = 1.0
    domain: str = "general"


@dataclass(frozen=True, slots=True)
class IntentPrediction:
    """Ranked intent prediction with calibrated confidence score."""

    intent: str
    confidence: float
    raw_score: float
    matched_signals: tuple[str, ...]
    domain: str = "general"


def build_default_intent_rules() -> list[IntentRule]:
    """Return DeskPilot-AI's built-in desktop automation intent rules."""
    return [
        IntentRule(
            intent="file.list",
            description="List files and directories",
            keywords=frozenset({"list", "ls", "show", "files", "folder", "directory", "dir"}),
            phrases=("list files", "show files", "what is in"),
            patterns=(re.compile(r"\b(?:ls|list|show)\s+(?:all\s+)?files\b", re.I),),
            domain="files",
        ),
        IntentRule(
            intent="file.move",
            description="Move or relocate files",
            keywords=frozenset({"move", "mv", "relocate", "transfer", "put"}),
            phrases=("move file", "move to"),
            patterns=(re.compile(r"\bmove\s+.+\s+to\s+", re.I),),
            domain="files",
        ),
        IntentRule(
            intent="file.copy",
            description="Copy or duplicate files",
            keywords=frozenset({"copy", "cp", "duplicate", "backup"}),
            phrases=("copy file", "make a copy", "back up"),
            patterns=(re.compile(r"\bcopy\s+.+\s+to\s+", re.I),),
            domain="files",
        ),
        IntentRule(
            intent="file.rename",
            description="Rename one or more files",
            keywords=frozenset({"rename", "bulk", "prefix", "suffix", "slugify"}),
            phrases=("rename file", "bulk rename", "batch rename"),
            patterns=(re.compile(r"\brename\s+.+\s+(?:to|as)\s+", re.I),),
            domain="files",
        ),
        IntentRule(
            intent="file.organize",
            description="Organize files into folders by type or date",
            keywords=frozenset({"organize", "sort", "tidy", "group", "categorize", "cleanup"}),
            phrases=("organize downloads", "sort by extension", "sort by date", "clean up folder"),
            domain="files",
        ),
        IntentRule(
            intent="file.delete",
            description="Delete or trash files",
            keywords=frozenset({"delete", "remove", "rm", "trash", "erase"}),
            phrases=("delete file", "remove file", "send to trash"),
            domain="files",
        ),
        IntentRule(
            intent="clipboard.get",
            description="Read current clipboard content or history",
            keywords=frozenset({"clipboard", "paste", "history", "copied"}),
            phrases=("show clipboard", "clipboard history", "what did i copy"),
            domain="clipboard",
        ),
        IntentRule(
            intent="clipboard.transform",
            description="Transform clipboard text",
            keywords=frozenset({"clipboard", "uppercase", "lowercase", "trim", "format", "slug", "json"}),
            phrases=("uppercase clipboard", "lowercase clipboard", "format clipboard", "strip whitespace"),
            domain="clipboard",
        ),
        IntentRule(
            intent="window.focus",
            description="Focus or activate a window",
            keywords=frozenset({"focus", "switch", "activate", "raise", "window", "bring"}),
            phrases=("focus window", "switch to", "bring to front"),
            patterns=(re.compile(r"\b(?:focus|switch\s+to)\s+\w+", re.I),),
            domain="windows",
        ),
        IntentRule(
            intent="window.layout",
            description="Tile, snap, or arrange windows",
            keywords=frozenset({"tile", "snap", "layout", "arrange", "split", "maximize", "minimize", "resize"}),
            phrases=("tile windows", "snap left", "snap right", "split screen", "apply layout"),
            domain="windows",
        ),
        IntentRule(
            intent="macro.record",
            description="Start or save a command macro",
            keywords=frozenset({"macro", "record", "save", "capture"}),
            phrases=("record macro", "start recording", "save macro"),
            domain="macros",
        ),
        IntentRule(
            intent="macro.run",
            description="Replay a saved macro",
            keywords=frozenset({"macro", "replay", "run", "play", "execute"}),
            phrases=("run macro", "play macro", "replay macro"),
            domain="macros",
        ),
        IntentRule(
            intent="history.undo",
            description="Undo the most recent reversible command",
            keywords=frozenset({"undo", "revert", "rollback", "restore"}),
            phrases=("undo last", "roll back", "revert last"),
            domain="history",
        ),
    ]


class IntentClassifier:
    """Scores natural-language text against declarative IntentRules."""

    def __init__(
        self,
        rules: Sequence[IntentRule] | None = None,
        *,
        min_confidence: float = 0.25,
    ) -> None:
        self._rules: list[IntentRule] = list(rules) if rules is not None else build_default_intent_rules()
        self.min_confidence = min_confidence

    def add_rule(self, rule: IntentRule) -> None:
        """Register an additional intent rule."""
        self._rules.append(rule)

    def rules(self) -> tuple[IntentRule, ...]:
        """Return registered rules."""
        return tuple(self._rules)

    def _tokenize(self, text: str) -> list[str]:
        return [tok for tok in _WORD_RE.findall(text.lower()) if tok not in _STOPWORDS]

    def _score_rule(self, rule: IntentRule, lowered: str, tokens: set[str], first_token: str) -> IntentPrediction | None:
        score = 0.0
        signals: list[str] = []

        if lowered == rule.intent.lower():
            return IntentPrediction(
                intent=rule.intent,
                confidence=1.0,
                raw_score=10.0 * rule.weight,
                matched_signals=(f"exact:{rule.intent}",),
                domain=rule.domain,
            )

        for kw in rule.keywords:
            if kw in tokens:
                bonus = 1.6 if kw == first_token else 1.0
                score += bonus
                signals.append(f"kw:{kw}")

        for phrase in rule.phrases:
            if phrase.lower() in lowered:
                score += 2.2
                signals.append(f"phrase:{phrase}")

        for pattern in rule.patterns:
            if pattern.search(lowered):
                score += 2.5
                signals.append(f"regex:{pattern.pattern}")

        if score <= 0.0:
            return None

        weighted = score * rule.weight
        # Smooth saturation into (0, 0.99]
        confidence = min(0.99, weighted / (weighted + 2.5))
        return IntentPrediction(
            intent=rule.intent,
            confidence=round(confidence, 4),
            raw_score=round(weighted, 4),
            matched_signals=tuple(signals),
            domain=rule.domain,
        )

    def rank(self, text: str, *, top_k: int = 3) -> list[IntentPrediction]:
        """Return the top-k matching intents sorted by score descending."""
        cleaned = text.strip()
        if not cleaned:
            return []
        lowered = cleaned.lower()
        token_list = self._tokenize(cleaned)
        token_set = set(token_list)
        first_token = token_list[0] if token_list else ""

        predictions: list[IntentPrediction] = []
        for rule in self._rules:
            pred = self._score_rule(rule, lowered, token_set, first_token)
            if pred is not None:
                predictions.append(pred)

        predictions.sort(key=lambda p: (p.raw_score, p.confidence, p.intent), reverse=True)
        return predictions[: max(1, top_k)]

    def classify(self, text: str) -> IntentPrediction:
        """Return the best intent prediction or raise IntentClassificationError."""
        candidates = self.rank(text, top_k=3)
        if not candidates or candidates[0].confidence < self.min_confidence:
            raise IntentClassificationError(
                f"Could not confidently classify intent for: {text!r}",
                context={
                    "text": text,
                    "min_confidence": self.min_confidence,
                    "top_candidate": candidates[0].intent if candidates else None,
                },
            )
        return candidates[0]
