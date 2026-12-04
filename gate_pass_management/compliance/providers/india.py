"""India compliance provider — E-Invoice (IRN) and E-Way Bill.

Reads state directly from the `india_compliance` app's own fields rather than
calling the GSTN, so a gate check costs nothing and works offline:

    Sales Invoice.irn, .einvoice_status, .ewaybill
    Delivery Note.ewaybill
    Purchase Invoice.ewaybill
    Purchase Receipt.ewaybill

The E-Way Bill threshold is worked out by `india_compliance` itself, from GST
Settings: one national amount (`e_waybill_threshold`), and a table of amounts for
movement within a state (`e_waybill_threshold_for_intrastate`). The statutory
limit is never hard-coded here — it changes and it varies by state.

Self-disables when `india_compliance` is not installed: every check reports Not
Applicable and the compliance section stays hidden. No hard dependency.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, get_link_to_form

from gate_pass_management.compliance.base import (
	FAILED,
	GENERATED,
	NOT_APPLICABLE,
	NOT_REQUIRED,
	PENDING,
	ComplianceCheck,
	ComplianceProvider,
	ComplianceResult,
)

CHECK_E_INVOICE = "IN_E_INVOICE"
CHECK_E_WAY_BILL = "IN_E_WAY_BILL"

# Which doctype carries which field. Kept as data so a schema change upstream is
# a one-line fix rather than a hunt through branches.
EWAYBILL_DOCTYPES = {
	"Sales Invoice": "ewaybill",
	"Delivery Note": "ewaybill",
	"Purchase Invoice": "ewaybill",
	"Purchase Receipt": "ewaybill",
}

EINVOICE_DOCTYPES = {"Sales Invoice": "irn"}


class IndiaComplianceProvider(ComplianceProvider):
	name = "India (GST)"

	@property
	def checks(self) -> tuple[ComplianceCheck, ...]:
		"""Built on access, not at import: the labels are translated for the site at hand.

		A class attribute would be translated once, in whichever language the first
		request happened to use, and then shared by every site served by the process.
		"""
		return (
			ComplianceCheck(
				code=CHECK_E_INVOICE,
				label=_("E-Invoice (IRN)"),
				description=_(
					"Electronic invoice registered with the IRP. Required for Sales Invoices "
					"once e-invoicing applies to the company."
				),
				applies_to_doctypes=tuple(EINVOICE_DOCTYPES),
				supports_threshold=False,
			),
			ComplianceCheck(
				code=CHECK_E_WAY_BILL,
				label=_("E-Way Bill"),
				description=_(
					"Electronic waybill required to transport goods above the state threshold."
				),
				applies_to_doctypes=tuple(EWAYBILL_DOCTYPES),
				supports_threshold=True,
			),
		)

	# -- availability ------------------------------------------------------

	def is_available(self) -> bool:
		return "india_compliance" in frappe.get_installed_apps()

	# -- evaluation --------------------------------------------------------

	def evaluate(self, check_code, gate_pass, source_doc) -> ComplianceResult:
		if check_code == CHECK_E_INVOICE:
			return self._check_e_invoice(gate_pass, source_doc)
		if check_code == CHECK_E_WAY_BILL:
			return self._check_e_way_bill(gate_pass, source_doc)
		return ComplianceResult(check_code, NOT_APPLICABLE, label=check_code)

	def _check_e_invoice(self, gate_pass, source_doc) -> ComplianceResult:
		label = _("E-Invoice (IRN)")
		doctype = source_doc.doctype if source_doc else None

		if doctype not in EINVOICE_DOCTYPES:
			return ComplianceResult(
				CHECK_E_INVOICE, NOT_APPLICABLE, label=label,
				message=_("E-Invoice does not apply to {0}.").format(_(doctype or "this document")),
			)

		gst_settings = self._gst_settings()
		if not gst_settings or not gst_settings.get("enable_e_invoice"):
			return ComplianceResult(
				CHECK_E_INVOICE, NOT_APPLICABLE, label=label,
				message=_("E-Invoicing is not enabled in GST Settings."),
			)

		status = (source_doc.get("einvoice_status") or "").strip()
		irn = (source_doc.get("irn") or "").strip()

		if status in ("Not Applicable", ""):
			# india_compliance sets Not Applicable when the company is below the
			# e-invoicing turnover threshold, or the transaction is exempt.
			if not irn and status == "Not Applicable":
				return ComplianceResult(
					CHECK_E_INVOICE, NOT_REQUIRED, label=label,
					message=_("E-Invoice is not applicable to this invoice."),
				)

		if irn:
			return ComplianceResult(
				CHECK_E_INVOICE, GENERATED, label=label, document_no=irn,
				message=_("IRN generated."),
				detail_url=self._url(source_doc),
			)

		if status in ("Failed", "Cancelled", "Pending Cancellation"):
			return ComplianceResult(
				CHECK_E_INVOICE, FAILED, label=label,
				message=_("E-Invoice status is {0}.").format(status),
				remediation=self._contact(source_doc, _("generate a fresh IRN")),
				detail_url=self._url(source_doc),
			)

		return ComplianceResult(
			CHECK_E_INVOICE, PENDING, label=label,
			message=_("IRN has not been generated for {0}.").format(source_doc.name),
			remediation=self._contact(source_doc, _("generate the E-Invoice")),
			detail_url=self._url(source_doc),
		)

	def _check_e_way_bill(self, gate_pass, source_doc) -> ComplianceResult:
		label = _("E-Way Bill")
		doctype = source_doc.doctype if source_doc else None

		if doctype not in EWAYBILL_DOCTYPES:
			return ComplianceResult(
				CHECK_E_WAY_BILL, NOT_APPLICABLE, label=label,
				message=_("E-Way Bill does not apply to {0}.").format(_(doctype or "this document")),
			)

		gst_settings = self._gst_settings()
		if not gst_settings or not gst_settings.get("enable_e_waybill"):
			return ComplianceResult(
				CHECK_E_WAY_BILL, NOT_APPLICABLE, label=label,
				message=_("E-Way Bill is not enabled in GST Settings."),
			)

		ewaybill = (source_doc.get(EWAYBILL_DOCTYPES[doctype]) or "").strip()
		# a return carries a negative total, but the goods on the vehicle are no less
		value = abs(flt(source_doc.get("base_grand_total") or source_doc.get("grand_total")))

		# decided before the threshold: a bill that exists passes whatever the limit is
		if ewaybill:
			return ComplianceResult(
				CHECK_E_WAY_BILL, GENERATED, label=label, document_no=ewaybill,
				message=_("E-Way Bill generated."),
				document_value=value,
				detail_url=self._url(source_doc),
				populates="eway_bill_no",
			)

		threshold = self._e_waybill_threshold(source_doc, gst_settings)

		if threshold is None:
			return ComplianceResult(
				CHECK_E_WAY_BILL, NOT_REQUIRED, label=label,
				message=_("E-Way Bill is not required for movement within this state."),
				document_value=value,
			)

		if value < threshold:
			return ComplianceResult(
				CHECK_E_WAY_BILL, NOT_REQUIRED, label=label,
				message=_("Value {0} is below the E-Way Bill threshold {1}.").format(
					frappe.format_value(value, {"fieldtype": "Currency"}),
					frappe.format_value(threshold, {"fieldtype": "Currency"}),
				),
				document_value=value, threshold_amount=threshold,
			)

		return ComplianceResult(
			CHECK_E_WAY_BILL, PENDING, label=label,
			message=_("E-Way Bill has not been generated for {0}.").format(source_doc.name),
			remediation=self._contact(source_doc, _("generate the E-Way Bill")),
			document_value=value, threshold_amount=threshold,
			detail_url=self._url(source_doc),
		)

	# -- helpers -----------------------------------------------------------

	def _gst_settings(self):
		try:
			return frappe.get_cached_doc("GST Settings")
		except Exception:
			return None

	def _e_waybill_threshold(self, source_doc, gst_settings) -> float | None:
		"""The value from which this document needs an E-Way Bill.

		india_compliance's own function rather than a copy of its rule: the national
		amount for supply between states, the state's amount within one. None means
		that state requires no E-Way Bill for movement within it.

		If a later release moves the function this raises, and the check reports
		that it could not be verified. It does not guess an amount.
		"""
		from india_compliance.gst_india.utils.e_waybill import _get_e_waybill_threshold

		threshold = _get_e_waybill_threshold(source_doc, gst_settings)
		return None if threshold is None else flt(threshold)

	def _contact(self, source_doc, action: str) -> str:
		owner = source_doc.get("owner")
		who = frappe.utils.get_fullname(owner) if owner else None
		if who:
			return _("Ask {0} (who created {1}) to {2}.").format(
				frappe.bold(who), source_doc.name, action
			)
		return _("Ask the team that created {0} to {1}.").format(source_doc.name, action)

	def _url(self, source_doc) -> str:
		return f"/app/{frappe.scrub(source_doc.doctype).replace('_', '-')}/{source_doc.name}"


PROVIDER = IndiaComplianceProvider()
