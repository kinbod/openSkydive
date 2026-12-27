"""AI exploratory and configured-case web testing built on the bridge.

The modules here are desktop-agnostic: a BrowserApp adapter performs real GUI actions, an
AiActor performs free-form instructions and visual judgments, and this package models YAML
test cases, resolves locators, runs cases, explores with a charter, and builds/upload reports.
"""

from .case_model import (
    CaseValidationError,
    Check,
    Locator,
    Step,
    TestCase,
    dump_case,
    dump_cases,
    load_case,
    load_cases,
    substitute,
)
from .explore import Budget, Brain, BrainDecision, Charter, Explorer, ExplorationResult
from .report import LocalArtifactStore, ReportBuilder, ReportQueue, Uploader

__all__ = [
    "Brain",
    "BrainDecision",
    "Budget",
    "CaseValidationError",
    "Charter",
    "Check",
    "ExplorationResult",
    "Explorer",
    "LocalArtifactStore",
    "Locator",
    "ReportBuilder",
    "ReportQueue",
    "Step",
    "TestCase",
    "Uploader",
    "dump_case",
    "dump_cases",
    "load_case",
    "load_cases",
    "substitute",
]
