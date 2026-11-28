import json
import re

import frappe
from frappe import _
from frappe.utils import cint, cstr, escape_html, format_datetime, get_fullname, now_datetime

from chat_assistant.assistant import guard

DOCTYPE = "AI Conversation"
MAX_MESSAGES = 200
MAX_TEXT = 20000
MAX_BYTES = 2 * 1024 * 1024
TITLE = 80
LIST_LIMIT = 200
KEEP = {"role", "text", "at", "log", "rating", "table", "action", "links", "error", "stopped", "files", "evidence", "scenario"}


def _shared_with_me(name):
	return bool(frappe.db.exists("DocShare", {"share_doctype": DOCTYPE, "share_name": name, "user": frappe.session.user, "read": 1}))


def _own(name, read_only=False):
	"""The conversation, only for its owner; with read_only, also for someone it was shared with."""
	name = guard.text(name, _("Conversation"), 140, required=True)
	owner = frappe.db.get_value(DOCTYPE, name, "owner")
	if not owner:
		frappe.throw(_("This conversation no longer exists."), frappe.DoesNotExistError)
	if owner != frappe.session.user and not (read_only and _shared_with_me(name)):
		frappe.throw(_("This conversation belongs to someone else."), frappe.PermissionError)
	return frappe.get_doc(DOCTYPE, name)


def _clean(messages):
	if isinstance(messages, str):
		try:
			messages = json.loads(messages or "[]")
		except ValueError:
			frappe.throw(_("The conversation is not valid."))
	if not isinstance(messages, list):
		frappe.throw(_("The conversation is not valid."))
	out = []
	for row in messages[-MAX_MESSAGES:]:
		if not isinstance(row, dict) or row.get("role") not in ("user", "bot"):
			continue
		row = {key: value for key, value in row.items() if key in KEEP}
		row["text"] = cstr(row.get("text"))[:MAX_TEXT]
		if isinstance(row.get("action"), dict):
			row["action"] = {key: value for key, value in row["action"].items() if key != "busy"}
		if "scenario" in row and not isinstance(row["scenario"], dict):
			row.pop("scenario")
		if "evidence" in row:
			row["evidence"] = [source for source in row["evidence"] if isinstance(source, dict)][:8] if isinstance(row["evidence"], list) else []
		if "files" in row:
			# Only the label and link of each attachment; the file itself stays a private File.
			row["files"] = [{key: cstr(file.get(key))[:300] for key in ("name", "file_name", "url")} for file in row["files"] if isinstance(file, dict)][:3] if isinstance(row["files"], list) else []
		out.append(row)
	if len(json.dumps(out, default=str)) > MAX_BYTES:
		frappe.throw(_("This conversation is too long to save. Start a new chat."))
	return out


def _title(messages):
	first = next((row["text"] for row in messages if row["role"] == "user" and row["text"].strip()), "")
	text = re.sub(r"\s+", " ", first).strip()
	return (text[: TITLE - 1] + "…") if len(text) > TITLE else (text or _("New chat"))


@frappe.whitelist()
def chats(search=None):
	"""The person's own conversations, newest first; pinned ones on top."""
	filters = {"owner": frappe.session.user}
	words = re.sub(r"\s+", " ", cstr(search)).strip()[:100]
	if words:
		filters["title"] = ("like", f"%{words}%")
	mine = frappe.get_all(DOCTYPE, filters=filters, fields=["name", "title", "pinned", "last_activity", "message_count"],
		order_by="pinned desc, last_activity desc", limit_page_length=LIST_LIMIT)
	shared = frappe.get_all("DocShare", filters={"share_doctype": DOCTYPE, "user": frappe.session.user, "read": 1}, pluck="share_name")
	if shared:
		others = {key: value for key, value in filters.items() if key != "owner"}
		others["name"] = ("in", shared)
		for row in frappe.get_all(DOCTYPE, filters=others, fields=["name", "title", "last_activity", "message_count", "owner"], order_by="last_activity desc", limit_page_length=LIST_LIMIT):
			mine.append({**row, "pinned": 0, "shared": 1, "shared_by": get_fullname(row.owner)})
	return mine


@frappe.whitelist()
def get(name):
	doc = _own(name, read_only=True)
	mine = doc.owner == frappe.session.user
	messages = json.loads(doc.messages or "[]")
	if not mine:
		# Someone the chat is shared with sees the evidence only for records they may open themselves.
		from chat_assistant.assistant import evidence
		for row in messages:
			if isinstance(row, dict) and row.get("evidence"):
				row["evidence"] = evidence.visible(row["evidence"])
	return {"name": doc.name, "title": doc.title, "pinned": doc.pinned if mine else 0, "messages": messages,
		"read_only": not mine, "shared_by": None if mine else get_fullname(doc.owner)}


@frappe.whitelist(methods=["POST"])
def save(messages, name=None):
	"""Keep the chat in ERPNext. A new chat is created on its first message and named after it."""
	rows = _clean(messages)
	if not rows:
		return {"name": name or None}
	if name:
		doc = _own(name)
	else:
		doc = frappe.new_doc(DOCTYPE)
		doc.title = _title(rows)
	doc.messages = json.dumps(rows, default=str)
	doc.message_count = len(rows)
	doc.last_activity = now_datetime()
	doc.save(ignore_permissions=True) if not doc.is_new() else doc.insert(ignore_permissions=True)
	return {"name": doc.name, "title": doc.title}


