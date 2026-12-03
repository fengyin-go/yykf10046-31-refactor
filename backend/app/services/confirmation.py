"""确认共用组件：动作契约、分数判定、异常标记与统一确认回执。

预测结果与置信度规则两处消费同一份确认契约；
登记内容、成功响应与公开响应保持原样，分流口径沿用原规则。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# —— 原动作契约：一份定义，预测结果与置信度规则两处消费 ——
STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
CONFIRM_TARGET = "已确认"
SUBMIT_ACTION = "提交确认"
WITHDRAW_ACTION = "撤回记录"
NEGATIVE_ACTIONS = [WITHDRAW_ACTION]

PREDICTION_MODULE = "prediction"
CONFIDENCE_MODULE = "confidence"
REVIEW_MODULE = "review"

UNCLAIMED_STATUS = STATUS_ORDER[0]   # 草稿：分流通知尚未领取
WITHDRAWN_STATUS = STATUS_ORDER[-1]  # 已撤回


def action_rules(confirm_action: str) -> dict[str, str]:
    """原动作契约：模块确认动作、提交确认、撤回记录到目标状态的映射。"""
    return {
        confirm_action: CONFIRM_TARGET,
        SUBMIT_ACTION: "待确认",
        WITHDRAW_ACTION: WITHDRAWN_STATUS,
    }


def _parse_number(value: Any, default: float | None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def judge_confidence(
    confidence: Any,
    rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """分数判定：置信度低于任一已确认规则的最低阈值即异常（原分流口径）。

    原口径逐条比对已确认规则，等价于取其中的最高阈值；
    缺失阈值沿用原默认值 50，无法解析的阈值不参与判定。
    返回统一判定：实际采用的阈值、来源规则与异常标记。
    """
    if rules is None:
        rules = store.rows(CONFIDENCE_MODULE)
    score = _parse_number(confidence, 100.0)
    threshold: float | None = None
    rule_id: Any = None
    for rule in rules:
        if rule.get("status") != CONFIRM_TARGET:
            continue
        value = _parse_number(rule.get("最低阈值", 50), None)
        if value is None:
            continue
        if threshold is None or value > threshold:
            threshold = value
            rule_id = rule.get("id")
    return {
        "confidence": score,
        "threshold": threshold,
        "rule_id": rule_id,
        "abnormal": threshold is not None and score < threshold,
    }


def build_receipt(
    module: str,
    entry: dict[str, Any],
    action: str,
    target: str,
    verdict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """统一确认回执：记录本次确认实际使用的阈值与异常标记，供事后核对。"""
    seq = 1
    current = entry.get("confirmation")
    if isinstance(current, dict):
        seq = int(current.get("seq", 0) or 0) + 1
    return {
        "receipt_id": f"CFM-{module}-{entry.get('id')}-{seq}",
        "seq": seq,
        "module": module,
        "entry_id": entry.get("id"),
        "action": action,
        "target": target,
        "abnormal": bool(verdict["abnormal"]) if verdict else False,
        "confidence": verdict.get("confidence") if verdict else None,
        "threshold": verdict.get("threshold") if verdict else None,
        "rule_id": verdict.get("rule_id") if verdict else None,
    }


def apply_confirmation(
    entry: dict[str, Any],
    module: str,
    action: str,
    target: str,
    *,
    negative_actions: list[str],
    terminal_status: str = WITHDRAWN_STATUS,
    verdict: dict[str, Any] | None = None,
    mark_negative: bool = True,
) -> None:
    """统一确认写入口径：状态、待办、异常标记，确认动作附统一回执。

    携带分数判定时按原预测口径：低于阈值才把异常标记录真，其余保持原值；
    否则按原基类口径：负向动作置异常标记。
    """
    entry["status"] = target
    entry["pending"] = target not in (CONFIRM_TARGET, terminal_status)
    if verdict is not None:
        if verdict["abnormal"]:
            entry["abnormal"] = True
    elif mark_negative:
        entry["abnormal"] = action in negative_actions
    if target == CONFIRM_TARGET:
        entry["confirmation"] = build_receipt(module, entry, action, target, verdict)


def ensure_review_notification(
    pred_entry: dict[str, Any],
    receipt: dict[str, Any],
) -> tuple[dict[str, Any] | None, bool]:
    """低置信度分流：同一预测只保留一份有效待复核通知，重试不重复进待办。"""
    case_no = str(pred_entry.get("案例编号", ""))
    if not case_no:
        return None, False
    reviews = store.rows(REVIEW_MODULE)
    for row in reviews:
        if str(row.get("预测编号", "")) == case_no and row.get("status") != WITHDRAWN_STATUS:
            return row, False
    new_id = max((int(row.get("id", 0)) for row in reviews), default=0) + 1
    entry = {
        "id": new_id,
        "预测编号": case_no,
        "复核人员": "",
        "复核意见": "",
        "最终类别": pred_entry.get("预测类别", ""),
        "登记编号": f"REVI-{new_id:04d}",
        "负责人": pred_entry.get("负责人", ""),
        "附注": "低置信度自动分流",
        "status": UNCLAIMED_STATUS,
        "pending": True,
        "abnormal": False,
        "confirmation": receipt,
    }
    reviews.append(entry)
    return entry, True


def revoke_routing_for_rule(rule_entry: dict[str, Any]) -> list[dict[str, Any]]:
    """规则撤回：凭统一确认回执撤回未领取且已失去资格的分流通知。

    已领项按原受理身份继续或退回，保留可办回执，不在此处改动。
    """
    rule_id = rule_entry.get("id")
    rules = store.rows(CONFIDENCE_MODULE)
    predictions = store.rows(PREDICTION_MODULE)
    reviews = store.rows(REVIEW_MODULE)
    revoked = []
    for pred in predictions:
        receipt = pred.get("confirmation")
        if not isinstance(receipt, dict):
            continue
        if receipt.get("rule_id") != rule_id or not receipt.get("abnormal"):
            continue
        verdict = judge_confidence(receipt.get("confidence"), rules)
        if verdict["abnormal"]:
            continue  # 仍有已确认规则支撑分流资格
        case_no = str(pred.get("案例编号", ""))
        for row in reviews:
            if str(row.get("预测编号", "")) != case_no:
                continue
            if row.get("status") != UNCLAIMED_STATUS:
                continue  # 已领项保留可办回执，按原受理身份继续或退回
            row["status"] = WITHDRAWN_STATUS
            row["pending"] = False
            row["abnormal"] = True
            row["revoked_by"] = {
                "module": CONFIDENCE_MODULE,
                "id": rule_id,
                "receipt_id": receipt.get("receipt_id"),
            }
            revoked.append(row)
    return revoked
