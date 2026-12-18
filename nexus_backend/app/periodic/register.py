"""Period evidence for local cards and independent replay of warehouse statements."""

import csv
import io
import json
from uuid import uuid4
from typing import Literal
from pydantic import StrictStr, Field
from ..accounting.models import InputModel
from ..accounting.invariants import money_to_cents
from ..accounting.domain import AccountingError
from ..accounting.service import now
from ..fsc.industry import TradeInventoryDrafts
from .models import DepreciableAsset
from .service import _fingerprint, _month_index
from .parts import HEADER, calculate


class Change(InputModel):
    action: Literal["new", "move", "count", "loss", "dispose"]
    number: StrictStr = Field(min_length=1, max_length=60)
    plate: StrictStr = Field(default="", max_length=32)
    department: StrictStr = Field(default="", max_length=100)
    evidence: StrictStr = Field(min_length=3, max_length=200)
    acceptance: StrictStr = Field(default="", max_length=200)
    card: DepreciableAsset | None = None
    cost_account: StrictStr = ""
    revision: int = Field(default=0, ge=0)


class StockFile(InputModel):
    account_id: StrictStr
    basis: StrictStr = Field(min_length=3, max_length=200)
    csv: StrictStr = Field(min_length=1, max_length=2000000)
    revision: int = Field(default=0, ge=0)


def differences(cost, accum, gl_cost, gl_accum, pending):
    return dict(
        cost=cost - gl_cost,
        accum=accum - gl_accum,
        net=(cost - accum) - (gl_cost - gl_accum),
        pending=pending,
        original=cost,
        depreciation=accum,
        gl_cost=gl_cost,
        gl_accum=gl_accum,
    )


def guard_asset(conn, book, asset_id):
    rows = conn.execute(
        "SELECT step,payload_json,period FROM periodic_evidence WHERE asset_id=? AND company_id=? ORDER BY revision DESC",
        (asset_id, book["company_id"]),
    ).fetchall()
    if rows and (
        rows[0]["step"] == "submit"
        or rows[0]["period"] > book["period"]
        or any(
            r["step"] == "approve"
            and json.loads(r["payload_json"])["action"] in ("loss", "dispose")
            for r in rows
        )
    ):
        raise AccountingError("资产待确认、已盘亏、处置或存在后期变动，不能计提", 409)


def history(conn, book, ledger):
    result = {}
    for row in conn.execute(
        "SELECT * FROM periodic_evidence WHERE company_id=? AND ledger_id=? AND (substr(stream,1,6)='asset:' OR book_id=?) ORDER BY revision",
        (book["company_id"], ledger, book["id"]),
    ).fetchall():
        entry = dict(row)
        entry["data"] = json.loads(entry.pop("payload_json"))
        result.setdefault(row["stream"], []).append(entry)
    return result


def active(events):
    return [r for r in events if r["step"] == "approve"]


def balances(s, conn, actor, b):
    return {
        r["account_id"]: r["closing_cents"]
        for r in s.posting.trial_balance_in_transaction(conn, actor, b)["rows"]
        if r["is_leaf"]
    }


def check_account(s, conn, book, ledger, aid):
    item = conn.execute(
        "SELECT current_version FROM ledger_accounts WHERE id=? AND ledger_id=? AND status='active'",
        (aid, ledger),
    ).fetchone()
    if not item:
        raise AccountingError("请核对本账套科目", 409)
    row = s._account(conn, ledger, aid, item[0], book["period"])
    if row["category"] != "asset" or row["normal_balance"] != "debit":
        raise AccountingError("请选择资产类明细科目", 409)
    return item[0]


