"""Engine and team-collaboration bridges (Unreal DataValidation, PR comments & webhooks)."""

from __future__ import annotations

from blendgate.bridges.unreal_validation import (
    merge_unreal_into_report,
    parse_unreal_validation_log,
    run_unreal_data_validation,
)
from blendgate.bridges.vlm_judge import (
    DEFAULT_VLM_MODELS,
    RECOMMENDED_VLM_MODELS,
    SUPPORTED_VLM_PROVIDERS,
    VALID_REASONING_EFFORTS,
    build_vlm_request,
    merge_vlm_into_report,
    run_vlm_visual_judge,
)
from blendgate.bridges.webhooks import (
    SUPPORTED_PROVIDERS,
    build_webhook_payload,
    format_pr_comment_markdown,
    send_webhook_notification,
)

__all__ = [
    "DEFAULT_VLM_MODELS",
    "RECOMMENDED_VLM_MODELS",
    "SUPPORTED_PROVIDERS",
    "SUPPORTED_VLM_PROVIDERS",
    "VALID_REASONING_EFFORTS",
    "build_vlm_request",
    "build_webhook_payload",
    "format_pr_comment_markdown",
    "merge_unreal_into_report",
    "merge_vlm_into_report",
    "parse_unreal_validation_log",
    "run_unreal_data_validation",
    "run_vlm_visual_judge",
    "send_webhook_notification",
]
