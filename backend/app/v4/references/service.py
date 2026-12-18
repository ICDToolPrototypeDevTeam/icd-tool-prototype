# -*- coding: utf-8 -*-
"""Public service entrypoints (role A): parse_inputs and resolve."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from app.v4.models import HLROutput
from app.v4.profiles.base import ControllerProfile

from . import PARSE_VERSION, PROMPT_VERSION, RESOLVE_VERSION, SCHEMA_VERSION
from .attachments_parse import parse_attachments
from .main_parse import parse_main_document
from .models import BundleInvalid
from .options import normalize_options
from .provenance import build_anchors


def _bundle(
    documents: list[dict],
    anchors: list[dict],
    blocks: list[dict],
    warnings: list[dict],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "versions": {
            "schema_version": SCHEMA_VERSION,
            "parse": PARSE_VERSION,
            "resolve": RESOLVE_VERSION,
            "prompt": PROMPT_VERSION,
        },
        "documents": documents,
        "anchors": anchors,
        "blocks": blocks,
        "warnings": warnings,
    }


def parse_inputs(
    *,
    hlr_path: Path,
    profile: ControllerProfile,
    attachments: list[dict],
    options: dict | None,
    check_cancel: Callable[[], None],
) -> tuple[HLROutput, dict]:
    """Parse the main HLR document and approved attachments exactly once.

    Returns the baseline ``HLROutput`` (post-hook) and a JSON-serializable
    bundle.  Main-document parse errors propagate; attachment failures are
    isolated into document statuses/warnings.  ``enabled=false`` is a
    defensive path that parses only the main document and returns an empty
    blocks/anchors skeleton.
    """
    opts = normalize_options(options)
    check_cancel()
    if not opts.enabled:
        main = parse_main_document(
            hlr_path, profile, opts, check_cancel, extract_blocks=False
        )
        bundle = _bundle([main.document_info.to_dict()], [], [], [])
        return main.hlr_out, bundle

    main = parse_main_document(
        hlr_path, profile, opts, check_cancel, extract_blocks=True
    )
    documents = [main.document_info.to_dict()]
    blocks = list(main.blocks)
    warnings = list(main.warnings)

    if opts.cross_document and attachments:
        att_result = parse_attachments(attachments, opts, check_cancel)
        documents.extend(d.to_dict() for d in att_result.documents)
        blocks.extend(att_result.blocks)
        warnings.extend(att_result.warnings)

    anchors = build_anchors(
        main.hlr_out,
        main.locations,
        main.pre_hook_contents,
        blocks,
    )
    bundle = _bundle(documents, anchors, blocks, warnings)
    check_cancel()
    return main.hlr_out, bundle


def resolve(
    *,
    hlr_out: HLROutput,
    bundle: dict,
    options: dict | None,
    invoke: Callable[..., dict] | None = None,
    check_cancel: Callable[[], None],
) -> dict:
    """Resolve references for every requirement using only hlr_out + bundle."""
    from .resolver import Resolver

    opts = normalize_options(options)
    if not isinstance(bundle, dict):
        raise BundleInvalid("bundle must be a mapping")
    missing_keys = [
        key
        for key in ("schema_version", "documents", "anchors", "blocks", "warnings")
        if key not in bundle
    ]
    if missing_keys:
        raise BundleInvalid(
            f"bundle missing required key(s): {', '.join(missing_keys)}"
        )
    if bundle.get("schema_version") != SCHEMA_VERSION:
        raise BundleInvalid(
            f"unsupported bundle schema_version: {bundle.get('schema_version')!r}"
        )
    check_cancel()
    return Resolver(
        hlr_out=hlr_out,
        bundle=bundle,
        options=opts,
        invoke=invoke,
        check_cancel=check_cancel,
    ).resolve_all()
