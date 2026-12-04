"""The Gate Pass Dashboard.

Its figures claim to be the same ones the number cards and reports show, so each
is compared with the card or report it mirrors, on the same data.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, getdate, today

from gate_pass_management.gate_pass_management.page.gate_pass_dashboard import (
	gate_pass_dashboard as dashboard,
)
from gate_pass_management.gate_pass_management.report.compliance_exceptions import (
	compliance_exceptions,
)
from gate_pass_management.gate_pass_management.report.discrepancy_register import (
	discrepancy_register,
)
from gate_pass_management.gate_pass_management.report.pending_gate_passes import pending_gate_passes
from gate_pass_management.gate_pass_management.report.pending_returnable_gate_passes import (
	pending_returnable_gate_passes,
)
from gate_pass_management.tests.utils import (
	ITEM,
	as_user,
	ensure_masters,
	ensure_user,
	gate_pass_from_source,
	make_gate_pass,
	make_purchase_order,
	setting,
	source_name_for,
)

LONG_AGO = "2000-01-01"


def row(**values):
	base = {
		"docstatus": 1,
		"status": "Completed",
		"posting_date": today(),
		"expected_return_date": None,
		"source_type": None,
		"per_processed": 0,
		"is_returnable": 0,
		"return_status": "Not Applicable",
		"has_discrepancy": 0,
		"compliance_status": "Not Applicable",
		"compliance_override_by": None,
		"total_accepted_qty": 0,
		"processed_qty": 0,
		"total_qty": 0,
		"returned_qty": 0,
	}
	return frappe._dict(base | values)


def classified(period=(0, 0), **values):
	now = getdate(today())
	return dashboard.classify(
		row(**values), now, getdate(add_days(now, period[0])), getdate(add_days(now, period[1]))
	)


class TestFlags(FrappeTestCase):
	def test_balances_ignore_the_period(self):
		old = classified(posting_date=add_days(today(), -200), status="Inside", source_type="X")
		self.assertTrue(old.inside)
		self.assertTrue(old.awaiting)
		self.assertFalse(old.moved)
		self.assertEqual(old.age_days, 200)

	def test_a_late_return_is_overdue_by_its_date_not_its_stored_status(self):
		late = classified(
			is_returnable=1,
			return_status="Partially Returned",
			expected_return_date=add_days(today(), -3),
			total_qty=10,
			returned_qty=4,
		)
		self.assertTrue(late.overdue)
		self.assertEqual((late.overdue_days, late.outstanding_qty), (3, 6))

	def test_due_today_is_not_overdue_yet(self):
		due = classified(is_returnable=1, return_status="Pending", expected_return_date=today())
		self.assertTrue(due.returnable_out)
		self.assertFalse(due.overdue)

	def test_a_draft_or_cancelled_pass_never_counts_as_movement(self):
		for docstatus in (0, 2):
			with self.subTest(docstatus=docstatus):
				flags = classified(docstatus=docstatus, has_discrepancy=1, source_type="X")
				self.assertFalse(flags.moved or flags.discrepancy or flags.awaiting or flags.inside)
		self.assertTrue(classified(docstatus=2).cancelled)
		self.assertTrue(classified(docstatus=0).draft)


class TestItAgreesWithTheReports(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.masters = ensure_masters()

	def setUp(self):
		super().setUp()
		order = make_purchase_order(self.masters, [(ITEM, 10)])
		self.waiting = gate_pass_from_source(source_name_for("Purchase Order"), order.name)
		self.waiting.vehicle_number = "GP-TEST-0001"
		self.waiting.driver_name = "Test Driver"
		self.waiting.insert(ignore_permissions=True)
		self.waiting.submit()

		self.lent = make_gate_pass(
			self.masters,
			direction="Out",
			submit=True,
			is_returnable=1,
			posting_date=add_days(today(), -60),
			expected_return_date=add_days(today(), -10),
		)
		self.damaged = make_gate_pass(
			self.masters,
			submit=True,
			rows=[{"item_name": "Cracked", "uom": "Nos", "qty": 8, "rate": 5, "damaged_qty": 2}],
		)
		self.draft = make_gate_pass(self.masters)
		self.data = dashboard.get_data({"from_date": add_days(today(), -29), "to_date": today()})

	def flagged(self, flag, data=None):
		return {p.name for p in (data or self.data)["passes"] if p[flag]}

	def count(self, card):
		doc = frappe.get_doc("Number Card", card)
		return frappe.db.count("Gate Pass", [f[1:4] for f in frappe.parse_json(doc.filters_json)])

	def test_the_passes_made_here_land_where_they_should(self):
		self.assertIn(self.waiting.name, self.flagged("awaiting"))
		self.assertIn(self.lent.name, self.flagged("overdue"))
		self.assertIn(self.damaged.name, self.flagged("discrepancy"))
		self.assertIn(self.draft.name, self.flagged("draft"))
		self.assertNotIn(self.lent.name, self.flagged("moved"), "posted before the period")

	def test_the_balances_do_not_move_with_the_dates(self):
		narrow = dashboard.get_data({"from_date": LONG_AGO, "to_date": LONG_AGO})
		for flag in ("awaiting", "inside", "returnable_out", "overdue", "draft"):
			with self.subTest(flag=flag):
				self.assertEqual(self.flagged(flag, narrow), self.flagged(flag))
		self.assertEqual(self.flagged("moved", narrow), set())

	def test_awaiting_receipt_is_the_pending_report_and_card(self):
		report = {r.name for r in pending_gate_passes.get_data(frappe._dict())}
		self.assertEqual(self.flagged("awaiting"), report)
		self.assertEqual(len(report), self.count("Gate Pass Pending Receipt"))

	def test_inside_and_drafts_are_the_number_cards(self):
		self.assertEqual(len(self.flagged("inside")), self.count("Gate Pass Inside Now"))
		self.assertEqual(len(self.flagged("draft")), self.count("Gate Pass Open Drafts"))

	def test_returnables_are_the_returnable_report(self):
		report = pending_returnable_gate_passes.get_data(frappe._dict())
		late = pending_returnable_gate_passes.get_data(frappe._dict(only_overdue=1))
		self.assertEqual(self.flagged("returnable_out"), {r.name for r in report})
		self.assertEqual(self.flagged("overdue"), {r.name for r in late})

	def test_discrepancy_lines_are_the_register(self):
		period = frappe._dict(from_date=self.data["from_date"], to_date=self.data["to_date"])
		register = discrepancy_register.get_data(period)
		lines = self.data["lines"]
		self.assertEqual(len(lines), len(register))
		for field in ("affected_qty", "affected_value"):
			self.assertAlmostEqual(
				sum(flt(r[field]) for r in lines), sum(flt(r[field]) for r in register)
			)
		self.assertEqual({r.parent for r in lines}, self.flagged("discrepancy"))

	def test_compliance_exceptions_are_that_report(self):
		period = frappe._dict(from_date=self.data["from_date"], to_date=self.data["to_date"])
		report = {r.name for r in compliance_exceptions.get_data(period)}
		self.assertEqual(self.flagged("compliance_exception"), report)

	def test_a_filter_narrows_every_figure(self):
		out = dashboard.get_data({"direction": "Out"})
		self.assertEqual({p.direction for p in out["passes"]}, {"Out"})
		self.assertEqual(out["lines"], [])

	def test_a_backwards_period_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			dashboard.get_data({"from_date": today(), "to_date": add_days(today(), -1)})


class TestFeatureSwitches(FrappeTestCase):
	def test_each_switch_is_a_real_setting(self):
		meta = frappe.get_meta("Gate Pass Settings")
		for part, switch in dashboard.FEATURES.items():
			with self.subTest(part=part):
				self.assertEqual(meta.get_field(switch).fieldtype, "Check")

	def test_the_page_is_told_what_is_on_and_off(self):
		for value in (0, 1):
			with self.subTest(value=value), setting(**dict.fromkeys(dashboard.FEATURES.values(), value)):
				self.assertEqual(
					dashboard.get_data()["features"], dict.fromkeys(dashboard.FEATURES, bool(value))
				)

	def test_discrepancy_lines_are_not_sent_while_capture_is_off(self):
		make_gate_pass(
			ensure_masters(),
			submit=True,
			rows=[{"item_name": "Cracked", "uom": "Nos", "qty": 8, "rate": 5, "damaged_qty": 2}],
		)
		with setting(enable_discrepancy=1):
			self.assertTrue(dashboard.get_data()["lines"])
		with setting(enable_discrepancy=0):
			self.assertEqual(dashboard.get_data()["lines"], [])


class TestAccess(FrappeTestCase):
	def test_someone_without_gate_pass_access_is_refused(self):
		user = ensure_user("dashboard-outsider", [])
		with as_user(user):
			with self.assertRaises(frappe.PermissionError):
				dashboard.get_data()
			with self.assertRaises(frappe.PermissionError):
				dashboard.export("x", "[]", "[]")

	def test_a_guard_sees_it_but_is_not_offered_export(self):
		"""Gate Pass Operator has no export permission on Gate Pass."""
		user = ensure_user("dashboard-guard", ["Gate Pass Operator"])
		with as_user(user):
			self.assertFalse(dashboard.get_data()["can_export"])
			with self.assertRaises(frappe.PermissionError):
				dashboard.export("x", "[]", "[]")

	def test_the_page_is_for_the_gate_pass_roles(self):
		roles = {r.role for r in frappe.get_doc("Page", "gate-pass-dashboard").roles}
		self.assertTrue(
			{"Gate Pass Operator", "Gate Pass User", "Gate Pass Manager", "Gate Pass Auditor"} <= roles
		)


class TestExport(FrappeTestCase):
	def test_text_cannot_become_a_formula(self):
		self.assertEqual(dashboard._cell("=1+1"), "'=1+1")
		self.assertEqual(dashboard._cell(-5), -5.0)
		self.assertEqual(dashboard._cell(None), "")
