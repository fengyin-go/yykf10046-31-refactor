# -*- coding: utf-8 -*-
"""确认共用组件验收：固定阈值与置信度下核对确认字段、回执、分流与并发口径。

运行：cd backend && .venv/bin/python tests/verify_confirmation.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading

BASE = os.path.dirname(os.path.abspath(__file__))
os.environ["WORKBENCH_DB"] = os.path.join(
    tempfile.mkdtemp(prefix="workbench-verify-"), "verify.sqlite3"
)
sys.path.insert(0, os.path.dirname(BASE))  # backend/

from app.services import service_for  # noqa: E402
from app.store import store  # noqa: E402

prediction = service_for("prediction")
confidence = service_for("confidence")
review = service_for("review")
case = service_for("case")

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS {name}")
    else:
        failures.append(name)
        print(f"  FAIL {name} {detail}")


def register(service, values):
    entry, missing = service.create_entry(values)
    assert not missing, missing
    return entry


def confirm_rule(threshold, name):
    rule = register(
        confidence,
        {"规则名称": name, "最低阈值": str(threshold), "适用类别": "全部", "处理动作": "人工复核"},
    )
    entry, msg = confidence.run_action(rule["id"], "确认规则")
    assert entry is not None, msg
    return entry


def register_prediction(case_no, conf):
    return register(
        prediction,
        {
            "案例编号": case_no,
            "预测类别": "类别A",
            "置信度": str(conf),
            "模型版本": "v1",
            "负责人": "分析员甲",
        },
    )


def reviews_for(case_no):
    return [r for r in store.rows("review") if str(r.get("预测编号")) == case_no]


def prediction_row(case_no):
    return next(r for r in store.rows("prediction") if r.get("案例编号") == case_no)


print("T1 固定阈值与置信度：对照重构前后的确认字段和状态")
rule60 = confirm_rule(60, "固定阈值60")


def reference_abnormal(conf, rules):
    """重构前确认分支的分数判定口径（有效数值数据）。"""
    score = float(conf)
    for rule in rules:
        if rule.get("status") != "已确认":
            continue
        try:
            threshold = float(rule.get("最低阈值", 50))
        except (TypeError, ValueError):
            continue
        if score < threshold:
            return True
    return False


for i, conf in enumerate([0, 30, 59, 60, 61, 100]):
    pred = register_prediction(f"T1-{i:03d}", conf)
    entry, msg = prediction.run_action(pred["id"], "确认预测")
    expected = reference_abnormal(conf, store.rows("confidence"))
    check(
        f"T1 确认状态 conf={conf}",
        entry["status"] == "已确认" and entry["pending"] is False,
        f"status={entry['status']} pending={entry['pending']}",
    )
    check(
        f"T1 异常标记 conf={conf}",
        entry["abnormal"] == expected,
        f"got {entry['abnormal']} want {expected}",
    )
    receipt = entry.get("confirmation")
    check(f"T1 回执在场 conf={conf}", isinstance(receipt, dict))
    check(
        f"T1 回执阈值 conf={conf}",
        receipt["threshold"] == 60.0 and receipt["rule_id"] == rule60["id"],
        str(receipt),
    )
    check(
        f"T1 回执复算 conf={conf}",
        (receipt["confidence"] < receipt["threshold"]) == receipt["abnormal"] == expected,
    )
    check(f"T1 成功响应 conf={conf}", msg == "预测结果已确认预测", msg)

# 分流通知：低置信度进待办，达标不进
low = reviews_for("T1-000")
check(
    "T1 低置信度分流通知",
    len(low) == 1 and low[0]["status"] == "草稿" and low[0]["pending"] is True,
    str(low),
)
check("T1 达标不分流", reviews_for("T1-003") == [])

# 基类模块口径不变
c1 = register(case, {"案例描述": "对照1", "收集渠道": "手工", "收件日期": "2026-12-01"})
e1, m1 = case.run_action(c1["id"], "登记案例")
check(
    "T1 基类确认口径",
    e1["status"] == "已确认" and e1["pending"] is False and e1["abnormal"] is False,
)
c2 = register(case, {"案例描述": "对照2", "收集渠道": "手工", "收件日期": "2026-12-02"})
e2, m2 = case.run_action(c2["id"], "撤回记录")
check(
    "T1 基类撤回口径",
    e2["status"] == "已撤回" and e2["pending"] is False and e2["abnormal"] is True,
)
# 预测模块提交确认/撤回记录不动异常标记（原口径）
px = register_prediction("T1-X", 10)
ex, _ = prediction.run_action(px["id"], "提交确认")
check(
    "T1 预测提交确认不动异常标记",
    ex["status"] == "待确认" and ex["pending"] is True and ex["abnormal"] is False,
)

print("T2 阈值切换后查看旧回执，原阈值与异常标记仍可复算")
receipt_before = dict(prediction_row("T1-001")["confirmation"])
rule20 = confirm_rule(20, "固定阈值20")
confidence.run_action(rule60["id"], "撤回记录")
receipt_after = prediction_row("T1-001")["confirmation"]
check("T2 旧回执保留", receipt_after == receipt_before, str(receipt_after))
check(
    "T2 原阈值与异常标记可复算",
    receipt_after["threshold"] == 60.0
    and (receipt_after["confidence"] < receipt_after["threshold"]) is True
    and receipt_after["abnormal"] is True,
)

print("T4 置信度页撤回两笔分流里的规则")
rule55 = confirm_rule(55, "固定阈值55")
pa = register_prediction("T4-A", 40)
prediction.run_action(pa["id"], "确认预测")
pb = register_prediction("T4-B", 41)
prediction.run_action(pb["id"], "确认预测")
na = reviews_for("T4-A")[0]
nb = reviews_for("T4-B")[0]
review.run_action(nb["id"], "提交确认")  # 领取第二笔
confidence.run_action(rule55["id"], "撤回记录")
na2 = reviews_for("T4-A")[0]
nb2 = reviews_for("T4-B")[0]
check(
    "T4 未领取项撤销",
    na2["status"] == "已撤回" and na2["pending"] is False,
    f"status={na2['status']} pending={na2['pending']}",
)
check(
    "T4 已领项保留",
    nb2["status"] == "待确认" and nb2["pending"] is True,
    f"status={nb2['status']} pending={nb2['pending']}",
)
check(
    "T4 已领项保留可办回执",
    isinstance(nb2.get("confirmation"), dict) and nb2["confirmation"]["threshold"] == 55.0,
    str(nb2.get("confirmation")),
)
check("T4 已领项受理身份不变", nb2.get("负责人") == "分析员甲", str(nb2.get("负责人")))
e4, m4 = review.run_action(nb2["id"], "确认复核")
check("T4 已领项可继续办理", e4 is not None and e4["status"] == "已确认", m4)

print("T3 规则撤回与已领复核的重试并行")
for round_no in range(10):
    rule = confirm_rule(70, f"并行阈值70-{round_no}")
    pred = register_prediction(f"T3-{round_no}", 50)
    prediction.run_action(pred["id"], "确认预测")
    notif = reviews_for(f"T3-{round_no}")[0]
    review.run_action(notif["id"], "提交确认")  # 已领取
    errors: list[Exception] = []

    def withdraw():
        try:
            confidence.run_action(rule["id"], "撤回记录")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def retry():
        try:
            review.run_action(notif["id"], "确认复核")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=withdraw), threading.Thread(target=retry)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(f"T3-{round_no} 并行无异常", not errors, str(errors))
    notifs = reviews_for(f"T3-{round_no}")
    check(f"T3-{round_no} 只有一份通知", len(notifs) == 1, f"count={len(notifs)}")
    check(
        f"T3-{round_no} 保留一份有效已办状态",
        notifs[0]["status"] == "已确认" and notifs[0]["pending"] is False,
        f"status={notifs[0]['status']}",
    )

print("T3R 规则撤回与预测确认重试并行（未领取通知）")
confidence.run_action(rule20["id"], "撤回记录")  # 清场：此后每轮只有一条已确认规则
for round_no in range(10):
    rule = confirm_rule(80, f"并行阈值80-{round_no}")
    pred = register_prediction(f"T3R-{round_no}", 10)
    prediction.run_action(pred["id"], "确认预测")
    errors = []

    def withdraw2():
        try:
            confidence.run_action(rule["id"], "撤回记录")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def retry2():
        try:
            prediction.run_action(pred["id"], "确认预测")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=withdraw2), threading.Thread(target=retry2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(f"T3R-{round_no} 并行无异常", not errors, str(errors))
    notifs = reviews_for(f"T3R-{round_no}")
    open_notifs = [n for n in notifs if n["status"] != "已撤回"]
    check(
        f"T3R-{round_no} 不多进一个待办",
        len(notifs) == 1 and not open_notifs,
        f"total={len(notifs)} open={len(open_notifs)}",
    )

print("T5 确认重试幂等与回执核对")
rule65 = confirm_rule(65, "幂等阈值65")
p5 = register_prediction("T5-I", 10)
prediction.run_action(p5["id"], "确认预测")
prediction.run_action(p5["id"], "确认预测")  # 中断后接着办理的重试
notifs5 = reviews_for("T5-I")
check(
    "T5 重试不多进待办",
    len(notifs5) == 1 and notifs5[0]["status"] == "草稿",
    f"count={len(notifs5)}",
)
receipt5 = prediction_row("T5-I")["confirmation"]
check(
    "T5 回执记录上一次确认的实际阈值",
    receipt5["seq"] == 2 and receipt5["threshold"] == 65.0 and receipt5["abnormal"] is True,
    str(receipt5),
)
# 迟到的规则回包：规则更正后重试，回执反映实际使用的阈值
confidence.run_action(rule65["id"], "撤回记录")
rule90 = confirm_rule(90, "更正阈值90")
prediction.run_action(p5["id"], "确认预测")
receipt6 = prediction_row("T5-I")["confirmation"]
check(
    "T5 规则更正后回执为最新实际阈值",
    receipt6["seq"] == 3 and receipt6["threshold"] == 90.0 and receipt6["rule_id"] == rule90["id"],
    str(receipt6),
)

print()
if failures:
    print(f"共 {len(failures)} 项未通过：{failures}")
    sys.exit(1)
print("全部验收项通过")
