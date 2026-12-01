"""植被恢复领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

与外站核验包联动：当恢复记录通过 ``verification_plot_code`` 关联核验地块时，
「确认验收 / 全面验收」不再直接流转状态，而是核对外站核验包内该地块的
实际签认面积——未完整签认不得验收，通过后把结果回填栖息地评估接续办理记录。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.verification_service import VerificationError, verification_service


class RestorationService(BaseModuleService):
    MODULE = "restoration"
    ENTITY = "恢复记录"
    OPERATION_TERM = "确认验收"
    LIST_FIELDS = ["恢复区域", "恢复面积", "种植物种", "存活率", "实施日期", "养护人员", "恢复状态", "备注说明"]
    REQUIRED_FIELDS = ["恢复区域", "恢复面积", "种植物种"]
    STATUS_ORDER = ["草稿", "实施中", "待验收", "已验收"]
    ACTION_RULES = {"确认验收": "已验收", "补种调整": "实施中", "全面验收": "已验收"}
    NEGATIVE_ACTIONS = []

    VERIFICATION_ACCEPT_ACTIONS = {"确认验收", "全面验收"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        linked_plot = entry.get("verification_plot_code")
        if action in self.VERIFICATION_ACCEPT_ACTIONS and linked_plot:
            operator = getattr(payload, "operator", None) or entry.get("养护人员") or "植被恢复组"
            try:
                acceptance, duplicate, _log = verification_service.accept_restoration(
                    restoration_id=entry_id,
                    plot_code=str(linked_plot),
                    operator=str(operator),
                    remark=getattr(payload, "remark", None),
                )
            except VerificationError as exc:
                # 业务规则不满足（如地块仍待补测、无完整签认）：返回 ok=False，由路由层包装
                return None, exc.message
            refreshed = self.get_entry(entry_id) or entry
            scope = (
                f"核验包 {acceptance['package_code']} 地块 {acceptance['plot_name']} "
                f"按出件边界 {acceptance['pinned_boundary_version']} 实际签认 "
                f"{acceptance['signed_verifiable_area_mu']:g} 亩，办理{acceptance['result']} "
                f"{acceptance['accepted_area_mu']:g} 亩"
            )
            if acceptance.get("boundary_scope_note"):
                scope += f"；{acceptance['boundary_scope_note']}"
            tail = "（重复办理，返回原验收结果）" if duplicate else "；验收结果已回填栖息地评估接续办理记录"
            return refreshed, f"植被恢复确认验收完成：{scope}{tail}"

        return super().run_action(entry_id, action, payload)
