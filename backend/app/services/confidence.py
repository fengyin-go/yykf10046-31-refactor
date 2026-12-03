"""置信度规则领域服务：与预测结果共用确认契约，撤回规则时凭统一回执办理分流通知。"""
from __future__ import annotations

from typing import Any

from app.services import confirmation
from app.services.base import BaseModuleService
from app.store import store


class ConfidenceService(BaseModuleService):
    MODULE = "confidence"
    ENTITY = "置信度规则"
    OPERATION_TERM = "确认规则"
    ACTION_HOLD = None
    LIST_FIELDS = ["规则名称", "最低阈值", "适用类别", "处理动作", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["规则名称", "最低阈值", "适用类别"]
    STATUS_ORDER = confirmation.STATUS_ORDER
    ACTION_RULES = confirmation.action_rules("确认规则")
    NEGATIVE_ACTIONS = confirmation.NEGATIVE_ACTIONS

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == confirmation.WITHDRAW_ACTION:
            # 撤回规则需在同一事务里核对预测回执并办理分流通知
            with store.edit(self.MODULE, confirmation.REVIEW_MODULE):
                return self._run_action(entry_id, action)
        return super().run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super()._run_action(entry_id, action)
        if entry is not None and action == confirmation.WITHDRAW_ACTION:
            confirmation.revoke_routing_for_rule(entry)
        return entry, message
