"""预测结果领域服务：确认动作的分数判定、异常标记与分流通知由确认共用组件统一办理。"""
from __future__ import annotations

from typing import Any

from app.services import confirmation
from app.services.base import BaseModuleService
from app.store import store


class PredictionService(BaseModuleService):
    MODULE = "prediction"
    ENTITY = "预测结果"
    OPERATION_TERM = "确认预测"
    LIST_FIELDS = ["案例编号", "预测类别", "置信度", "模型版本", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["案例编号", "预测类别", "置信度"]
    STATUS_ORDER = confirmation.STATUS_ORDER
    ACTION_RULES = confirmation.action_rules("确认预测")
    NEGATIVE_ACTIONS = confirmation.NEGATIVE_ACTIONS

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 确认动作在同一事务里读取规则、写预测并办理分流通知，
        # 重试或迟到的规则回包不会让同一预测多进一个待办。
        with store.edit(self.MODULE, confirmation.REVIEW_MODULE):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        verdict = None
        if target == confirmation.CONFIRM_TARGET:
            verdict = confirmation.judge_confidence(entry.get("置信度", 100))
        confirmation.apply_confirmation(
            entry,
            self.MODULE,
            action,
            target,
            negative_actions=self.NEGATIVE_ACTIONS,
            terminal_status=self.STATUS_ORDER[-1],
            verdict=verdict,
            mark_negative=False,
        )
        if verdict is not None and verdict["abnormal"]:
            confirmation.ensure_review_notification(entry, entry["confirmation"])
        return entry, f"{self.ENTITY}已{action}"
