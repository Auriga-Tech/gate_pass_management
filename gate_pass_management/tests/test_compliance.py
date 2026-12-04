"""What a compliance check writes back onto the gate pass.

The runner is jurisdiction neutral, so a provider says which Gate Pass field
should receive its document number (`populates`) and the runner copies it. The
India provider uses this to put the source document's E-Way Bill number on the
pass, where the operator would otherwise have to key it by hand.

The provider is exercised with a stub GST Settings and a plain source document,
because the `india_compliance` app that normally supplies them is not part of
this app's test site.
"""

import contextlib
import sys
import types
from unittest import mock

import frappe
from frappe.tests.utils import FrappeTestCase

from gate_pass_management.compliance import runner
from gate_pass_management.compliance.base import (
	GENERATED,
	NOT_REQUIRED,
	PENDING,
	PROVIDER_UNAVAILABLE,
	ComplianceResult,
)
from gate_pass_management.compliance.providers.india import (
	CHECK_E_WAY_BILL,
	IndiaComplianceProvider,
)
from gate_pass_management.tests.utils import ensure_masters, make_gate_pass

EWAYBILL = "341000000001"
UPSTREAM = "india_compliance.gst_india.utils.e_waybill"


def national(doc, settings):
	"""What india_compliance answers for supply between states."""
	return settings.e_waybill_threshold


@contextlib.contextmanager
def india_compliance(threshold=national):
	"""Stand in for the one india_compliance function the provider calls."""
	module = types.ModuleType(UPSTREAM)
	module._get_e_waybill_threshold = threshold
	# only this one entry: mock.patch.dict would also evict whatever Frappe
	# imports meanwhile, and its classes would then be imported a second time
	before = sys.modules.get(UPSTREAM)
	sys.modules[UPSTREAM] = module
	try:
		yield
	finally:
		if before is None:
			del sys.modules[UPSTREAM]
		else:
			sys.modules[UPSTREAM] = before


def gst_settings():
	# `e_waybill_threshold` is a single amount in GST Settings, not a table
	return frappe._dict(
		enable_e_waybill=1, e_waybill_threshold=50000.0, e_waybill_threshold_for_intrastate=[]
	)


def check_e_way_bill(threshold=national, **source):
	"""The check as the runner calls it, crashes caught."""
	provider = IndiaComplianceProvider()
	values = {"doctype": "Delivery Note", "name": "DN-STUB", "grand_total": 100000, "owner": None}
	source_doc = frappe._dict(values | source)
	with (
		india_compliance(threshold),
		mock.patch.object(provider, "is_available", return_value=True),
		mock.patch.object(provider, "_gst_settings", return_value=gst_settings()),
	):
		return provider.safe_evaluate(CHECK_E_WAY_BILL, frappe._dict(name="GP-STUB"), source_doc)


def result(status=GENERATED, document_no=EWAYBILL, populates="eway_bill_no"):
	return ComplianceResult(
		CHECK_E_WAY_BILL, status, label="E-Way Bill", document_no=document_no, populates=populates
	)


class TestPopulatedFields(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.masters = ensure_masters()

	def gate_pass(self, **fields):
		return make_gate_pass(self.masters, insert=False, **fields)

	def test_fills_an_empty_field(self):
		gp = self.gate_pass()
		runner.sync_to_gate_pass(gp, [result()])
		self.assertEqual(gp.eway_bill_no, EWAYBILL)

	def test_never_overwrites_what_the_operator_keyed(self):
		"""The number on the paper in the driver's hand may differ from the
		system's. Replacing it silently would hide the discrepancy."""
		gp = self.gate_pass(eway_bill_no="OPERATOR-KEYED")
		runner.sync_to_gate_pass(gp, [result()])
		self.assertEqual(gp.eway_bill_no, "OPERATOR-KEYED")

	def test_a_check_that_did_not_pass_writes_nothing(self):
		gp = self.gate_pass()
		runner.sync_to_gate_pass(gp, [result(status=PENDING, document_no="NOT-REAL")])
		self.assertFalse(gp.eway_bill_no)

	def test_no_document_number_writes_nothing(self):
		gp = self.gate_pass()
		runner.sync_to_gate_pass(gp, [result(document_no=None)])
		self.assertFalse(gp.eway_bill_no)

	def test_a_field_that_does_not_exist_is_ignored(self):
		"""A third-party provider naming a field this version lacks must not
		take the gate pass down with it."""
		gp = self.gate_pass()
		runner.sync_to_gate_pass(gp, [result(populates="no_such_field")])
		self.assertFalse(gp.get("no_such_field"))


class TestIndiaProviderNamesTheField(FrappeTestCase):
	def test_a_generated_e_way_bill_populates_eway_bill_no(self):
		out = check_e_way_bill(ewaybill=EWAYBILL)
		self.assertEqual(out.status, GENERATED)
		self.assertEqual(out.document_no, EWAYBILL)
		self.assertEqual(out.populates, "eway_bill_no")

	def test_a_missing_one_populates_nothing(self):
		out = check_e_way_bill(ewaybill="")
		self.assertEqual(out.status, PENDING)
		self.assertIsNone(out.populates)


class TestTheEWayBillThreshold(FrappeTestCase):
	def test_the_amount_in_gst_settings_decides(self):
		"""This crashed with "'float' object is not iterable" on every dispatch."""
		for total, expected in ((49999, NOT_REQUIRED), (50000, PENDING), (50001, PENDING)):
			with self.subTest(total=total):
				out = check_e_way_bill(grand_total=total)
				self.assertEqual((out.status, out.threshold_amount), (expected, 50000.0))

	def test_a_states_own_amount_is_used_when_india_compliance_gives_one(self):
		out = check_e_way_bill(lambda doc, settings: 100000.0, grand_total=60000)
		self.assertEqual((out.status, out.threshold_amount), (NOT_REQUIRED, 100000.0))

	def test_a_state_that_does_not_require_one_within_it(self):
		out = check_e_way_bill(lambda doc, settings: None, grand_total=10_000_000)
		self.assertEqual((out.status, out.threshold_amount), (NOT_REQUIRED, None))

	def test_a_return_is_judged_on_the_size_of_its_negative_total(self):
		self.assertEqual(check_e_way_bill(grand_total=-100000).status, PENDING)

	def test_an_existing_e_way_bill_does_not_depend_on_the_threshold(self):
		def broken(doc, settings):
			raise RuntimeError("no threshold")

		self.assertEqual(check_e_way_bill(broken, ewaybill=EWAYBILL).status, GENERATED)


class TestACrashIsNotAVerdict(FrappeTestCase):
	def crashed(self):
		def broken(doc, settings):
			raise TypeError("'float' object is not iterable")

		return check_e_way_bill(broken)

	def test_the_row_says_it_could_not_be_checked(self):
		out = self.crashed()
		self.assertEqual(out.status, PROVIDER_UNAVAILABLE)
		self.assertIn("system error", out.message)

	def test_the_pass_is_not_marked_failed(self):
		"""Failed is what a rejected or cancelled document looks like."""
		self.assertEqual(runner.roll_up([self.crashed()]), "Pending")

	def test_it_still_does_not_count_as_passed(self):
		"""The gate stays closed: an unchecked dispatch is not a compliant one."""
		self.assertFalse(self.crashed().passed)
