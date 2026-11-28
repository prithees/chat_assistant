"""Agent profiles: one agent, set up per department.

A profile steers which tools are offered, adds notes for the AI and gives starter questions. It can only narrow or steer:
every tool still checks the person's own permissions, a company AI Tool is offered only to its own roles, and a hidden tool
cannot be run at all while the profile is active. Nothing here is specific to one site; profiles are plain records."""

import re

import frappe
from frappe import _
from frappe.utils import cstr

DOCTYPE = "AI Profile"
CHOICE = "chat_assistant_profile"
GENERAL = "-"
CACHE = "chat_assistant:profiles"
MAX_NOTES = 1500
MAX_STARTERS = 6


def forget():
	frappe.cache.delete_value(CACHE)
	frappe.local.chat_assistant_profile = None


def _names(text):
	return [name for name in dict.fromkeys(re.split(r"[\s,]+", cstr(text).strip())) if name]


def _all():
	rows = frappe.cache.get_value(CACHE)
	if rows is None:
		rows = []
		if frappe.db.table_exists(DOCTYPE):
			for name in frappe.get_all(DOCTYPE, filters={"enabled": 1}, pluck="name", order_by="name asc"):
				doc = frappe.get_doc(DOCTYPE, name)
				rows.append({"name": doc.name, "roles": sorted({row.role for row in doc.get("roles") or []}), "default": bool(doc.use_by_default),
					"prefer": _names(doc.prefer_tools), "hide": _names(doc.hide_tools), "notes": cstr(doc.notes).strip(),
					"starters": [line.strip() for line in cstr(doc.starters).splitlines() if line.strip()][:MAX_STARTERS]})
		frappe.cache.set_value(CACHE, rows)
	return rows


def available(user=None):
	"""The profiles this person may use: those with no roles, or with one of their roles."""
	roles = set(frappe.get_roles(user or frappe.session.user))
	return [row for row in _all() if not row["roles"] or roles & set(row["roles"])]


def active(user=None):
	"""The profile in use: the person's own choice while it still fits them, else the one default profile for their roles."""
	user = user or frappe.session.user
	if frappe.flags.chat_assistant_no_profile:
		return None
	cached = getattr(frappe.local, "chat_assistant_profile", None)
	if cached is not None and cached.get("user") == user:
		return cached.get("row")
	fits = available(user)
	chosen = frappe.defaults.get_user_default(CHOICE, user)
	if chosen == GENERAL:
		row = None
	else:
		row = next((item for item in fits if item["name"] == chosen), None)
		if row is None:
			# Only when exactly one default fits: someone with many roles (an administrator) is not pushed into one department.
			defaults = [item for item in fits if item["default"] and item["roles"]]
			row = defaults[0] if len(defaults) == 1 else None
	frappe.local.chat_assistant_profile = {"user": user, "row": row}
	return row


def choose(name, user=None):
	user = user or frappe.session.user
	if name and name != GENERAL and not any(row["name"] == name for row in available(user)):
		frappe.throw(_("You cannot use the profile {0}.").format(name), frappe.PermissionError)
	frappe.defaults.set_user_default(CHOICE, name or GENERAL, user)
	frappe.local.chat_assistant_profile = None
	return active(user)


def hidden(user=None):
	row = active(user)
	return set(row["hide"]) if row else set()


def apply(offered, user=None):
	"""The tools to offer under the active profile: hidden ones removed, preferred ones added only from what this person may
	already use (built-in tools, and company AI Tools their roles allow)."""
	row = active(user)
	if not row:
		return offered
	from chat_assistant.assistant import custom, erp, tools
	have = {tool["name"] for tool in offered}
	usable = {tool["name"]: tool for tool in custom.schemas()}
	for tool in tools.TOOLS:
		usable.setdefault(tool["name"], tool)
	if not erp.available():
		from chat_assistant.assistant.choose import ERP_ONLY
		usable = {name: tool for name, tool in usable.items() if name not in ERP_ONLY}
	extra = [usable[name] for name in row["prefer"] if name in usable and name not in have]
	return [tool for tool in offered + extra if tool["name"] not in set(row["hide"])]


def prompt(user=None):
	row = active(user)
	if not row or not row["notes"]:
		return ""
	return (f"\nThis chat uses the {row['name']} profile. Its notes (follow them when they apply; figures and records still come only from tools):\n"
		+ "\n".join(f"- {line.strip()}" for line in row["notes"].splitlines() if line.strip()))


def starters(user=None):
	row = active(user)
	return list(row["starters"]) if row else []


def summary(user=None):
	row = active(user)
	return {"profiles": [{"name": item["name"]} for item in available(user)], "profile": row["name"] if row else None}


def validate_profile(doc):
	from chat_assistant.assistant import tools
	known = {tool["name"] for tool in tools.TOOLS} | set(frappe.get_all("AI Tool", pluck="name") if frappe.db.table_exists("AI Tool") else [])
	prefer, hide = _names(doc.prefer_tools), _names(doc.hide_tools)
	unknown = [name for name in prefer + hide if name not in known]
	if unknown:
		frappe.throw(_("These are not tools of the assistant: {0}.").format(", ".join(unknown)))
	both = set(prefer) & set(hide)
	if both:
		frappe.throw(_("A tool cannot be both offered and hidden: {0}.").format(", ".join(sorted(both))))
	if len(cstr(doc.notes)) > MAX_NOTES:
		frappe.throw(_("Keep the notes under {0} characters.").format(MAX_NOTES))
	doc.prefer_tools, doc.hide_tools = "\n".join(prefer), "\n".join(hide)
