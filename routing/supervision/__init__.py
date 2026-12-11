"""Routing supervision data pipeline.

This package turns observed routing runs (``case x candidate configuration``)
into a versioned, leakage-safe supervised dataset:

* :mod:`routing.supervision.types` - dataset/training-case/config records.
* :mod:`routing.supervision.features` - decision-time feature extraction.
* :mod:`routing.supervision.labels` - success/cost/duration labels.
* :mod:`routing.supervision.splits` - grouped, family-aware splits.
* :mod:`routing.supervision.observations` - raw run normalisation.
* :mod:`routing.supervision.runner` - run candidate configurations.
* :mod:`routing.supervision.pipeline` - build/verify a versioned dataset.

The public entry point is :func:`routing.supervision.pipeline.build_dataset`
and the CLI in ``experiments/routing_supervision.py``.
"""

from routing.supervision.features import (
    FEATURE_SCHEMA_VERSION,
    extract_state_features,
    feature_names,
    feature_vector,
)
from routing.supervision.labels import LABEL_POLICY_VERSION, build_labels
from routing.supervision.splits import grouped_split
from routing.supervision.types import CandidateConfig, RunObservation, TrainingCase

__all__ = [
    "FEATURE_SCHEMA_VERSION",
    "LABEL_POLICY_VERSION",
    "CandidateConfig",
    "RunObservation",
    "TrainingCase",
    "build_labels",
    "build_dataset",
    "extract_state_features",
    "feature_names",
    "feature_vector",
    "grouped_split",
]


def build_dataset(*args, **kwargs):
    """Lazy wrapper so importing the package stays cheap and side-effect free."""
    from routing.supervision.pipeline import build_dataset as _build_dataset

    return _build_dataset(*args, **kwargs)
