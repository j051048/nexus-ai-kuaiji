"""Local observation sheets only. No customer sign-off or staffing decision."""

import argparse
import csv
import json
from pathlib import Path
import re

from scripts.f4_pilot_gate import _next_period
from scripts.plt09_measurement import Aggregate, Cell, NUMERIC_FIELDS, evaluate
from scripts.shared_pilot_records import JOBS, _csv

PEOPLE = ("熟练1", "熟练2", "熟练3", "首次1", "首次2", "首次3")
TASKS = {
    "找到科目": 30,
    "核对辅助": 30,
    "导入资料": None,
    "处理代付并指出责任人和入口": 60,
    "解释月结阻断": None,
    "追查报表原件": None,
}
BLIND = (
    "观察编号",
    "任务",
    "首次点击",
    "秒数",
    "完成",
    "求助次数",
    "操作错误",
    "返工次数",
    "错企",
    "误记",
    "越权",
    "误判待回执",
)
SCENES = ("日常", "月初", "关账", "盘点")
SUPPORT = ("业务部门", "车队", "仓管", "信息部")
LANES = ("原流程", "共享")
SHIFT = ("企业代号", "期间", "流程", "场景", "岗位", "人工分钟")
TOTAL = (
    "企业代号",
    "期间",
    "流程",
    "业务量",
    "复核分钟",
    "内部等待分钟",
    "外部等待分钟",
    "返工",
    "逐行表格",
    "催办",
    "一次通过",
    "一次提交",
    "复核差错",
    "事后差错",
    "转移源头分钟",
    "额外支援分钟",
    "异常",
    "逾期",
    "复核积压",
)


def _slots(first, company):
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", first) or not re.fullmatch(
        r"[a-z][a-z0-9]{1,15}", company
    ):
        raise ValueError("使用 YYYY-MM 和匿名企业代号")
    periods = (first, _next_period(first))
    totals = [(company, p, lane) for p in periods for lane in LANES]
    shifts = [
        (*slot, scene, role) for slot in totals for scene in SCENES for role in (*JOBS, *SUPPORT)
    ]
    return totals, shifts


def _people():
    return [(p, t) for p in PEOPLE for t in TASKS]


def prepare(folder, first, company):
    totals, shifts = _slots(first, company)
    folder.mkdir(parents=True, exist_ok=False)
    for name, cols, keys in (
        ("blind", BLIND, _people()),
        ("shifts", SHIFT, shifts),
        ("totals", TOTAL, totals),
    ):
        _csv(
            folder / (name + ".csv"),
            cols,
            ([*key, *([""] * (len(cols) - len(key)))] for key in keys),
        )


def _read(path, cols, keys, *, click=False):
    width = len(keys[0])
    data = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != list(cols):
            raise ValueError(f"{path.name} 表头不符")
        for i, row in enumerate(reader, 2):
            key = tuple(row[:width])
            if len(row) != len(cols) or key not in keys or key in data:
                raise ValueError(f"{path.name} 第{i}行范围不符或重复")
            if click and (not row[width].strip() or len(row[width]) > 48):
                raise ValueError(f"第{i}行缺少首次点击或文字过长")
            nums = row[width + int(click) :]
            if not all(re.fullmatch(r"[0-9]{1,9}", x) for x in nums):
                raise ValueError(f"{path.name} 第{i}行指标未采集或非整数")
            data[key] = list(map(int, nums))
    if len(data) != len(keys):
        raise ValueError(f"{path.name} 缺行，应有 {len(keys)} 行")
    return data


def blind(path):
    rows = _read(path, BLIND, _people(), click=True)
    failed = set()
    safety = 0
    by_task = {task: 0 for task in TASKS}
    for (person, task), (seconds, done, helps, errors, rework, *risks) in rows.items():
        if done > 1 or not seconds or max(risks) > 1:
            raise ValueError("完成和风险限填 0/1，秒数必须大于零")
        safety += sum(risks)
        if done and not helps and not any(risks) and (not TASKS[task] or seconds <= TASKS[task]):
            by_task[task] += 1
        else:
            failed.add(person)
    n = len(PEOPLE) - len(failed)
    return dict(
        independent=n,
        by_cohort={
            cohort: sum(p.startswith(cohort) and p not in failed for p in PEOPLE)
            for cohort in ("首次", "熟练")
        },
        overdue=sum(1 for (_, task), row in rows.items() if TASKS[task] and row[0] > TASKS[task]),
        seconds_by_task={task: [rows[person, task][0] for person in PEOPLE] for task in TASKS},
        participants=len(PEOPLE),
        observations=len(rows),
        safety=safety,
        errors=sum(r[3] for r in rows.values()),
        rework=sum(r[4] for r in rows.values()),
        help_count=sum(r[2] for r in rows.values()),
        by_task=by_task,
        target_met=n >= 5 and not safety,
    )


def compare(folder, first, company):
    totals, shifts = _slots(first, company)
    work = _read(folder / "shifts.csv", SHIFT, shifts)
    measures = _read(folder / "totals.csv", TOTAL, totals)
    result = {}
    for key in totals:
        entity, p, lane = key
        row = measures[key]
        if not row[0] or row[7] > row[8] or row[8] > row[0]:
            raise ValueError("请核对业务量、一次通过和提交分母")
        minutes = {role: sum(work[*key, s, role][0] for s in SCENES) for role in (*JOBS, *SUPPORT)}
        center = sum(minutes[k] for k in JOBS)
        support = sum(minutes[k] for k in SUPPORT)
        if not center or row[1] > center or row[11] > support:
            raise ValueError("复核或转移分钟超过对应人工总量，或中心人工未记录")
        values = dict(zip(NUMERIC_FIELDS, [row[0], center - row[1], *row[1:-3]], strict=True))
        cell = Cell(entity, entity, "team", "中心", p, **values, source=lane)
        agg = Aggregate(
            p,
            row[-1],
            cell.error_post_count,
            cell.transferred_minutes,
            cell.business_volume,
            duty_scope=entity,
            external_support_minutes=cell.external_support_minutes,
        )
        summary = result.setdefault(p, {})
        summary[lane] = {
            **dict(zip(TOTAL[3:], row, strict=True)),
            "中心分钟": center,
            "协作分钟": support,
            "分岗分钟": minutes,
        }
        if lane == LANES[0]:
            baseline = agg
        else:
            summary["checks"] = evaluate(agg, baseline, rows=[cell])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "blind", "compare"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--first")
    parser.add_argument("--company")
    args = parser.parse_args()
    if args.action != "blind" and not (args.first and args.company):
        parser.error("需要 --first 和 --company")
    try:
        if args.action == "prepare":
            prepare(args.folder, args.first, args.company)
            return 0
        report = (
            blind(args.folder / "blind.csv")
            if args.action == "blind"
            else compare(args.folder, args.first, args.company)
        )
        print(
            json.dumps({"observation_only": True, "results": report}, ensure_ascii=False, indent=2)
        )
        return (
            0
            if (
                report["target_met"]
                if args.action == "blind"
                else not any(x["checks"]["reasons"] for x in report.values())
            )
            else 1
        )
    except (ValueError, csv.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
