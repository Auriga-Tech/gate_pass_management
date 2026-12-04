"""The app on the desk: its tile, logo, sidebar and workspace.

All of this fails quietly. A wrong link renders as a dead entry, a content block
whose label matches no child row is simply not drawn, and a leftover SVG icon
silently wins over the configured logo. So each is checked against what exists.
"""

import json
import pathlib

import frappe
from frappe.tests.utils import FrappeTestCase

from gate_pass_management import hooks
from gate_pass_management.tests.utils import as_user, ensure_user
from gate_pass_management.utils.permissions import has_app_permission

APP = pathlib.Path(frappe.get_app_path("gate_pass_management"))
TITLE = "Gate Pass Management"


def read(*parts):
	return json.loads(APP.joinpath(*parts).read_text(encoding="utf-8"))


def tile():
	return read("desktop_icon", "gate_pass_management.json")


def sidebar():
	return read("workspace_sidebar", "gate_pass_management.json")


def module_sidebar():
	"""The same menu as the document newer Frappe 16 releases import."""
	return read("gate_pass_management", "sidebar", "gate_pass_management", "gate_pass_management.json")


def workspace():
	return read("gate_pass_management", "workspace", "gate_pass_management", "gate_pass_management.json")


def asset(url: str) -> pathlib.Path:
	prefix = "/assets/gate_pass_management/"
	assert url.startswith(prefix), url
	return APP / "public" / url[len(prefix):]


