"""Count a target that was not made by the pass's own button.

A Purchase Receipt made from the Purchase Order, or one that only carries the pass number,
has no Target link on the pass. Without the link the pass shows no progress. On submit, this
module matches the receipt rows to the open passes for the same source rows and records the links.
"""

from __future__ import annotations

import frappe
from frappe.utils import flt, now_datetime

# The field on a target row that names the source row.
ROW_LINK_FIELDS = {
	"Purchase Receipt": ("purchase_order_item",),
	"Subcontracting Receipt": ("subcontracting_order_item",),
}


def link_to_open_passes(doc) -> list[str]:
	"""Record Target links for `doc`. Return the passes that changed."""
	link_fields = ROW_LINK_FIELDS.get(doc.doctype)
	if not link_fields or _already_linked(doc):
		return []

	touched: list[str] = []
	for row in doc.get("items") or []:
		source_row = next((row.get(f) for f in link_fields if row.get(f)), None)
		left = flt(row.qty)
		for gp_row in _open_pass_rows(doc, source_row):
			take = min(left, _room(gp_row))
			if take <= 0:
				continue
			_add_link(gp_row, doc, take)
			left -= take
			if gp_row.parent not in touched:
				touched.append(gp_row.parent)

	if touched and not doc.get("gate_pass"):
		doc.db_set("gate_pass", touched[0], update_modified=False)
	return touched


def _already_linked(doc) -> bool:
	return bool(
		frappe.db.exists(
			"Gate Pass Reference",
			{"reference_doctype": doc.doctype, "reference_name": doc.name, "link_type": "Target"},
		)
	)


def _open_pass_rows(doc, source_row) -> list:
	"""Rows of submitted inward passes for this source row, oldest first."""
	if not source_row:
		return []
	rows = frappe.get_all(
		"Gate Pass Item",
		filters={"source_row": source_row, "docstatus": 1},
		fields=["name", "parent", "accepted_qty"],
		order_by="creation asc",
	)
	if doc.get("gate_pass"):
		rows = [r for r in rows if r.parent == doc.gate_pass]
	return [r for r in rows if _makes_this_target(r.parent, doc.doctype)]


def _makes_this_target(gate_pass: str, target_doctype: str) -> bool:
	direction, source_type = frappe.db.get_value("Gate Pass", gate_pass, ["direction", "source_type"])
	if direction != "In" or not source_type:
		return False
	return frappe.get_cached_value("Gate Pass Source", source_type, "target_doctype") == target_doctype


def _room(gp_row) -> float:
	"""Accepted quantity of the pass row that no live target has taken."""
	taken = 0.0
	refs = frappe.get_all(
		"Gate Pass Reference",
		filters={"parent": gp_row.parent, "reference_row": gp_row.name, "link_type": "Target"},
		fields=["reference_doctype", "reference_name", "qty"],
	)
	for ref in refs:
		if frappe.db.get_value(ref.reference_doctype, ref.reference_name, "docstatus") != 2:
			taken += flt(ref.qty)
	return flt(gp_row.accepted_qty) - taken


def _add_link(gp_row, doc, qty: float):
	gp = frappe.get_doc("Gate Pass", gp_row.parent)
	gp.append(
		"references",
		{
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"reference_row": gp_row.name,
			"qty": qty,
			"link_type": "Target",
			"created_on": now_datetime(),
			"created_by": frappe.session.user,
		},
	)
	gp.flags.ignore_validate_update_after_submit = True
	gp.save(ignore_permissions=True)
