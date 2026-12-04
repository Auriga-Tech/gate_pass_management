"""Switched-off features leave the menu and the workspace, not just the dashboard."""

import json

import frappe
from frappe.tests.utils import FrappeTestCase

from gate_pass_management.tests.utils import as_user, ensure_user, setting
from gate_pass_management.utils import features

DESK = features.DESK
SWITCHES = tuple(features.FEATURES.values())
PAGE = json.dumps({"name": DESK, "title": DESK, "public": 1})


def switched(value: int):
	return setting(**dict.fromkeys(SWITCHES, value))


def flat(table):
	return {entry for entries in table.values() for entry in entries}


def booted_menu() -> list[tuple]:
	"""The menu as this Frappe release boots it, after the app's hook."""
	import frappe.boot

	if hasattr(frappe.boot, "get_module_sidebars"):
		bootinfo = frappe._dict(module_sidebars=frappe.boot.get_module_sidebars())
		features.extend_bootinfo(bootinfo)
		items = bootinfo.module_sidebars[DESK]["items"]
	else:
		bootinfo = frappe._dict(
			workspace_sidebar_item=frappe.boot.get_sidebar_items(
				frappe.get_all("Workspace", pluck="name")
			)
		)
		features.extend_bootinfo(bootinfo)
		items = bootinfo.workspace_sidebar_item[DESK.lower()]["items"]
	return [(i["link_type"], i["link_to"]) for i in items if i["type"] == "Link"]


def workspace_cards() -> set[str]:
	return {c.get("number_card_name") for c in features.get_desktop_page(PAGE)["number_cards"]["items"]}


def workspace_links() -> set[tuple]:
	groups = features.get_desktop_page(PAGE)["cards"]["items"]
	return {(i["link_type"], i["link_to"]) for group in groups for i in group["links"]}


class TestTheListsAreReal(FrappeTestCase):
	def test_every_entry_named_exists_and_is_on_the_desk(self):
		"""A renamed report or card would otherwise stay on show without a word."""
		with switched(1):
			menu = set(booted_menu())
			links = workspace_links()
			cards = workspace_cards()
		self.assertEqual(flat(features.LINKS) - menu, set(), "not in the menu")
		self.assertEqual(flat(features.LINKS) - links, set(), "not on the workspace")
		self.assertEqual(flat(features.NUMBER_CARDS) - cards, set(), "not on the workspace")

	def test_frappe_is_pointed_at_this_workspace_filter(self):
		overrides = frappe.get_hooks("override_whitelisted_methods")
		self.assertEqual(
			overrides["frappe.desk.desktop.get_desktop_page"][-1],
			"gate_pass_management.utils.features.get_desktop_page",
		)
		self.assertIn(
			"gate_pass_management.utils.features.extend_bootinfo", frappe.get_hooks("extend_bootinfo")
		)


class TestSwitchesRuleTheDesk(FrappeTestCase):
	def test_each_switch_takes_only_its_own_entries(self):
		with switched(1):
			menu, links, cards = set(booted_menu()), workspace_links(), workspace_cards()

		for part, switch in features.FEATURES.items():
			with self.subTest(part=part), switched(1), setting(**{switch: 0}):
				gone = set(features.LINKS.get(part, ()))
				self.assertEqual(menu - set(booted_menu()), gone)
				self.assertEqual(links - workspace_links(), gone)
				self.assertEqual(cards - workspace_cards(), set(features.NUMBER_CARDS.get(part, ())))

	def test_switching_back_on_brings_them_back(self):
		with switched(0):
			self.assertFalse(flat(features.LINKS) & set(booted_menu()))
		with switched(1):
			self.assertEqual(flat(features.LINKS) - set(booted_menu()), set())

	def test_it_holds_for_a_manager_as_for_the_administrator(self):
		user = ensure_user("features-manager", ["Gate Pass Manager"])
		with switched(0), as_user(user):
			self.assertFalse(flat(features.LINKS) & set(booted_menu()))
			self.assertFalse(flat(features.NUMBER_CARDS) & workspace_cards())
			self.assertTrue(workspace_cards(), "the other cards stay")

	def test_another_menu_is_left_alone(self):
		bootinfo = frappe._dict(
			module_sidebars={"Stock": {"items": [{"link_type": "Report", "link_to": "Discrepancy Register"}]}}
		)
		with switched(0):
			features.extend_bootinfo(bootinfo)
		self.assertEqual(len(bootinfo.module_sidebars["Stock"]["items"]), 1)
