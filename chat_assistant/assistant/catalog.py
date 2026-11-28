import frappe
from frappe.utils import strip_html_tags

from chat_assistant.assistant import extensions

KEY = "chat_assistant:catalog:2"
KEEP = {"Data", "Link", "Select", "Date", "Datetime", "Currency", "Float", "Int", "Check", "Percent", "Small Text", "Dynamic Link", "Time", "Phone", "Read Only", "Rating", "Duration"}
DATES = ("posting_date", "transaction_date", "date", "from_date", "attendance_date", "schedule_date", "expected_start_date", "time")
WIDTH = 14
SMALL = 30
FRAMEWORK_PUBLISHERS = ("frappe technologies", "frappe")
SKIP_TYPES = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading", "Table", "Table MultiSelect", "Password", "Image",
	"Attach Image", "Signature", "Geolocation", "Text Editor", "HTML Editor", "Code", "JSON", "Markdown Editor", "Long Text", "Barcode", "Icon"}


def custom_apps():
	apps = []
	for app in frappe.get_installed_apps():
		publisher = str((frappe.get_hooks("app_publisher", app_name=app) or [""])[0] or "").strip().lower()
		if app != "frappe" and publisher not in FRAMEWORK_PUBLISHERS and not publisher.startswith("frappe"):
			apps.append(app)
	return apps


def custom_modules():
	modules = []
	for app in custom_apps():
		modules.extend(frappe.get_module_list(app))
	return modules


def _has_rows(doctype):
	return frappe.db.table_exists(doctype) and bool(frappe.db.sql(f"SELECT 1 FROM `tab{doctype}` LIMIT 1"))


def _small(doctype):
	meta = frappe.get_meta(doctype)
	if meta.is_submittable or str(meta.autoname or "").lower() in ("hash", "uuid", "autoincrement") or not frappe.db.table_exists(doctype):
		return False
	return frappe.db.count(doctype) <= SMALL


def _index(parents, children):
	out = {}
	for name in list(parents) + [child for child in children if child not in parents]:
		meta = frappe.get_meta(name)
		labels = " ".join(str(df.label or df.fieldname) for df in meta.fields if df.fieldtype not in SKIP_TYPES)
		out[name] = f"{meta.module or ''} {labels}".lower()[:1500]
	return out


def _build():
	plain = {"istable": 0, "issingle": 0, "is_virtual": 0}
	own = frappe.get_all("DocType", filters={**plain, "module": ("in", custom_modules() or [""])}, pluck="name")
	customized = frappe.get_all("Custom Field", filters={"module": ("in", custom_modules() or [""])}, distinct=True, pluck="dt")
	extra = frappe.get_all("DocType", filters={**plain, "name": ("in", customized or [""])}, pluck="name")
	site = [name for name in frappe.get_all("DocType", filters=plain, pluck="name") if _has_rows(name)]
	parents = sorted(name for name in set(own) | set(extra) | set(site) if frappe.db.table_exists(name))
	children, owners = {}, {}
	for parent in parents:
		for df in frappe.get_meta(parent).fields:
			if df.fieldtype in ("Table", "Table MultiSelect") and df.options:
				children.setdefault(df.options, parent)
				if parent not in owners.setdefault(df.options, []):
					owners[df.options].append(parent)
	return {"parents": parents, "children": children, "owners": owners, "small": [name for name in parents if _small(name)], "index": _index(parents, children), "own": sorted(own)}


def catalog():
	cached = getattr(frappe.local, "chat_assistant_catalog", None)
	if cached is None:
		cached = frappe.cache.get_value(KEY)
		if not cached:
			cached = _build()
			frappe.cache.set_value(KEY, cached, expires_in_sec=3600)
		frappe.local.chat_assistant_catalog = cached
	return cached


def parents():
	return catalog()["parents"]


def children():
	return catalog()["children"]


def owners(child):
	"""Every catalogued parent whose table field holds this child doctype."""
	found = (catalog().get("owners") or {}).get(child)
	if found is None:
		parent = children().get(child)
		return [parent] if parent else []
	return found


def index():
	return catalog().get("index") or {}


def own():
	return catalog().get("own") or []


def small():
	return catalog().get("small") or []


def fields(doctype):
	return [df for df in frappe.get_meta(doctype).fields if df.fieldtype not in SKIP_TYPES]


def values(doctype):
	if doctype not in small():
		return []
	meta = frappe.get_meta(doctype)
	title = meta.title_field if meta.title_field and meta.title_field != "name" and meta.get_field(meta.title_field) else None
	if title:
		from chat_assistant.assistant import guard
		title = None if title in guard.masked(doctype) else title
	rows = frappe.get_list(doctype, fields=["name"] + ([title] if title else []), filters=extensions.table_filters(doctype, frappe.session.user), limit_page_length=SMALL + 1, order_by="name asc")
	out = []
	for row in rows:
		label = strip_html_tags(str(row.get(title) or "")).strip()[:40] if title else ""
		out.append(row.name if not label or label == row.name else f"{row.name} ({label})")
	return out


def key_fields(doctype):
	meta = frappe.get_meta(doctype)
	picked = []

	def add(fieldname):
		if fieldname and fieldname not in picked and len(picked) < WIDTH:
			df = meta.get_field(fieldname)
			if df and df.fieldtype in KEEP:
				picked.append(fieldname)

	add(meta.title_field)
	for test in (lambda df: df.in_list_view, lambda df: df.in_standard_filter, lambda df: df.fieldname == "status" or df.fieldname in DATES, lambda df: df.reqd,
			lambda df: df.bold, lambda df: not df.hidden):
		for df in meta.fields:
			if test(df):
				add(df.fieldname)
	return picked


def date_field(doctype):
	meta = frappe.get_meta(doctype)
	return next((name for name in DATES if meta.get_field(name)), "creation")


def title_field(doctype):
	meta = frappe.get_meta(doctype)
	return meta.title_field if meta.title_field and meta.get_field(meta.title_field) else None


def about(doctype):
	parent = " / ".join(owners(doctype))
	meta = frappe.get_meta(doctype)
	text = strip_html_tags(meta.description or "").strip().split("\n")[0][:200]
	return (f"rows of {parent}" if parent else doctype) + (f": {text}" if text else "")


def find(text):
	words = (text or "").lower()
	for name in sorted(parents(), key=len, reverse=True):
		low = name.lower()
		if any(f" {form} " in f" {words} " for form in (low, low + "s", low + "es", low[:-1] + "ies" if low.endswith("y") else low)):
			return name
	return None


def owner_of(name):
	name = str(name or "").strip()
	if not name:
		return None
	for doctype in parents():
		if frappe.db.exists(doctype, name):
			return doctype
	return None
