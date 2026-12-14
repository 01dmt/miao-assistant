#!/usr/bin/env python3
"""Verify notification blocks and delivery counts from an existing isolated run."""

from collections import Counter
import json
from pathlib import Path
import re
import sys


evidence = Path(sys.argv[1])
checks = []


def load(relative):
    return json.loads((evidence / relative).read_text())


def check(case, actual, expected):
    checks.append({"case": case, "pass": actual == expected, "actual": actual, "expected": expected})


def roi_fields(line):
    fields = re.findall(r"(直通车ROI|人群ROI|全站ROI|综合ROI|(?<!\S)ROI)\s+(—|-?\d+\.\d{2})(?!\d)", line)
    return dict(fields)


def entitled(lines, prefixes):
    return next((line for line in lines if line.strip().startswith(prefixes)), "")


def roi_blocks(case, daily, hourly, expected):
    _, total, body, _ = daily
    _, _, hourly_body, _ = hourly
    blocks = {
        "日报汇总": total,
        "日报商品明细": entitled(body.splitlines(), "付费"),
        "小时增量": entitled(hourly_body.splitlines(), "本时 ▸ 花费"),
        "小时今日": entitled(hourly_body.splitlines(), "今日 ▸ GMV"),
    }
    for name, line in blocks.items():
        key = "综合ROI" if name == "日报商品明细" else "ROI"
        roi, search, crowd = expected[name]
        parsed = roi_fields(line)
        if name.startswith("小时"):
            check(f"{case}-{name}", parsed, {"ROI": roi})
        else:
            check(f"{case}-{name}", {"line": bool(line), "total": parsed.get(key),
                                    "search": parsed.get("直通车ROI"), "crowd": parsed.get("人群ROI")},
                  {"line": True, "total": roi, "search": search, "crowd": crowd})
        checks[-1]["evidence_line"] = line


backend = load("reports/backend.json")
standard = ("2.50", "4.00", "1.00")
rounding = ("3.13", "3.13", "—")
partial = ("—", "4.00", "—")
unknown = ("—", "—", "—")
zero = ("0.00", "0.00", "0.00")
for case, common in (("normal", standard), ("rounding", rounding),
                     ("zero_spend", unknown), ("zero_attribution", zero),
                     ("missing_one_field", partial), ("missing_field", unknown),
                     ("gap", standard), ("cross_source", standard)):
    scenario = backend[case]
    blocks = dict.fromkeys(("日报汇总", "日报商品明细", "小时增量", "小时今日"), common)
    if case in ("gap", "cross_source"):
        blocks["小时增量"] = rounding
    roi_blocks(case, scenario["daily_message"], scenario["hourly_message"], blocks)

for case in ("missing_ad", "unknown_mapping"):
    text = backend[case]["hourly_message"][2].splitlines()
    for label, prefix in (("小时增量", "本时 ▸ 花费"), ("小时今日", "今日 ▸ GMV")):
        line = entitled(text, prefix)
        check(f"{case}-{label}-未知", {"line": bool(line), "totals": roi_fields(line)},
              {"line": True, "totals": {"ROI": "—"}})
        checks[-1]["evidence_line"] = line

_, total, body, _ = backend["missing_ad"]["daily_message"]
check("missing_ad-日报汇总-未知", roi_fields(total), {"ROI": "—"})
detail = entitled(body.splitlines(), "付费")
check("missing_ad-日报商品明细-未知", roi_fields(detail),
      {"综合ROI": "—", "直通车ROI": "—", "人群ROI": "—", "全站ROI": "—"})
_, total, body, _ = backend["shared_plan"]["daily_message"]
check("shared_plan-日报汇总-已知", roi_fields(total), {"ROI": "2.50", "直通车ROI": "4.00", "人群ROI": "1.00"})
check("shared_plan-两商品明细-均未知", [roi_fields(line) for line in body.splitlines()
                                       if line.strip().startswith("付费")],
      [{"综合ROI": "—", "直通车ROI": "—", "人群ROI": "—"}] * 2)

channels = ("qa-daily-a", "qa-daily-b")
for mode, slot in (("complete", [9, 5]), ("fills", [9, 5]), ("partial_then_ready", [12, 5]), ("failure", [9, 5])):
    directory = f"schedule-{mode}"
    first = load(f"{directory}/initial.json")
    restart = load(f"{directory}/restart.json")
    deliveries = first["deliveries"]
    check(f"{mode}-成功次数", dict(Counter(e["channel"] for e in deliveries if e["ok"])), dict.fromkeys(channels, 1))
    check(f"{mode}-重启次数", [first["pid"] != restart["pid"], len(restart["deliveries"])], [True, 0])
    expected = [[ch, slot, True] for ch in channels]
    if mode == "failure":
        expected[1:] = [[channels[1], slot, False], [channels[1], [12, 5], True]]
    check(f"{mode}-发送时序", [[e["channel"], e["slot"], e["ok"]] for e in deliveries], expected)
    for e in deliveries:
        summary = e["subtitle"]
        detail = entitled(e["body"].splitlines(), "付费")
        for name, line in (("日报汇总", summary), ("日报商品明细", detail)):
            check(f"{mode}-{e['channel']}-{e['slot']}-{name}", roi_fields(line),
                  {"ROI" if name == "日报汇总" else "综合ROI": "2.50", "直通车ROI": "4.00", "人群ROI": "1.00"})
            checks[-1]["evidence_line"] = line
    if mode == "failure":
        retried = [(e["title"], e["subtitle"], e["body"]) for e in deliveries if e["channel"] == channels[1]]
        check("failure-重试载荷逐字一致", len(retried) == 2 and retried[0] == retried[1], True)

race = "schedule-contention"
locks = [load(f"{race}/race-{x}-entered.json") for x in "ab"]
race_events = [e for x in "ab" for e in load(f"{race}/race-{x}.json")["deliveries"]]
check("并发-真实争用", [len({r["pid"] for r in locks}), [r["immediate"] for r in locks]],
      [2, ["database is locked", "database is locked"]])
check("并发-发送计数", [[ch, sum(e["channel"] == ch and e["ok"] for e in race_events)] for ch in channels],
      [[ch, 1] for ch in channels])
check("并发-总尝试次数", len(race_events), 2)

for case in ("normal", "alert"):
    events = backend[case]["sent"]
    check(f"{case}-小时逐场景送达", dict(Counter(
        f"{e['channel']}-{'小时报' if '小时报' in e['title'] else '异动'}" for e in events if e["ok"]
    )), {"brief-小时报": 1, "both-小时报": 1,
         **({"alert-异动": 1, "both-异动": 1} if case == "alert" else {})})
    for e in events:
        if "小时报" not in e["title"]:
            continue
        rendered = backend[case]["hourly_message"]
        check(f"{case}-{e['channel']}-真实虚拟发送正文", e["body"], rendered[2])

output = {"pass": sum(row["pass"] for row in checks), "fail": sum(not row["pass"] for row in checks),
          "checks": checks}
(evidence / "message-blocks.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
print(f"{output['pass']} passed, {output['fail']} failed")
for row in checks:
    if not row["pass"]:
        print(row)
sys.exit(int(bool(output["fail"])))
