# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Data for the Gate Pass Dashboard page.

The page receives one list of gate passes, each carrying the flags set by
`classify`, and one list of discrepancy lines. Every card, chart and table is
derived from those two lists, so a figure and its drill-down always count the
same rows.

Two kinds of figure, never mixed:

* **Right now** (`awaiting`, `inside`, `returnable_out`, `overdue`, `draft`) are
  balances. They ignore the date range.
* **Period** (`moved`, `discrepancy`, `compliance_exception`, `cancelled`) are
  counted by Posting Date inside the range.

The definitions are the ones the rest of the app already uses:

* `awaiting` equals the Pending Gate Passes report and the Awaiting Receipt card.
* `inside` and `draft` equal the Inside Now and Open Drafts cards.
* `returnable_out` equals the Pending Returnable Gate Passes report, and
  `overdue` equals that report with "only overdue". The date decides, not the
  stored return status, which catches up only when the daily job runs.
* `compliance_exception` equals the Compliance Exceptions report.
* the discrepancy lines equal the Discrepancy Register.

A card, chart, table or column that belongs to a feature is shown only while
that feature is on in Gate Pass Settings (`FEATURES`).

`frappe.get_list` applies the row-level restrictions in `utils.permissions`.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, today
from frappe.utils.xlsxutils import make_xlsx

from gate_pass_management.utils import guards

INSIDE_STATUSES = ("Inside", "At Gate")
NOT_OUT_STATUSES = ("Returned", "Not Applicable")
COMPLIANCE_OPEN = ("Pending", "Failed")
DEFAULT_DAYS = 30
DIMENSIONS = ("company", "location", "gate", "direction", "purpose")
# part of the dashboard -> the Gate Pass Settings switch that turns it on
FEATURES = {
	"returnable": "enable_returnable",
	"discrepancy": "enable_discrepancy",
	"compliance": "enable_compliance_checks",
	"valuation": "enable_valuation",
}

FIELDS = [
	"name",
	"docstatus",
	"status",
	"direction",
	"gate_pass_type",
	"company",
	"location",
	"gate",
	"posting_date",
	"party_type",
	"party",
	"party_name",
	"purpose",
	"source_type",
	"source_doctype",
	"source_document",
	"is_multi_source",
	"vehicle_number",
	"total_qty",
	"total_amount",
	"total_accepted_qty",
	"processed_qty",
	"per_processed",
	"has_discrepancy",
	"is_returnable",
	"expected_return_date",
	"returned_qty",
	"return_status",
	"compliance_status",
	"compliance_override_by",
]


@frappe.whitelist()
def get_data(filters: str | dict | None = None):
	frappe.has_permission("Gate Pass", "read", throw=True)
	filters = frappe._dict(frappe.parse_json(filters) or {})
	today_ = getdate(today())
	from_date, to_date = _period(filters, today_)

	rows = _passes(filters, from_date, to_date)
	for row in rows:
		classify(row, today_, from_date, to_date)
	features = _features()

	return {
		"as_of": str(today_),
		"from_date": str(from_date),
		"to_date": str(to_date),
		"currency": _currency(filters.company),
		"can_export": bool(frappe.has_permission("Gate Pass", "export")),
		"features": features,
		"passes": rows,
		"lines": (
			_discrepancy_lines([r for r in rows if r.discrepancy]) if features["discrepancy"] else []
		),
	}


def _features():
	settings = guards.get_settings()
	return {part: bool(cint(settings.get(switch))) for part, switch in FEATURES.items()}


def _period(filters, today_):
	to_date = getdate(filters.to_date) if filters.to_date else today_
	from_date = (
		getdate(filters.from_date)
		if filters.from_date
		else getdate(add_days(to_date, 1 - DEFAULT_DAYS))
	)
	if from_date > to_date:
		frappe.throw(_("From Date cannot be after To Date."))
	return from_date, to_date