def register_check(conn, book, trial):
    from ..documents.month_end import reviewer_active

    lp = conn.execute(
        "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
    ).fetchone()
    if not lp:
        return None
    streams = history(conn, book, lp[0])
    pending = []
    versions = []
    gl = {r["account_id"]: r["closing_cents"] for r in trial["rows"] if r["is_leaf"]}
    labels = {r["account_id"]: r["code"] + " " + r["name"] for r in trial["rows"]}
    expected = {}
    for name, events in streams.items():
        events = [r for r in events if r["period"] <= book["period"]]
        if not events:
            continue
        row = events[-1]
        versions.append(row["digest"])
        if name.startswith("stock:"):
            if row["step"] != "approve" or not reviewer_active(conn, book, row["actor_id"]):
                pending.append("库存明细待核对或签认失效")
                continue
            account = row["data"]["file"]["account_id"]
            info = row["data"]["result"]
            contract = conn.execute(
                "SELECT id FROM fsc_industry_contracts WHERE company_id=? AND firm_id=? AND processor_code='trade_inventory' AND status='active' ORDER BY version DESC LIMIT 1",
                (book["company_id"], book["firm_id"]),
            ).fetchone()
            if (
                gl.get(account, 0) != info["total"]
                or (contract["id"] if contract else None) != info["contract"]
                or not conn.execute(
                    "SELECT 1 FROM ledger_accounts WHERE id=? AND current_version=? AND status='active'",
                    (account, info["account_version"]),
                ).fetchone()
            ):
                pending.append(
                    f"库存计价依据或总账余额已变化，请重核 {labels.get(account, account)}，总账与库存差额 {gl.get(account, 0) - info['total']} 分"
                )
            continue
        if row["step"] == "submit":
            pending.append("资产待确认：" + row["data"]["number"])
        approved = active(events)
        if not approved:
            continue
        data = approved[0]["data"]
        card = data["card"]
        retired = approved[-1]["data"]["action"] in ("dispose", "loss")
        cost = 0 if retired else money_to_cents(card["cost"])
        months = card["life_months"]
        elapsed = max(0, _month_index(book["period"]) - _month_index(card["start_period"]))
        elapsed += int(_month_index(book["period"]) >= _month_index(card["start_period"]))
        maximum = cost - money_to_cents(card["residual"])
        due = 0 if retired else maximum if elapsed >= months else maximum // months * elapsed
        for key, title, value in (
            (data["cost_account"], "原值", cost),
            (card["accum_account_id"], "累计折旧", -due),
        ):
            expected.setdefault(key, [title, 0])[1] += value
    for key, (title, value) in expected.items():
        if value != gl.get(key, 0):
            pending.append(
                labels.get(key, key)
                + " 固定资产"
                + title
                + "与总账相差 "
                + str(abs(value - gl.get(key, 0)))
                + " 分，请核对卡片与凭证"
            )
    return (
        dict(fingerprint=_fingerprint(sorted(versions)), pending=pending[:12]) if versions else None
    )


