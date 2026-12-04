"""Releasing a gate pass past a compliance check.

The user manual promises that an authorised role can override a blocked check
with a reason. The button recorded the name and Submit never read it.

The pass here is free text; the flow's compliance rules and what the provider
answers are stood in for, since `india_compliance` is not on the test site.
"""

import contextlib
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from gate_pass_management.api.gate_pass import override_compliance
from gate_pass_management.compliance import runner
from gate_pass_management.compliance.base import (
	GENERATED,
	PENDING,
	PROVIDER_UNAVAILABLE,
	ComplianceResult,
)
from gate_pass_management.gate_pass_management.doctype.gate_pass.gate_pass import GatePass
from gate_pass_management.tests.utils import (
	as_user,
	ensure_masters,
	ensure_user,
	make_gate_pass,
	setting,
)

EWB = "IN_E_WAY_BILL"
IRN = "IN_E_INVOICE"
WHY = "Seen on paper"


@contextlib.contextmanager
def checks(**statuses):
	"""A flow that blocks on both checks, and what each check answers."""
	config = frappe._dict(
		compliance_rules=[
			frappe._dict(check_code=code, action="Block", bypass_roles=[]) for code in (EWB, IRN)
		]
	)
	answers = {EWB: PENDING, IRN: GENERATED} | statuses

	def evaluate(gate_pass, source_config=None):
		return [ComplianceResult(code, status, label=code) for code, status in answers.items()]

	with (
		setting(enable_compliance_checks=1, block_on_provider_failure=1),
		mock.patch.object(GatePass, "source_config", new_callable=mock.PropertyMock, return_value=config),
		mock.patch.object(runner, "evaluate", evaluate),
	):
		yield


class TestTheOverride(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.masters = ensure_masters()

	def draft(self, **fields):
		return make_gate_pass(self.masters, direction="Out", **fields)

	def released(self):
		doc = self.draft()
		override_compliance(doc.name, WHY)
		return frappe.get_doc("Gate Pass", doc.name)

	def test_without_one_the_pass_is_blocked(self):
		with checks():
			with self.assertRaises(frappe.ValidationError):
				self.draft().submit()

	def test_with_one_the_pass_goes_and_stays_on_the_record(self):
		with checks():
			doc = self.released()
			doc.submit()
		doc.reload()
		self.assertEqual(doc.docstatus, 1)
		self.assertEqual(doc.compliance_status, "Pending", "released is not the same as passed")
		self.assertEqual(
			(doc.compliance_override_by, doc.compliance_override_reason), ("Administrator", WHY)
		)
		self.assertTrue(
			frappe.db.exists(
				"Gate Pass Event Log", {"gate_pass": doc.name, "event": "Compliance Overridden"}
			)
		)

	def test_a_check_that_could_not_run_can_be_released_too(self):
		with checks(**{EWB: PROVIDER_UNAVAILABLE}):
			doc = self.released()
			doc.submit()
		self.assertEqual(doc.docstatus, 1)

	def test_it_covers_only_the_checks_that_were_failing_then(self):
		with checks():
			doc = self.released()
		with checks(**{IRN: PENDING}):
			with self.assertRaises(frappe.ValidationError):
				doc.submit()
		with checks(**{IRN: PENDING}):
			override_compliance(doc.name, "Both seen")
			doc.reload()
			doc.submit()
		self.assertEqual(doc.docstatus, 1)

	def test_changing_what_the_pass_carries_cancels_it(self):
		changes = {
			"quantity": lambda d: d.items[0].update({"qty": 50, "accepted_qty": 50}),
			"another line": lambda d: d.append(
				"items",
				{"item_name": "Extra", "uom": "Nos", "qty": 1, "is_non_stock": 1, "conversion_factor": 1},
			),
		}
		for what, change in changes.items():
			with self.subTest(what=what), checks():
				doc = self.released()
				change(doc)
				doc.save(ignore_permissions=True)
				self.assertFalse(doc.compliance_override_by)
				with self.assertRaises(frappe.ValidationError):
					doc.submit()

	def test_other_edits_keep_it(self):
		with checks():
			doc = self.released()
			doc.remarks = "Driver waiting"
			doc.save(ignore_permissions=True)
		self.assertEqual(doc.compliance_override_by, "Administrator")

	def test_it_cannot_be_written_onto_a_pass_directly(self):
		"""Read-only is a browser courtesy; an API save must not grant a release."""
		forged = {
			"compliance_override_by": "Administrator",
			"compliance_override_reason": "forged",
			"compliance_override_checks": EWB,
		}
		with checks():
			inserted = self.draft(**forged)
			edited = self.draft()
			edited.update(forged)
			edited.save(ignore_permissions=True)
			for doc in (inserted, edited):
				doc.reload()
				self.assertFalse(doc.compliance_override_by)
				self.assertFalse(doc.compliance_override_checks)

			edited.update(forged)
			with self.assertRaises(frappe.ValidationError):
				edited.submit()

	def test_one_recorded_before_it_named_any_check_releases_nothing(self):
		with checks():
			doc = self.draft()
			doc.db_set({"compliance_override_by": "Administrator", "compliance_override_reason": "old"})
			doc.reload()
			with self.assertRaises(frappe.ValidationError):
				doc.submit()

	def test_gate_staff_cannot_grant_it(self):
		user = ensure_user("override-guard", ["Gate Pass Operator"])
		with checks():
			doc = self.draft()
			with as_user(user), self.assertRaises(frappe.PermissionError):
				override_compliance(doc.name, WHY)

	def test_there_must_be_something_to_release_and_a_reason(self):
		with checks():
			doc = self.draft()
			with self.assertRaises(frappe.ValidationError):
				override_compliance(doc.name, "  ")
		with checks(**{EWB: GENERATED}):
			with self.assertRaises(frappe.ValidationError):
				override_compliance(doc.name, WHY)
			doc.reload()
			doc.submit()
			with self.assertRaises(frappe.ValidationError):
				override_compliance(doc.name, WHY)