def _passes(filters, from_date, to_date):
	"""Every pass any figure can count: the open balances, and the period's passes."""
	candidates = (
		[["docstatus", "=", 0]],
		[["docstatus", "=", 1], ["status", "in", INSIDE_STATUSES]],
		[["docstatus", "=", 1], ["source_type", "is", "set"], ["per_processed", "<", 100]],
		[["docstatus", "=", 1], ["is_returnable", "=", 1], ["return_status", "not in", NOT_OUT_STATUSES]],
		[["posting_date", ">=", from_date], ["posting_date", "<=", to_date]],
	)
	chosen = [[field, "=", filters.get(field)] for field in DIMENSIONS if filters.get(field)]

	found = {}
	for conditions in candidates:
		for row in frappe.get_list(
			"Gate Pass", filters=conditions + chosen, fields=FIELDS, limit_page_length=0
		):
			found[row.name] = row
	return sorted(found.values(), key=lambda r: (getdate(r.posting_date), r.name), reverse=True)


def classify(row, today_, from_date, to_date):
	"""Set the flags and ages on one gate pass. The only definition of each."""
	submitted = row.docstatus == 1
	posted = getdate(row.posting_date)
	due = getdate(row.expected_return_date) if row.expected_return_date else None
	in_period = from_date <= posted <= to_date

	row.draft = row.docstatus == 0
	row.inside = submitted and row.status in INSIDE_STATUSES
	row.awaiting = submitted and bool(row.source_type) and flt(row.per_processed) < 100
	row.returnable_out = (
		submitted and bool(row.is_returnable) and row.return_status not in NOT_OUT_STATUSES
	)
	row.overdue = bool(row.returnable_out and due and due < today_)

	row.moved = bool(submitted and in_period)
	row.discrepancy = bool(row.moved and row.has_discrepancy)
	row.compliance_exception = bool(
		row.moved and (row.compliance_override_by or row.compliance_status in COMPLIANCE_OPEN)
	)
	row.cancelled = bool(row.docstatus == 2 and in_period)
	row.in_period = in_period

	row.age_days = date_diff(today_, posted)
	row.overdue_days = date_diff(today_, due) if row.overdue else 0
	row.pending_qty = flt(row.total_accepted_qty) - flt(row.processed_qty)
	row.outstanding_qty = flt(row.total_qty) - flt(row.returned_qty)
	return row


def _discrepancy_lines(passes):
	"""Item lines with shortage, damage or rejection, valued at the line's rate."""
	if not passes:
		return []
	by_name = {p.name: p for p in passes}
	rows = frappe.get_all(
		"Gate Pass Item",
		filters={"parent": ["in", list(by_name)], "parenttype": "Gate Pass"},
		fields=[
			"parent",
			"item_code",
			"item_name",
			"uom",
			"qty",
			"rate",
			"shortage_qty",
			"damaged_qty",
			"rejected_qty",
			"discrepancy_reason",
		],
		order_by="parent desc, idx asc",
		limit_page_length=0,
	)
	lines = []
	for row in rows:
		row.affected_qty = flt(row.shortage_qty) + flt(row.damaged_qty) + flt(row.rejected_qty)
		if not row.affected_qty:
			continue
		row.affected_value = row.affected_qty * flt(row.rate)
		parent = by_name[row.parent]
		for field in ("posting_date", "direction", "party", "party_name", "location"):
			row[field] = parent[field]
		lines.append(row)
	return lines


def _currency(company):
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
	return currency or frappe.db.get_default("currency")


@frappe.whitelist(methods=["POST"])
def export(title: str, columns: str, rows: str):
	"""Excel file of exactly the rows the page is showing."""
	frappe.has_permission("Gate Pass", "export", throw=True)
	columns = frappe.parse_json(columns)
	rows = frappe.parse_json(rows)
	data = [[_cell(c) for c in columns]] + [[_cell(v) for v in row] for row in rows]
	name = frappe.scrub(title)[:60] or "gate_pass_dashboard"
	frappe.response["filename"] = f"{name}.xlsx"
	frappe.response["filecontent"] = make_xlsx(data, _("Gate Pass Dashboard")).getvalue()
	frappe.response["type"] = "binary"


def _cell(value):
	if value is None:
		return ""
	if isinstance(value, bool):
		return cint(value)
	if isinstance(value, int | float):
		return flt(value)
	text = str(value)
	# keep user text from being read as a spreadsheet formula
	return "'" + text if text[:1] in ("=", "+", "-", "@") else text