class Register:
    def __init__(self, service):
        self.s = service

    def scope(self, conn, actor, b, review=False, readonly=False):
        book, ledger = self.s._book(conn, actor, b, write=review)
        if (
            not review
            and not book["permissions"]["edit"]
            and not (readonly and book["permissions"]["review"])
        ):
            raise AccountingError("需要制单权限", 403)
        if not readonly and (
            book["period_status"] != "open"
            or conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (b, book["period"]),
            ).fetchone()
        ):
            raise AccountingError("期间已锁定", 409)
        return book, ledger

    def append(self, conn, actor, book, ledger, stream, rev, step, payload, asset_id=None):
        eid = uuid4().hex
        digest = _fingerprint([book["id"], stream, rev, payload])
        conn.execute(
            "INSERT INTO periodic_evidence(id,firm_id,company_id,ledger_id,book_id,period,stream,revision,step,actor_id,asset_id,digest,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                book["firm_id"],
                book["company_id"],
                ledger,
                book["id"],
                book["period"],
                stream,
                rev,
                step,
                actor.user_id,
                asset_id,
                digest,
                json.dumps(payload, ensure_ascii=False),
                now(),
            ),
        )
        self.s._audit(
            conn,
            actor,
            book["id"],
            "periodic.register." + step,
            eid,
            {"digest": digest, "revision": rev},
        )
        return dict(id=eid, revision=rev, asset_id=asset_id)

    def propose(self, actor, b, p):
        company = self.s.accounting._company_of_book(actor, b)
        with self.s.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book, ledger = self.scope(conn, actor, b)
            data = p.model_dump()
            for k in ("number", "plate", "department", "acceptance", "evidence"):
                data[k] = data[k].strip()
            number = data["number"].upper()
            data["number"] = number
            data["plate"] = data["plate"].upper()
            streams = history(conn, book, ledger)
            stream = "asset:" + number
            events = streams.get(stream, [])
            if (
                not number
                or len(data["evidence"]) < 3
                or len(events) != p.revision
                or (
                    events
                    and (events[-1]["step"] == "submit" or events[-1]["period"] > book["period"])
                )
            ):
                raise AccountingError("请核对编号、依据或当前版本，不能重复申请", 409)
            prior = active(events)
            aid = None
            if p.action == "new":
                if (
                    prior
                    or not p.card
                    or p.card.kind != "fixed"
                    or p.card.book_id != b
                    or p.card.start_period < book["period"]
                    or not data["department"]
                    or len(data["acceptance"]) < 3
                    or data["acceptance"] == data["evidence"]
                ):
                    raise AccountingError("需独立购置审批与验收依据、部门及未使用编号", 409)
                if len({p.cost_account, p.card.accum_account_id, p.card.expense_account_id}) != 3:
                    raise AccountingError("卡片三项科目不能相同", 409)
                data["cost_version"] = check_account(self.s, conn, book, ledger, p.cost_account)
                if money_to_cents(p.card.cost) <= money_to_cents(p.card.residual):
                    raise AccountingError("原值应大于残值", 422)
                for field in ("expense", "accum"):
                    account = self.s._account(
                        conn,
                        ledger,
                        data["card"][field + "_account_id"],
                        data["card"][field + "_account_version"],
                        book["period"],
                    )
                    if field == "accum" and (
                        account["category"] != "asset" or account["normal_balance"] != "credit"
                    ):
                        raise AccountingError("累计折旧应选贷方余额的资产科目", 409)
                    if field == "expense" and account["category"] not in ("expense", "cost"):
                        raise AccountingError("费用栏应选成本或费用科目", 409)
            else:
                if not prior or p.card or prior[-1]["data"]["action"] in ("dispose", "loss"):
                    raise AccountingError("请核对原资产和变动类型", 409)
                aid = prior[0]["asset_id"]
                if conn.execute(
                    "SELECT 1 FROM periodic_runs WHERE asset_id=? AND status<>'void' AND period>=?",
                    (aid, book["period"]),
                ).fetchone():
                    raise AccountingError("已计提或有草稿，请在后续开放期间办理", 409)
                if p.action == "move" and prior[-1]["data"]["plate"] and not data["plate"]:
                    raise AccountingError("车辆变动须保留车牌", 409)
                if p.action == "move" and not data["department"]:
                    raise AccountingError("请填写责任部门", 409)
                if p.action != "move":
                    data.update(
                        plate=prior[-1]["data"]["plate"], department=prior[-1]["data"]["department"]
                    )
            for other, items in streams.items():
                if other == stream or not other.startswith("asset:"):
                    continue
                for item in items:
                    d = item["data"]
                    if item["step"] != "approve" and not (
                        item == items[-1] and item["step"] == "submit"
                    ):
                        continue
                    if (
                        p.action == "new"
                        and d["action"] == "new"
                        and d["acceptance"] == data["acceptance"]
                    ) or (data["plate"] and d["plate"] == data["plate"]):
                        raise AccountingError("验收单行或车辆已经建卡或待确认", 409)
            return self.append(
                conn, actor, book, ledger, stream, len(events) + 1, "submit", data, aid
            )

    def compute(self, conn, actor, book, ledger, p):
        version = check_account(self.s, conn, book, ledger, p.account_id)
        contract = conn.execute(
            "SELECT * FROM fsc_industry_contracts WHERE company_id=? AND firm_id=? AND status='active' AND processor_code='trade_inventory' ORDER BY version DESC LIMIT 1",
            (book["company_id"], book["firm_id"]),
        ).fetchone()
        if (
            contract
            and TradeInventoryDrafts._method({"policy": TradeInventoryDrafts._policy(contract)})
            != "moving_weighted_average"
        ):
            raise AccountingError("现行计价政策不是移动平均，不能按本模板签认", 409)
        if len(p.basis.strip()) < 3:
            raise AccountingError("缺仓库核定计价依据", 422)
        try:
            reader = csv.reader(io.StringIO(p.csv.lstrip("\ufeff")), strict=True)
            if next(reader, None) != HEADER:
                raise AccountingError("表头不符，请使用收发存模板", 422)
            rows = []
            for row in reader:
                if not row or row[0] != book["company_name"] or len(rows) >= 5000:
                    raise AccountingError("单位不符或超过5000行", 422)
                rows.append([v.strip() for v in row[1:]])
        except csv.Error as exc:
            raise AccountingError("无法读取仓库明细", 422) from exc
        result = calculate(rows, book["period"])
        gl = balances(self.s, conn, actor, book["id"]).get(p.account_id, 0)
        result.update(
            gl=gl,
            gap=result["total"] - gl,
            account_version=version,
            contract=contract["id"] if contract else None,
        )
        result["digest"] = _fingerprint([book["id"], p.model_dump(), result])
        return result

    def preview(self, actor, b, p):
        with self.s.db.transaction(actor=actor) as conn:
            book, ledger = self.scope(conn, actor, b)
            return self.compute(conn, actor, book, ledger, p)

    def submit(self, actor, b, p, digest):
        company = self.s.accounting._company_of_book(actor, b)
        with self.s.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book, ledger = self.scope(conn, actor, b)
            prev = history(conn, book, ledger).get("stock:" + b, [])
            result = self.compute(conn, actor, book, ledger, p)
            if (
                result["errors"]
                or result["digest"] != digest
                or len(prev) != p.revision
                or (prev and prev[-1]["step"] == "submit")
            ):
                raise AccountingError("有异常或依据已变化，请重新复算", 409)
            return self.append(
                conn,
                actor,
                book,
                ledger,
                "stock:" + b,
                len(prev) + 1,
                "submit",
                dict(file=p.model_dump(), result=result),
            )

    def decide(self, actor, b, eid, approve):
        company = self.s.accounting._company_of_book(actor, b)
        with self.s.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book, ledger = self.scope(conn, actor, b, review=True)
            row = next(
                (
                    items[-1]
                    for items in history(conn, book, ledger).values()
                    if items[-1]["id"] == eid and items[-1]["book_id"] == b
                ),
                None,
            )
            if not row or row["step"] != "submit":
                raise AccountingError("待确认版本已变化", 409)
            if row["actor_id"] == actor.user_id:
                raise AccountingError("须由另一位会计核对", 403)
            d = row["data"]
            aid = row["asset_id"]
            if approve:
                if row["stream"].startswith("stock:"):
                    result = self.compute(conn, actor, book, ledger, StockFile(**d["file"]))
                    if (
                        result["errors"]
                        or result["gap"]
                        or result["digest"] != d["result"]["digest"]
                    ):
                        raise AccountingError("库存依据变化或存在差异，请核对后重导", 409)
                elif d["action"] == "new":
                    if (
                        check_account(self.s, conn, book, ledger, d["cost_account"])
                        != d["cost_version"]
                    ):
                        raise AccountingError("原值科目版本已变化", 409)
                    aid = self.s._create_asset(conn, actor, DepreciableAsset(**d["card"]))["id"]
            return self.append(
                conn,
                actor,
                book,
                ledger,
                row["stream"],
                row["revision"] + 1,
                "approve" if approve else "reject",
                d,
                aid,
            )

    def view(self, actor, b):
        with self.s.db.transaction(actor=actor) as conn:
            book, ledger = self.scope(conn, actor, b, readonly=True)
            streams = history(conn, book, ledger)
            stock = streams.pop("stock:" + b, [])
            cards = []
            groups = {}
            gl = balances(self.s, conn, actor, b) if streams or stock else {}
            for events in streams.values():
                visible = [r for r in events if r["period"] <= book["period"]]
                chosen = active(visible)
                if not visible:
                    continue
                state = visible[-1]
                info = dict(latest=state, history=visible, monthly=0)
                cards.append(info)
                if not chosen:
                    continue
                row = chosen[0]
                aid = row["asset_id"]
                a = conn.execute("SELECT * FROM periodic_assets WHERE id=?", (aid,)).fetchone()
                if not a:
                    raise AccountingError("请核对历史卡片访问权限", 403)
                self.s._asset_history_access(conn, actor, a, book, ledger)
                if chosen[-1]["data"]["action"] in ("dispose", "loss"):
                    groups.setdefault(
                        (row["data"]["cost_account"], a["accum_account_id"]), [0, 0, []]
                    )
                    info["inactive"] = True
                    continue
                prior = self.s._asset_prior_posted(conn, aid, book["period"])
                elapsed = max(_month_index(book["period"]) - _month_index(a["start_period"]) + 1, 0)
                maximum = a["cost_cents"] - a["residual_cents"]
                due = (
                    maximum
                    if elapsed >= a["life_months"]
                    else maximum // a["life_months"] * elapsed
                )
                pending = []
                for d in conn.execute(
                    "SELECT d.id,d.status,SUM(l.debit_cents) AS amount FROM periodic_runs r JOIN periodic_drafts d ON d.id=r.draft_id JOIN periodic_draft_lines l ON l.draft_id=d.id WHERE r.asset_id=? AND r.book_id=? AND r.status<>'void' GROUP BY d.id,d.status",
                    (aid, b),
                ).fetchall():
                    if d["status"] != "posted":
                        pending.append(dict(d))
                info.update(monthly=max(0, due - prior), active=chosen[-1]["data"], asset_id=aid)
                key = (row["data"]["cost_account"], a["accum_account_id"])
                group = groups.setdefault(key, [0, 0, []])
                group[0] += a["cost_cents"]
                group[1] += due
                group[2].extend(pending)
            totals = []
            if groups:
                cost_ids = {k[0] for k in groups}
                accum_ids = {k[1] for k in groups}
                totals.append(
                    differences(
                        sum(v[0] for v in groups.values()),
                        sum(v[1] for v in groups.values()),
                        sum(gl.get(k, 0) for k in cost_ids),
                        -sum(gl.get(k, 0) for k in accum_ids),
                        [item for v in groups.values() for item in v[2]],
                    )
                )
            if stock:
                last = stock[-1]
                last["live_gap"] = last["data"]["result"]["total"] - gl.get(
                    last["data"]["file"]["account_id"], 0
                )
            accounts = [
                dict(r)
                for r in conn.execute(
                    "SELECT a.id,v.code,v.name,v.category,v.normal_balance,a.current_version AS version FROM ledger_accounts a JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version WHERE a.ledger_id=? AND a.status='active' AND v.status='active' AND v.is_leaf=1 ORDER BY v.code",
                    (ledger,),
                ).fetchall()
            ]
            for item in stock:
                item["data"]["file"].pop("csv", None)
            return dict(
                locked=book["period_status"] != "open"
                or bool(
                    conn.execute(
                        "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                        (b, book["period"]),
                    ).fetchone()
                ),
                book_id=b,
                period=book["period"],
                company=book["company_name"],
                cards=cards,
                totals=totals,
                stock=stock[-1] if stock else None,
                versions=stock,
                accounts=accounts,
                can_edit=book["permissions"]["edit"],
                can_review=book["permissions"]["review"],
            )