class TestTheAppTile(FrappeTestCase):
	def test_the_tile_is_an_app_that_opens_in_the_same_tab(self):
		"""An `External` link is opened in a new browser tab by the desk."""
		self.assertEqual(tile()["icon_type"], "App")
		self.assertEqual(tile()["link_type"], "Workspace Sidebar")
		self.assertEqual(tile()["link_to"], sidebar()["title"])

	def test_the_logo_exists_and_is_the_same_everywhere(self):
		entry = hooks.add_to_apps_screen[0]
		self.assertEqual(entry["logo"], tile()["logo_url"])
		self.assertTrue(asset(entry["logo"]).is_file(), entry["logo"])
		self.assertEqual(asset(entry["logo"]).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

	def test_no_svg_icon_shadows_the_logo(self):
		"""The desk prefers public/icons/desktop_icons/<style>/<label>.svg over logo_url."""
		self.assertEqual(list((APP / "public").glob("icons/desktop_icons/*/gate_pass_management.svg")), [])

	def test_the_site_logo_is_left_alone(self):
		"""`app_logo_url` would replace ERPNext's or Frappe's logo across the site."""
		self.assertFalse(hasattr(hooks, "app_logo_url"))

	def test_the_route_is_the_workspace(self):
		self.assertEqual(hooks.add_to_apps_screen[0]["route"], "/desk/" + frappe.utils.slug(TITLE))

	def test_the_site_has_the_shipped_tile(self):
		stored = frappe.db.get_value(
			"Desktop Icon", TITLE, ["icon_type", "link_type", "logo_url", "app", "hidden"], as_dict=True
		)
		self.assertEqual(
			(stored.icon_type, stored.link_type, stored.logo_url, stored.app, stored.hidden),
			("App", "Workspace Sidebar", tile()["logo_url"], "gate_pass_management", 0),
		)


class TestWhoSeesTheApp(FrappeTestCase):
	def test_gate_staff_see_it(self):
		user = ensure_user("desk-guard", ["Gate Pass Operator"])
		with as_user(user):
			self.assertTrue(has_app_permission())

	def test_someone_with_no_gate_pass_access_does_not(self):
		user = ensure_user("desk-outsider", [])
		with as_user(user):
			self.assertFalse(has_app_permission())


class TestTheSidebar(FrappeTestCase):
	def links(self):
		return [i for i in sidebar()["items"] if i["type"] == "Link"]

	def test_every_entry_points_at_something_that_exists(self):
		missing = [
			f'{i["label"]} -> {i["link_type"]} {i["link_to"]}'
			for i in self.links()
			if not frappe.db.exists(i["link_type"], i["link_to"])
		]
		self.assertEqual(missing, [])

	def test_every_report_the_app_ships_is_reachable(self):
		shipped = set(frappe.get_all("Report", filters={"module": TITLE, "is_standard": "Yes"}, pluck="name"))
		linked = {i["link_to"] for i in self.links() if i["link_type"] == "Report"}
		self.assertEqual(shipped - linked, set())

	def test_it_opens_on_the_workspace(self):
		first = self.links()[0]
		self.assertEqual((first["link_type"], first["link_to"]), ("Workspace", TITLE))

	def test_both_files_hold_the_same_menu(self):
		"""Earlier 16 releases import one file and newer ones the other."""

		def shape(doc):
			keys = ("type", "label", "link_type", "link_to", "icon", "child", "indent", "keep_closed")
			return [
				tuple(i.get(k) for k in keys if i["type"] == "Link" or k not in ("link_type", "link_to"))
				for i in doc["items"]
			]

		self.assertEqual(shape(module_sidebar()), shape(sidebar()))
		self.assertEqual(
			(module_sidebar()["title"], module_sidebar()["module"], module_sidebar()["app"]),
			(TITLE, TITLE, "gate_pass_management"),
		)

	def test_the_dashboard_follows_home(self):
		second = self.links()[1]
		self.assertEqual((second["link_type"], second["link_to"]), ("Page", "gate-pass-dashboard"))

	def test_the_site_has_the_shipped_sidebar(self):
		doctype = "Sidebar" if frappe.db.table_exists("Sidebar") else "Workspace Sidebar"
		stored = frappe.get_doc(doctype, TITLE)
		self.assertEqual((stored.app, stored.standard), ("gate_pass_management", 1))
		self.assertEqual([i.label for i in stored.items], [i["label"] for i in sidebar()["items"]])


class TestTheWorkspace(FrappeTestCase):
	def test_every_block_has_the_row_it_names(self):
		"""Frappe matches a block to its row by label and draws nothing on a miss."""
		ws = workspace()
		rows = {
			"shortcut": ("shortcut_name", {s["label"] for s in ws["shortcuts"]}),
			"number_card": ("number_card_name", {c["label"] for c in ws["number_cards"]}),
			"chart": ("chart_name", {c["label"] for c in ws["charts"]}),
			"card": ("card_name", {l["label"] for l in ws["links"] if l["type"] == "Card Break"}),
		}
		unmatched = []
		for block in json.loads(ws["content"]):
			if block["type"] in rows:
				key, labels = rows[block["type"]]
				if block["data"][key] not in labels:
					unmatched.append((block["type"], block["data"][key]))
		self.assertEqual(unmatched, [])

	def test_every_shortcut_and_number_card_is_on_the_page(self):
		ws = workspace()
		blocks = json.loads(ws["content"])
		shown = {b["data"].get("shortcut_name") or b["data"].get("number_card_name") for b in blocks}
		defined = {r["label"] for r in ws["shortcuts"] + ws["number_cards"]}
		self.assertEqual(defined - shown, set())

	def test_the_shortcuts_point_at_something_that_exists(self):
		for shortcut in workspace()["shortcuts"]:
			with self.subTest(shortcut=shortcut["label"]):
				self.assertTrue(frappe.db.exists(shortcut["type"], shortcut["link_to"]))

	def test_the_page_belongs_to_the_app(self):
		"""Newer 16 releases read the app from the module, not from the workspace."""
		if frappe.get_meta("Workspace").has_field("app"):
			app = frappe.db.get_value("Workspace", TITLE, "app")
		else:
			app = frappe.db.get_value("Module Def", frappe.db.get_value("Workspace", TITLE, "module"), "app_name")
		self.assertEqual(app, "gate_pass_management")