@frappe.whitelist(methods=["POST"])
def rename(name, title):
	doc = _own(name)
	doc.title = guard.text(title, _("Title"), TITLE, required=True)
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "title": doc.title}


@frappe.whitelist(methods=["POST"])
def pin(name, pinned):
	doc = _own(name)
	doc.pinned = 1 if cint(pinned) else 0
	doc.save(ignore_permissions=True)
	return {"name": doc.name, "pinned": doc.pinned}


@frappe.whitelist(methods=["POST"])
def delete(name):
	doc = _own(name)
	frappe.delete_doc(DOCTYPE, doc.name, ignore_permissions=True)
	return {"deleted": doc.name}


@frappe.whitelist()
def shared_with(name):
	doc = _own(name)
	return [{"user": user, "full_name": get_fullname(user)} for user in frappe.get_all("DocShare", filters={"share_doctype": DOCTYPE, "share_name": doc.name, "read": 1}, pluck="user") if user]


@frappe.whitelist(methods=["POST"])
def share(name, users):
	"""Let other people read this chat. They see everything in it, so only its owner can share it."""
	from frappe.share import add_docshare
	doc = _own(name)
	users = frappe.parse_json(users) if isinstance(users, str) else (users or [])
	if not isinstance(users, list) or not users:
		frappe.throw(_("Pick who to share it with."))
	done = []
	for user in users[:50]:
		user = cstr(user).strip()
		if not user or user == doc.owner or not frappe.db.get_value("User", {"name": user, "enabled": 1, "user_type": "System User"}):
			continue
		add_docshare(DOCTYPE, doc.name, user, read=1, write=0, share=0, flags={"ignore_share_permission": True}, notify=1)
		done.append(user)
	if not done:
		frappe.throw(_("None of these people can be given this chat."))
	return shared_with(doc.name)


@frappe.whitelist(methods=["POST"])
def unshare(name, user):
	from frappe.share import remove
	doc = _own(name)
	remove(DOCTYPE, doc.name, guard.text(user, _("User"), 140, required=True), flags={"ignore_share_permission": True, "ignore_permissions": True})
	return shared_with(doc.name)


def _page(doc):
	from chat_assistant.assistant import provider, schedules
	assistant = escape_html(provider.name())
	parts = [f"<h2>{escape_html(doc.title)}</h2>",
		f'<p class="meta">{escape_html(get_fullname(doc.owner))} · {format_datetime(doc.last_activity or doc.modified, "d MMM yyyy, h:mm a")} · {doc.message_count or 0} {_("messages")}</p>']
	for row in json.loads(doc.messages or "[]"):
		if row.get("role") == "user":
			parts.append(f'<div class="q"><b>{escape_html(get_fullname(doc.owner))}</b><p>{escape_html(row.get("text") or "")}</p></div>')
			continue
		body = schedules.html(row.get("text") or "", row.get("table") if isinstance(row.get("table"), dict) else None)
		action = row.get("action") if isinstance(row.get("action"), dict) else None
		if action:
			cells = "".join(f"<tr><td>{escape_html(cstr(item.get('label')))}</td><td>{escape_html(cstr(item.get('value')))}</td></tr>" for item in action.get("rows") or [])
			body += f'<div class="card"><b>{escape_html(cstr(action.get("title")))}</b><table>{cells}</table></div>'
		parts.append(f'<div class="a{" err" if row.get("error") else ""}"><b>{assistant}</b>{body}</div>')
	style = """<style>body{font-family:Inter,Arial,sans-serif;font-size:12px;color:#0f172a;line-height:1.5}h2{margin:0 0 4px;font-size:18px}.meta{color:#64748b;margin:0 0 18px}
	.q,.a{margin:0 0 14px;padding:10px 12px;border-radius:10px}.q{background:#eef1f7}.a{border:1px solid #e5e9f0}.err{border-color:#fecaca;background:#fef2f2}
	.q b,.a > b{display:block;margin-bottom:4px;font-size:11px;color:#4338ca}p{margin:0 0 6px}table{border-collapse:collapse;margin-top:6px;width:100%}td,th{border:1px solid #e5e9f0;padding:4px 6px;font-size:11px;text-align:left}
	.card{margin-top:8px;padding:8px;border:1px solid #c7d2fe;border-radius:8px;background:#f5f3ff}a{color:#4338ca;text-decoration:none}</style>"""
	return style + "".join(parts)


@frappe.whitelist()
def export_pdf(name):
	"""The chat as a PDF, for its owner or someone it was shared with."""
	from frappe.utils.pdf import get_pdf
	doc = _own(name, read_only=True)
	frappe.local.response.filename = re.sub(r"[^\w\- ]+", "", doc.title or "chat").strip()[:60] + ".pdf"
	frappe.local.response.filecontent = get_pdf(_page(doc))
	frappe.local.response.type = "download"
