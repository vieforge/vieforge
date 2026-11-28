"""User Plan Profiles & Model Capability Gate for VieForge (100% Python stdlib, MIT Core).

Maps user subscription tiers (`free`, `pro`, `ultra`) to safe execution permissions and
preferred high-standard language models so free/weak chat models cannot corrupt core code
while Pro/Ultra users automatically leverage high-reasoning models for complex architecture.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

VALID_PAYLOAD_TYPES = frozenset({"SLOT_FILL", "REGISTRY_UPSERT", "ARCHITECT_PATCH"})


@dataclass(frozen=True)
class UserPlanProfile:
    plan_id: str  # "free" | "pro" | "ultra"
    model_tier: str  # "free_low" | "standard_mid" | "architect_pro"
    mode_name: str  # "SAFE_SLOT_FILL" | "BALANCED_BUILDER" | "ARCHITECT_MAX"
    display_name_vi: str
    allowed_payload_types: tuple[str, ...]
    preferred_chat_models: tuple[str, ...]
    offload_routine_to_local_ollama: bool
    max_files_per_patch: int
    min_healthy_first_pass_pct: float
    guidance_vi: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


USER_PLAN_PRESETS: dict[str, UserPlanProfile] = {
    "free": UserPlanProfile(
        plan_id="free",
        model_tier="free_low",
        mode_name="SAFE_SLOT_FILL",
        display_name_vi="Gói Thường / Miễn Phí (Chế độ Khuôn An Toàn)",
        allowed_payload_types=("SLOT_FILL",),
        preferred_chat_models=("gemini-flash-free", "chatgpt-free", "ollama-qwen2.5:7b"),
        offload_routine_to_local_ollama=True,
        max_files_per_patch=0,
        min_healthy_first_pass_pct=50.0,
        guidance_vi=(
            "Dùng khung chat miễn phí cho dịch thuật, nháp chữ và điền dữ liệu vào khuôn có sẵn. "
            "Khóa quyền sửa code lõi/schema để model nhẹ không làm hỏng dự án."
        ),
    ),
    "pro": UserPlanProfile(
        plan_id="pro",
        model_tier="standard_mid",
        mode_name="BALANCED_BUILDER",
        display_name_vi="Gói Pro / Tiêu Chuẩn Cao (Chế độ Cân Bằng)",
        allowed_payload_types=("SLOT_FILL", "REGISTRY_UPSERT", "ARCHITECT_PATCH"),
        preferred_chat_models=("gemini-pro", "claude-sonnet", "gpt-4o"),
        offload_routine_to_local_ollama=True,
        max_files_per_patch=5,
        min_healthy_first_pass_pct=60.0,
        guidance_vi=(
            "Ưu tiên bật model Pro/Sonnet cho sửa code & cập nhật kho tri thức; "
            "tự đẩy việc lọc thô/tóm tắt về Ollama cục bộ để giữ hạn mức Pro lâu nhất."
        ),
    ),
    "ultra": UserPlanProfile(
        plan_id="ultra",
        model_tier="architect_pro",
        mode_name="ARCHITECT_MAX",
        display_name_vi="Gói Ultra / Chuyên Nghiệp (Chế độ Kiến Trúc Sư Tối Đa)",
        allowed_payload_types=("SLOT_FILL", "REGISTRY_UPSERT", "ARCHITECT_PATCH"),
        preferred_chat_models=("gemini-ultra-thinking", "claude-opus", "o3-pro"),
        offload_routine_to_local_ollama=True,
        max_files_per_patch=20,
        min_healthy_first_pass_pct=70.0,
        guidance_vi=(
            "Ưu tiên model mạnh nhất & ngữ cảnh dài nhất cho thiết kế đa file và phản biện sâu; "
            "vẫn giữ cứng 4 lớp kiểm duyệt bản quyền, biên vật lý và chạy thử khô."
        ),
    ),
}

_TIER_ALIASES: dict[str, str] = {
    "free": "free",
    "free_low": "free",
    "basic": "free",
    "pro": "pro",
    "standard_mid": "pro",
    "standard": "pro",
    "ultra": "ultra",
    "architect_pro": "ultra",
    "max": "ultra",
}


@dataclass(frozen=True)
class CapabilityDecision:
    allowed: bool
    code: str  # "200_OK" | "403_CAPABILITY_DENIED" | "400_INVALID_INPUT"
    plan_id: str
    model_tier: str
    mode_name: str
    payload_type: str
    preferred_models: tuple[str, ...]
    reason: str
    recommendation_vi: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_user_plan(plan_or_tier: str) -> UserPlanProfile:
    key = _TIER_ALIASES.get((plan_or_tier or "").strip().lower())
    if key is None:
        raise ValueError(
            f"Unknown user plan/model_tier '{plan_or_tier}'. "
            "Expected one of: free/free_low, pro/standard_mid, ultra/architect_pro."
        )
    return USER_PLAN_PRESETS[key]


def recommend_model_for_task(plan_or_tier: str, payload_type: str) -> dict[str, Any]:
    """Recommend the optimal model tier and execution mode for a user plan and task type."""
    profile = resolve_user_plan(plan_or_tier)
    ptype = (payload_type or "").strip().upper()
    if ptype == "SLOT_FILL":
        return {
            "plan_id": profile.plan_id,
            "payload_type": ptype,
            "recommended_tier": "tier_0_5_local_or_light_chat",
            "recommended_models": ["ollama-qwen2.5:7b", *profile.preferred_chat_models[-1:]],
            "reason": "Tác vụ điền khuôn/tóm tắt chạy tốt trên Ollama cục bộ hoặc model nhẹ, không cần đốt gói Pro/Ultra.",
        }
    if ptype in ("REGISTRY_UPSERT", "ARCHITECT_PATCH") and ptype not in profile.allowed_payload_types:
        return {
            "plan_id": profile.plan_id,
            "payload_type": ptype,
            "recommended_tier": "blocked_upgrade_or_slot_fill",
            "recommended_models": list(USER_PLAN_PRESETS["pro"].preferred_chat_models),
            "reason": (
                f"Gói '{profile.plan_id}' đang khóa quyền '{ptype}' để chống hỏng dự án. "
                "Hãy chọn model Pro/Ultra hoặc chuyển về khuôn SLOT_FILL an toàn."
            ),
        }
    return {
        "plan_id": profile.plan_id,
        "payload_type": ptype,
        "recommended_tier": profile.model_tier,
        "recommended_models": list(profile.preferred_chat_models),
        "reason": f"Ưu tiên model tiêu chuẩn cao của gói '{profile.plan_id}' để đảm bảo chất lượng đầu ra ngay lần đầu.",
    }


def check_capability(plan_or_tier: str, payload_type: str) -> CapabilityDecision:
    """Enforce Layer-1 write permissions based on user plan / chat model tier."""
    try:
        profile = resolve_user_plan(plan_or_tier)
    except ValueError as exc:
        return CapabilityDecision(
            allowed=False,
            code="400_INVALID_INPUT",
            plan_id="unknown",
            model_tier=str(plan_or_tier),
            mode_name="UNKNOWN",
            payload_type=str(payload_type),
            preferred_models=(),
            reason=str(exc),
            recommendation_vi="Khai báo đúng hạng gói: free (free_low), pro (standard_mid) hoặc ultra (architect_pro).",
        )

    ptype = (payload_type or "").strip().upper()
    if ptype not in VALID_PAYLOAD_TYPES:
        return CapabilityDecision(
            allowed=False,
            code="400_INVALID_INPUT",
            plan_id=profile.plan_id,
            model_tier=profile.model_tier,
            mode_name=profile.mode_name,
            payload_type=ptype,
            preferred_models=profile.preferred_chat_models,
            reason=f"Unsupported payload_type '{payload_type}'.",
            recommendation_vi="Chỉ chấp nhận SLOT_FILL, REGISTRY_UPSERT hoặc ARCHITECT_PATCH.",
        )

    if ptype not in profile.allowed_payload_types:
        return CapabilityDecision(
            allowed=False,
            code="403_CAPABILITY_DENIED",
            plan_id=profile.plan_id,
            model_tier=profile.model_tier,
            mode_name=profile.mode_name,
            payload_type=ptype,
            preferred_models=profile.preferred_chat_models,
            reason=(
                f"403_CAPABILITY_DENIED: model_tier='{profile.model_tier}' (plan='{profile.plan_id}') "
                f"is not allowed to submit '{ptype}' payloads."
            ),
            recommendation_vi=(
                f"Khung chat gói '{profile.plan_id}' chỉ được phép điền khuôn an toàn (SLOT_FILL). "
                "Để chạy sửa code/kho tri thức, hãy chuyển sang model gói Pro/Ultra."
            ),
        )

    return CapabilityDecision(
        allowed=True,
        code="200_OK",
        plan_id=profile.plan_id,
        model_tier=profile.model_tier,
        mode_name=profile.mode_name,
        payload_type=ptype,
        preferred_models=profile.preferred_chat_models,
        reason="Capability check passed.",
        recommendation_vi=profile.guidance_vi,
    )


def evaluate_chat_quality_health(first_pass_rate_pct: float, plan_or_tier: str = "pro") -> dict[str, Any]:
    """Warn if an active chat bridge produces too many invalid payloads for its declared plan."""
    profile = resolve_user_plan(plan_or_tier)
    healthy = float(first_pass_rate_pct) >= profile.min_healthy_first_pass_pct
    if healthy:
        return {
            "healthy": True,
            "status": "OK",
            "plan_id": profile.plan_id,
            "first_pass_rate_pct": round(float(first_pass_rate_pct), 2),
            "threshold_pct": profile.min_healthy_first_pass_pct,
            "advice_vi": f"Chất lượng khung chat đạt chuẩn cho gói {profile.plan_id.upper()}.",
        }
    return {
        "healthy": False,
        "status": "LOW_QUALITY_WARNING",
        "plan_id": profile.plan_id,
        "first_pass_rate_pct": round(float(first_pass_rate_pct), 2),
        "threshold_pct": profile.min_healthy_first_pass_pct,
        "advice_vi": (
            f"Cảnh báo: tỷ lệ đạt chuẩn lần đầu ({first_pass_rate_pct:.1f}%) thấp hơn ngưỡng "
            f"{profile.min_healthy_first_pass_pct:.0f}% của gói {profile.plan_id.upper()}. "
            "Hãy kiểm tra xem cửa sổ chat có đang chọn nhầm model thường/yếu không, hoặc tạm hạ về chế độ Khuôn An Toàn."
        ),
    }
