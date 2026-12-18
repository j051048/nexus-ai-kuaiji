"""Offline exercise on actual HTTP boundaries. No external posting or filing."""

from p02_business_fixture import call
from month4_samples import sample
from test_d1d3_tplus import _receipt_csv, cents_to_money


def prepare_month(client, h, state):
    path = f"/api/books/{state['book_id']}/month-evidence"
    data = sample("C1", "6602.02", period=state["period"]).model_dump()
    result = call(client, "POST", path, h["accountant"], data).json()
    assert result["status"] == "ready", result
    signed = call(client, "POST", path + "/workbook/1/sign", h["reviewer"], {}).json()
    assert signed["digest"] == result["digest"] and signed["status"] == "signed"
    created = call(
        client,
        "POST",
        path + "/workbook/drafts",
        h["accountant"],
        dict(revision=signed["revision"], digest=signed["digest"]),
    ).json()["items"]
    assert len(created) == 1 and created[0]["status"] == "draft"
    action = "/api/periodic/drafts/" + created[0]["id"]
    approved = call(
        client,
        "POST",
        action + "/approve",
        h["reviewer"],
        dict(expected_version=created[0]["version"], reason="核对底稿及本期费用"),
    ).json()["draft"]
    posted = call(
        client,
        "POST",
        action + "/post",
        h["reviewer"],
        dict(
            expected_version=approved["version"],
            reason="登记已审月末费用",
            command_key="workbook-" + created[0]["id"],
            voucher_date=state["period"] + "-31",
        ),
    ).json()["draft"]
    assert posted["status"] == "posted"
    state["workbook_voucher_id"] = posted["posted_voucher_id"]
    voucher = call(
        client, "GET", "/api/posting/vouchers/" + posted["posted_voucher_id"], h["reviewer"]
    ).json()
    line = next(x for x in voucher["lines"] if x["code_snapshot"] == "1002")
    assert line["credit_cents"] == 83219
    return line["id"]


def after_delivery(client, h, state, index):
    book = state["book_id"]
    period = state["period"]
    reviewer = h["reviewer"]
    path = "/api/tplus/export-batches"
    payload = dict(book_id=book, dataset="vouchers", idempotency_key=f"shared-{index}-{period}")
    # Archive-managed book: A has export only, E has review only. Never silently
    # upgrade either. Record both denials before running the augmented scenario.
    for key in ("reviewer", "archivist"):
        call(client, "POST", path + "/preview", h[key], payload, 403)
    if h.get("independent"):
        view = call(client, "POST", path + "/review-preview", reviewer, payload).json()
        grant = call(
            client,
            "POST",
            path + "/authorize",
            reviewer,
            dict(**payload, preview_digest=view["digest"]),
        ).json()
        assert (
            grant
            == call(client, "GET", f"/api/tplus/overview?book_id={book}", h["archivist"]).json()[
                "review_grant"
            ]
        )
        data = call(client, "POST", path, h["archivist"], grant, 201).json()
        assert data["content_available"] and data["batch"]["total_debit_cents"] == 136839
        reviewer = h["archivist"]
        state["strict_five_blocker"] = None
    else:
        state["strict_five_blocker"] = "tplus_requires_joint_capabilities"
        reviewer = h["owner"]
        preview = call(client, "POST", path + "/preview", reviewer, payload).json()
        assert preview["debit"] == preview["credit"] == 136839, preview
        data = call(
            client, "POST", path, reviewer, dict(**payload, preview_digest=preview["digest"]), 201
        ).json()
    b = data["batch"]
    state["batch_id"] = b["id"]
    items = [
        dict(
            key=r["item_key"],
            ref=f"记-{i}",
            debit=cents_to_money(r["debit_cents"]),
            credit=cents_to_money(r["credit_cents"]),
        )
        for i, r in enumerate(data["items"], 1)
    ]
    assert len(items) == 3

    def submit(ref, rows):
        csv = _receipt_csv(b["id"], 1, b["content_sha256"], rows)
        return call(
            client,
            "POST",
            path + "/" + b["id"] + "/receipts",
            reviewer,
            dict(receipt_ref=f"{period}-{ref}", content=csv),
            201,
        ).json()

    assert (
        submit("首批", [items[0], dict(items[1], status="失败", ref=""), *items[2:]])["batch"][
            "status"
        ]
        == "receipt_diff"
    )
    fixed = submit("补交", items[1:2])
    assert fixed["receipt"]["matched_count"] == 3 and not fixed["batch"]["external_posted"]
    assert submit("补交", items[1:2])["idempotent_replay"]
    result = call(
        client, "GET", f"/api/analytics/revenue?book_id={book}&period={period}", h["finance"]
    ).json()
    assert result["source_rows"]["declared"] is None
    path = f"/api/books/{book}/archive"
    reviewer = h["archivist"]
    frozen = call(
        client,
        "POST",
        path,
        reviewer,
        dict(idempotency_key="shared-archive-" + period, reason="双期合成签收后归档"),
        201,
    ).json()
    state["archive_id"] = frozen["id"]
    assert frozen["source_package_id"] == state["package_id"]
    assert call(client, "GET", path + "/readiness", reviewer).json()["recheck"]["changed"] == 0
