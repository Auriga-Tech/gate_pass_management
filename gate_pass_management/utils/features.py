"""What the desk shows for the features switched off in Gate Pass Settings.

One list of switches, used by the dashboard, the menu and the workspace. Nothing
is deleted or saved again: the entries are left out of what is sent to the
browser, so switching a feature back on brings them back on the next reload.

The two hooks used here apply to everyone, Administrator included, which a
permission hook would not.
"""

import frappe
from frappe.desk.desktop import get_desktop_page as core_get_desktop_page
from frappe.utils import cint

from gate_pass_management.utils import guards

# the name of the app's menu and of its workspace
DESK = "Gate Pass Management"

# feature -> the Gate Pass Settings switch that turns it on
FEATURES = {
	"returnable": "enable_returnable",
	"discrepancy": "enable_discrepancy",
	"compliance": "enable_compliance_checks",
	"valuation": "enable_valuation",
}

# menu entries, and the workspace's links to the same places
LINKS = {
	"returnable": (("Report", "Pending Returnable Gate Passes"),),
	"discrepancy": (
		("Report", "Discrepancy Register"),
		("DocType", "Gate Pass Discrepancy Reason"),
	),
	"compliance": (("Report", "Compliance Exceptions"),),
}

NUMBER_CARDS = {
	"returnable": ("Gate Pass Overdue Returns",),
	"discrepancy": ("Gate Pass Discrepancies",),
	"compliance": ("Gate Pass Compliance Pending",),
}


def features() -> dict[str, bool]:
	settings = guards.get_settings()
	return {part: bool(cint(settings.get(switch))) for part, switch in FEATURES.items()}


def _switched_off(table: dict) -> set:
	on = features()
	return {entry for part, entries in table.items() if not on[part] for entry in entries}


def _is_shown(link, hidden: set) -> bool:
	return (link.get("link_type"), link.get("link_to")) not in hidden


def extend_bootinfo(bootinfo):
	"""Leave the menu entries of switched-off features out of the desk."""
	# newer Frappe 16 releases key the menus by title, earlier ones by lowercased title
	sidebars = [
		sidebar
		for sidebar in (
			(bootinfo.get("module_sidebars") or {}).get(DESK),
			(bootinfo.get("workspace_sidebar_item") or {}).get(DESK.lower()),
		)
		if sidebar
	]
	if not sidebars:
		return

	hidden = _switched_off(LINKS)
	for sidebar in sidebars:
		sidebar["items"] = [item for item in sidebar["items"] if _is_shown(item, hidden)]


@frappe.whitelist()
@frappe.read_only()
def get_desktop_page(page: str):
	"""Frappe's workspace contents, less what a switched-off feature owns.

	Every workspace comes through here; only this app's is touched.
	"""
	data = core_get_desktop_page(page)
	if data and (frappe.parse_json(page) or {}).get("name") == DESK:
		_hide_on_workspace(data)
	return data


def _hide_on_workspace(data: dict):
	cards = _switched_off(NUMBER_CARDS)
	data["number_cards"]["items"] = [
		card for card in data["number_cards"]["items"] if card.get("number_card_name") not in cards
	]

	hidden = _switched_off(LINKS)
	groups = []
	for group in data["cards"]["items"]:
		links = [link for link in group["links"] if _is_shown(link, hidden)]
		if links:
			groups.append({**group, "links": links})
	data["cards"]["items"] = groups
