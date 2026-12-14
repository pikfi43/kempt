"""L2 Trainable Classifier: kNN and Centroid matching with Wilson lower bound confidence.

Invariants:
    I8: High-risk or low-confidence decisions route to Review queue.
    I9: Offline core: pure mathematical calculations without network dependencies.
    Automated execution requires Wilson lower bound p_lb >= 0.98.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any


def wilson_lower_bound(positive: int, total: int, z: float = 1.96) -> float:
    """Calculates Wilson score lower bound confidence for a Bernoulli parameter.

    Formula:
        p_lb = (p_hat + z^2/(2n) - z * sqrt((p_hat*(1-p_hat)/n) + z^2/(4n^2))) / (1 + z^2/n)

    Args:
        positive: Number of successful classifications (not rolled back or rejected).
        total: Total number of decisions made for this project/category.
        z: Quantile for confidence level (1.96 corresponds to 95% confidence).

    Returns:
        float: Lower bound confidence in range [0.0, 1.0]. 0.0 when total == 0.

    Raises:
        ValueError: If total < 0 or positive is outside [0, total].
    """
    if total < 0:
        raise ValueError(f"total must be >= 0, got {total}")
    if positive < 0 or positive > total:
        raise ValueError(f"positive must be within [0, total={total}], got {positive}")
    if total == 0:
        return 0.0

    p_hat = float(positive) / float(total)
    z2 = z * z
    n = float(total)

    denominator = 1.0 + (z2 / n)
    center = p_hat + (z2 / (2.0 * n))
    variance = (p_hat * (1.0 - p_hat) / n) + (z2 / (4.0 * n * n))
    spread = z * math.sqrt(max(0.0, variance))

    return max(0.0, min(1.0, (center - spread) / denominator))


def extract_features(
    path: str,
    content_sample: str = "",
    size_bytes: int = 0,
    source_domain: str = "",
) -> dict[str, float]:
    """Extracts a normalized sparse TF vector (unit L2 norm) for a file.

    Feature families (no character n-grams are produced):
        token:/stem:  word tokens and 5-char stems of the file NAME only.
        dir:          word tokens of the nearest two parent folders, weight 0.5,
                      so shared folder names do not dominate file-name tokens.
        ext:          extension taken from the file name (last suffix, double
                      weight; plus a compound like ``tar.gz`` for double suffixes).
        domain:       Zone.Identifier origin domain (triple weight).
        word:/stem:   content words (first 4096 chars) and their 5-char stems.
        size_log:     log10 size bucket.

    Vectors saved by older versions put parent folder words under ``token:``;
    they still load, but those parent tokens no longer match new ``dir:`` tokens,
    so similarity to old exemplars is slightly lower until retrained.
    """
    tokens: list[str] = []

    clean_path = path.replace("\\", "/").lower()
    segments = [seg for seg in clean_path.split("/") if seg]
    name = segments[-1] if segments else ""
    parents = segments[:-1][-2:]

    for p in (x for x in re.split(r"[._\-\s]+", name) if x):
        if len(p) >= 2:
            tokens.append(f"token:{p}")
            if len(p) >= 5:
                tokens.append(f"stem:{p[:5]}")

    for parent in parents:
        for p in (x for x in re.split(r"[._\-\s]+", parent) if x):
            if len(p) >= 2:
                tokens.append(f"dir:{p}")

    suffixes = Path(name).suffixes if name else []
    if suffixes:
        ext = suffixes[-1].lstrip(".")
        if ext:
            tokens.append(f"ext:{ext}")
            tokens.append(f"ext:{ext}")  # double weight for extension
            if len(suffixes) >= 2:
                prev = suffixes[-2].lstrip(".")
                if prev.isalpha() and ext.isalpha():
                    tokens.append(f"ext:{prev}.{ext}")

    # Zone.Identifier origin domain (high-signal context)
    if source_domain:
        dom = source_domain.strip().lower()
        if dom:
            tokens.append(f"domain:{dom}")
            tokens.append(f"domain:{dom}")
            tokens.append(f"domain:{dom}")

    # Content tokens (up to first 4096 chars, Russian + English morphology-friendly stems)
    if content_sample:
        c_parts = re.split(r"[\s,;:.()\[\]{}'\"=/?!—–\-]+", content_sample[:4096].lower())
        for cp in c_parts:
            if 3 <= len(cp) <= 25 and cp.isalnum():
                tokens.append(f"word:{cp}")
                if len(cp) >= 5:
                    tokens.append(f"stem:{cp[:5]}")

    if size_bytes > 0:
        bucket = int(math.log10(max(10, size_bytes)))
        tokens.append(f"size_log:{bucket}")

    if not tokens:
        return {}

    # Count frequencies (exact tokens weight 1.0; stems and parent-dir tokens weight 0.5)
    counts: dict[str, float] = {}
    for t in tokens:
        w = 0.5 if t.startswith(("stem:", "dir:")) else 1.0
        counts[t] = counts.get(t, 0.0) + w

    norm_sq = sum(v * v for v in counts.values())
    norm = math.sqrt(norm_sq) if norm_sq > 0 else 1.0

    return {k: v / norm for k, v in counts.items()}


def cosine_similarity(v1: dict[str, float], v2: dict[str, float]) -> float:
    """Computes cosine similarity between two unit-norm sparse vectors."""
    if not v1 or not v2:
        return 0.0

    if len(v1) > len(v2):
        v1, v2 = v2, v1

    dot = sum(val * v2.get(k, 0.0) for k, val in v1.items())
    return max(0.0, min(1.0, dot)) if math.isfinite(dot) else 0.0


def _norm_root(root: str | Path | None) -> str:
    if not root:
        return ""
    return str(Path(root)).replace("/", "\\").rstrip("\\").casefold()


def scoped_profile_id(source_root: str | Path, rel_label: str) -> str:
    """Returns a collision-free profile ID scoped to a specific inbox root."""
    norm = _norm_root(source_root)
    digest = sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"{digest}::{rel_label}"


@dataclass
class ProjectProfile:
    """Statistical profile of a project with centroid and exemplar vectors."""

    project_id: str
    target_dir: str
    source_root: str = ""
    label: str = ""
    centroid: dict[str, float] = field(default_factory=dict)
    exemplars: list[dict[str, float]] = field(default_factory=list)
    total_decisions: int = 0
    successful_decisions: int = 0
    history_window: list[bool] = field(default_factory=list)  # Last 20 decisions
    is_demoted: bool = False  # Circuit breaker trigger

    def update_centroid(self) -> None:
        """Recomputes normalized centroid vector across all exemplars."""
        if not self.exemplars:
            self.centroid = {}
            return

        accum: dict[str, float] = {}
        for ex in self.exemplars:
            for k, v in ex.items():
                accum[k] = accum.get(k, 0.0) + v

        norm_sq = sum(v * v for v in accum.values())
        norm = math.sqrt(norm_sq) if norm_sq > 0 else 1.0
        self.centroid = {k: v / norm for k, v in accum.items()}

    def record_outcome(self, accepted: bool) -> None:
        """Records human feedback (accepted vs rejected/rolled back)."""
        self.total_decisions += 1
        if accepted:
            self.successful_decisions += 1

        self.history_window.append(accepted)
        if len(self.history_window) > 20:
            self.history_window.pop(0)

        # Circuit breaker: Demote if >= 5% rejections over 20 decisions
        if len(self.history_window) >= 20:
            rejections = self.history_window.count(False)
            rejection_rate = float(rejections) / 20.0
            if rejection_rate >= 0.05:
                self.is_demoted = True
            else:
                self.is_demoted = False


@dataclass(slots=True)
class L2Prediction:
    """Result of L2 kNN classification."""

    project_id: str | None
    target_dir: str | None
    similarity_score: float
    wilson_confidence: float
    can_automate: bool
    is_demoted: bool
    reason: str


class L2KNNClassifier:
    """Trainable Layer 2 classifier combining Centroid + top-3 kNN matching with Wilson guard."""

    def __init__(self, alpha: float = 0.60, threshold: float = 0.50) -> None:
        self.alpha = alpha  # Weight between centroid (alpha) and top exemplar (1 - alpha)
        self.threshold = threshold  # Baseline similarity threshold
        self.projects: dict[str, ProjectProfile] = {}
        self._unreadable = False  # source could not be read: never overwrite it
        self._damaged = False  # source content is inconsistent: keep a copy before overwriting
        # Maps op_id or review item_id -> project_id ONLY for actual L2 model predictions
        self.tracked_predictions: dict[str, str] = {}

    def register_project(
        self,
        project_id: str,
        target_dir: str,
        source_root: str = "",
        label: str = "",
    ) -> ProjectProfile:
        """Registers a project profile, optionally scoped to a specific inbox root."""
        profile = ProjectProfile(
            project_id=project_id,
            target_dir=target_dir,
            source_root=_norm_root(source_root),
            label=label or project_id,
        )
        self.projects[project_id] = profile
        return profile

    def track_prediction(self, ref_id: str, project_id: str) -> None:
        """Records that an operation or review item originated from an L2 prediction."""
        if ref_id and project_id in self.projects:
            self.tracked_predictions[ref_id] = project_id
            if len(self.tracked_predictions) > 5000:
                oldest = next(iter(self.tracked_predictions))
                self.tracked_predictions.pop(oldest, None)

    def resolve_prediction_feedback(self, ref_id: str | None, accepted: bool) -> bool:
        """Updates Wilson stats ONLY if ref_id was an actual L2 model prediction."""
        if not ref_id:
            return False
        pid = self.tracked_predictions.pop(ref_id, None)
        if pid and pid in self.projects:
            self.projects[pid].record_outcome(accepted)
            return True
        return False

    def discard_prediction(self, *ref_ids: str | None) -> None:
        """Stops tracking predictions WITHOUT recording any outcome (neutral)."""
        for ref in ref_ids:
            if ref:
                self.tracked_predictions.pop(ref, None)

    def resolve_review_feedback(
        self, item_key: str, op_id: str | None, accepted: bool,
    ) -> bool:
        """Resolve one decision, including records created with two aliases."""
        profile = self.tracked_predictions.get(item_key)
        if self.resolve_prediction_feedback(item_key, accepted):
            if op_id and self.tracked_predictions.get(op_id) == profile:
                self.tracked_predictions.pop(op_id)
            return True
        return self.resolve_prediction_feedback(op_id, accepted)

    def add_training_sample(
        self,
        project_id: str,
        path: str,
        content_sample: str = "",
        size_bytes: int = 0,
        source_domain: str = "",
    ) -> None:
        """Trains the project with an exemplar file."""
        if project_id not in self.projects:
            raise KeyError(f"Project '{project_id}' is not registered")

        profile = self.projects[project_id]
        features = extract_features(path, content_sample, size_bytes, source_domain)
        if features:
            profile.exemplars.append(features)
            if len(profile.exemplars) > 200:
                profile.exemplars = profile.exemplars[-200:]
            profile.update_centroid()

    def record_feedback(self, project_id: str, accepted: bool) -> None:
        """Feeds back human decision outcome to update Wilson stats and circuit breaker."""
        if project_id in self.projects:
            self.projects[project_id].record_outcome(accepted)

    def predict(
        self,
        path: str,
        content_sample: str = "",
        size_bytes: int = 0,
        source_domain: str = "",
        source_root: str | Path | None = None,
    ) -> L2Prediction:
        """Predicts best matching project for a file candidate (isolated per inbox root when set)."""
        features = extract_features(path, content_sample, size_bytes, source_domain)
        if not features or not self.projects:
            return L2Prediction(
                project_id=None,
                target_dir=None,
                similarity_score=0.0,
                wilson_confidence=0.0,
                can_automate=False,
                is_demoted=False,
                reason="No features or registered projects",
            )

        expected_root = _norm_root(source_root)
        best_project: ProjectProfile | None = None
        best_score = 0.0
        tied = False

        for profile in self.projects.values():
            if not profile.exemplars:
                continue
            if expected_root and profile.source_root != expected_root:
                continue

            sim_centroid = cosine_similarity(features, profile.centroid)

            # Top-3 exemplars average similarity
            ex_scores = [cosine_similarity(features, ex) for ex in profile.exemplars]
            ex_scores.sort(reverse=True)
            top_ex_score = sum(ex_scores[:3]) / min(3, len(ex_scores))

            blended = (self.alpha * sim_centroid) + ((1.0 - self.alpha) * top_ex_score)
            if math.isclose(blended, best_score, rel_tol=1e-12, abs_tol=1e-12):
                tied = True
            elif blended > best_score:
                best_score = blended
                best_project = profile
                tied = False

        if tied and best_score >= self.threshold:
            return L2Prediction(None, None, best_score, 0.0, False, False, "Ambiguous project scores")
        if not best_project or best_score < self.threshold:
            return L2Prediction(
                project_id=None,
                target_dir=None,
                similarity_score=best_score,
                wilson_confidence=0.0,
                can_automate=False,
                is_demoted=False,
                reason=f"Similarity below baseline threshold {self.threshold:.2f}",
            )

        # Calculate Wilson confidence for the best matching project
        # Prior default: if total < 5, consider confidence conservative (e.g. 0.85)
        w_conf = wilson_lower_bound(
            best_project.successful_decisions,
            best_project.total_decisions,
        )

        # Automation requires:
        # 1. Similarity score >= 0.75
        # 2. Wilson lower bound >= 0.98 (or warm bootstrap with >= 20 decisions)
        # 3. Project is not demoted by circuit breaker
        can_automate = (
            best_score >= 0.75
            and w_conf >= 0.98
            and not best_project.is_demoted
        )

        reason = (
            f"Match score: {best_score:.2f}, Wilson: {w_conf:.3f}, Demoted: {best_project.is_demoted}"
        )

        return L2Prediction(
            project_id=best_project.project_id,
            target_dir=best_project.target_dir,
            similarity_score=best_score,
            wilson_confidence=w_conf,
            can_automate=can_automate,
            is_demoted=best_project.is_demoted,
            reason=reason,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 2,
            "alpha": self.alpha,
            "threshold": self.threshold,
            "tracked_predictions": self.tracked_predictions,
            "projects": {
                pid: {
                    "project_id": p.project_id,
                    "target_dir": p.target_dir,
                    "source_root": p.source_root,
                    "label": p.label or p.project_id,
                    "centroid": p.centroid,
                    "exemplars": p.exemplars,
                    "total_decisions": p.total_decisions,
                    "successful_decisions": p.successful_decisions,
                    "history_window": p.history_window,
                    "is_demoted": p.is_demoted,
                }
                for pid, p in self.projects.items()
            },
        }

    def save(self, path: Path) -> None:
        """Atomically persists learned L2 profiles to disk."""
        if self._unreadable:
            logging.getLogger(__name__).warning("L2 source was unreadable; leaving the file intact")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if self._damaged and path.is_file():
            original = path.read_bytes()
            digest = sha256(original).hexdigest()[:12]
            path.with_name(f"{path.stem}.damaged-{digest}{path.suffix}").write_bytes(original)
            self._damaged = False
        tmp = path.with_suffix(".json.tmp")
        payload = json.dumps(self.to_dict(), ensure_ascii=False)
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> L2KNNClassifier:
        """Loads persisted L2 profiles from disk, or returns an empty classifier."""
        if not path.is_file():
            return cls()
        try:
            return cls._from_payload(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, OverflowError, AttributeError) as exc:
            logging.getLogger(__name__).warning("L2 load failed (%s); preserving source", type(exc).__name__)
            clf = cls()
            clf._unreadable = isinstance(exc, OSError)
            clf._damaged = not clf._unreadable
            return clf

    @classmethod
    def _from_payload(cls, data: dict[str, Any]) -> L2KNNClassifier:
        clf = cls(
            alpha=float(data.get("alpha", 0.60)),
            threshold=float(data.get("threshold", 0.50)),
        )
        clf.tracked_predictions = {
            str(k): str(v) for k, v in (data.get("tracked_predictions") or {}).items()
        }
        for pid, raw in (data.get("projects") or {}).items():
            total = int(raw.get("total_decisions", 0))
            successful = int(raw.get("successful_decisions", 0))
            history = raw.get("history_window", [])
            invalid_stats = (
                not (0 <= successful <= total)
                or not isinstance(history, list)
                or len(history) > min(20, total)
                or not all(isinstance(item, bool) for item in history)
                or history.count(True) > successful
                or history.count(False) > total - successful
            )
            if invalid_stats:
                logging.getLogger(__name__).warning("L2 feedback inconsistent; automation withheld")
                clf._damaged = True
                total, successful, history = 0, 0, []
            prof = ProjectProfile(
                project_id=str(raw.get("project_id", pid)),
                target_dir=str(raw.get("target_dir", "")),
                source_root=_norm_root(raw.get("source_root", "")),
                label=str(raw.get("label") or raw.get("project_id") or pid),
                centroid={str(k): float(v) for k, v in (raw.get("centroid") or {}).items()},
                exemplars=[
                    {str(k): float(v) for k, v in ex.items()}
                    for ex in (raw.get("exemplars") or [])
                ],
                total_decisions=total,
                successful_decisions=successful,
                history_window=history,
                is_demoted=invalid_stats or bool(raw.get("is_demoted", False))
                or (len(history) == 20 and False in history),
            )
            clf.projects[pid] = prof
        return clf
