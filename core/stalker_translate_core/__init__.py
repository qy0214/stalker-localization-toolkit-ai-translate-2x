# -*- coding: utf-8 -*-
"""共享翻译核心。"""
from .assets import AssetBundle, pipeline_fingerprint, resolve_asset_root, sha256_file
from .domain import (
    Budget,
    JobSpec,
    JobState,
    JobStatus,
    QualityIssue,
    TokenUsage,
    TranslationRequest,
    TranslationResult,
)
from .formats import (
    FormatRegistry,
    detect_format,
    parse_document,
    render_document,
    translate_document,
    translate_file,
    validate_document_data,
)
from .glossary import (
    GlossaryIndex,
    UserGlossaryStore,
    flatten_glossary,
    glossary_hint_block,
    layer_counts,
    load_glossary_json,
    load_termbase_document,
    session_category,
    session_term_shape,
)
from .mcp import PROTOCOL_VERSION, SERVER_INSTRUCTIONS, TOOL_DEFINITIONS, tool_result
from .offline_job import OfflineTranslationJob
from .termbase import Termbase
from .pipeline import (
    InfrastructureError,
    OutputTruncated,
    _has_translatable_text,
    budget_max_tokens,
    detect_text_lang,
    runtime_tokens_match,
    semantic_role_issues,
)
from .ports import (
    AuditSinkPort,
    CancellationTokenPort,
    GlossaryPort,
    ParserPort,
    ProviderPort,
    ProjectRepositoryPort,
    TextProviderPort,
    TextRepositoryPort,
    UsageSinkPort,
)
from .quality import evaluate_lqa, gate_lqa, render_junit, render_sarif
from .single_text import SingleTextPipeline
from .table import TablePipeline

__all__ = [
    "AssetBundle",
    "AuditSinkPort",
    "Budget",
    "CancellationTokenPort",
    "FormatRegistry",
    "GlossaryIndex",
    "GlossaryPort",
    "JobSpec",
    "JobState",
    "JobStatus",
    "OfflineTranslationJob",
    "InfrastructureError",
    "OutputTruncated",
    "ParserPort",
    "ProjectRepositoryPort",
    "PROTOCOL_VERSION",
    "ProviderPort",
    "QualityIssue",
    "SERVER_INSTRUCTIONS",
    "SingleTextPipeline",
    "TablePipeline",
    "Termbase",
    "TextProviderPort",
    "TextRepositoryPort",
    "TOOL_DEFINITIONS",
    "TokenUsage",
    "TranslationRequest",
    "TranslationResult",
    "UsageSinkPort",
    "UserGlossaryStore",
    "_has_translatable_text",
    "budget_max_tokens",
    "detect_format",
    "detect_text_lang",
    "evaluate_lqa",
    "flatten_glossary",
    "gate_lqa",
    "glossary_hint_block",
    "layer_counts",
    "load_glossary_json",
    "load_termbase_document",
    "parse_document",
    "pipeline_fingerprint",
    "render_document",
    "render_junit",
    "render_sarif",
    "resolve_asset_root",
    "runtime_tokens_match",
    "semantic_role_issues",
    "session_category",
    "session_term_shape",
    "sha256_file",
    "tool_result",
    "translate_document",
    "translate_file",
    "validate_document_data",
]

__version__ = "1.0.3"
