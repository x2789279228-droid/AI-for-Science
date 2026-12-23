"""V1 校验总线包：统一的「产物 → 论断 → 证据」契约与证据清单。

对外入口（纵向拓展方针 V1）：
- bus.verify_artifact / seal_artifact：产物校验 + 清单落库；
- manifest.build_manifest：确定性证据清单（重放 hash 一致）；
- models.ClaimContract：论断契约（verify.py 字典的固定视图）。
"""
from .bus import artifact_manifest, seal_artifact, verify_artifact, with_record
from .manifest import MANIFEST_VERSION, build_manifest, manifest_fingerprint, text_sha256
from .models import ARTIFACT_TYPES, CLAIM_STATUSES, ClaimContract, VerificationResult

__all__ = [
    "ARTIFACT_TYPES", "CLAIM_STATUSES", "MANIFEST_VERSION",
    "ClaimContract", "VerificationResult",
    "artifact_manifest", "build_manifest", "manifest_fingerprint",
    "seal_artifact", "text_sha256", "verify_artifact", "with_record",
]
