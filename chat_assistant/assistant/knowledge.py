import io
import os
import re
import time
import zipfile

import frappe
from frappe import _
from frappe.utils import formatdate, getdate, nowdate, strip_html_tags

from chat_assistant.assistant import catalog, extensions, guard

LONG_TYPES = ("Small Text", "Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor")
MAX_FILE = 5 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_PAGES = 60
MAX_SHEET_ROWS = 800
MAX_CONTENT = 200000
SCAN_SECONDS = 12
# Enough to reach every table that has long text on a full ERPNext site; SCAN_SECONDS is what bounds the time.
SCAN_TABLES = 160
MATCHES = 15
CHUNK = 1200
SNIPPET = 260
STOP = {"the", "and", "for", "are", "was", "with", "that", "this", "from", "have", "has", "not", "you", "how", "what", "when", "who", "why", "can", "our", "any"}


def words_of(text):
	return [word for word in dict.fromkeys(re.findall(r"[a-z0-9]+", str(text or "").lower())) if len(word) > 2 and word not in STOP]


def _plain(value):
	return re.sub(r"\s+", " ", strip_html_tags(str(value or ""))).strip()


def _snippet(text, words):
	text = _plain(text)
	low = text.lower()
	spots = [low.find(word) for word in words if low.find(word) >= 0]
	start = max(0, min(spots) - 60) if spots else 0
	return text[start:start + SNIPPET]


def read_bytes(name, content):
	extension = os.path.splitext(name or "")[1].lower()
	if extension == ".pdf":
		from pypdf import PdfReader
		reader = PdfReader(io.BytesIO(content))
		return "\n\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PAGES])
	if extension == ".docx":
		with zipfile.ZipFile(io.BytesIO(content)) as archive, archive.open("word/document.xml") as handle:
			xml = handle.read(MAX_XML).decode("utf-8", "ignore")
		parts = re.split(r"</w:p>", xml)
		return "\n\n".join(text for text in ("".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", part)) for part in parts) if text.strip())
	if extension in (".xlsx", ".xlsm"):
		from openpyxl import load_workbook
		book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
		lines = []
		for sheet in book.worksheets:
			for row in sheet.iter_rows(max_row=MAX_SHEET_ROWS, values_only=True):
				cells = [str(cell) for cell in row if cell is not None]
				if cells:
					lines.append(" | ".join(cells))
		return "\n".join(lines)
	if extension in (".txt", ".md", ".csv", ".tsv", ".log", ".json", ".html", ".htm"):
		return content[:MAX_FILE].decode("utf-8", "ignore")
	return None


def read_file(file_doc):
	if not file_doc.file_url or str(file_doc.file_url).startswith("http") or file_doc.is_folder:
		return None
	path = file_doc.get_full_path()
	if not os.path.isfile(path) or os.path.getsize(path) > MAX_FILE:
		return None
	with open(path, "rb") as handle:
		content = handle.read()
	try:
		return read_bytes(file_doc.file_name or path, content)
	except Exception:
		return None


def document_text(file_url):
	name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	return read_file(frappe.get_doc("File", name)) if name else None


def _visible(doctype, name):
	if not doctype or not name or not frappe.db.exists("DocType", doctype) or not frappe.db.exists(doctype, name):
		return False
	if not frappe.has_permission(doctype, "read", doc=name):
		return False
	extra = extensions.table_filters(doctype, frappe.session.user)
	return not extra or bool(frappe.get_list(doctype, filters=[[doctype, "name", "=", name]] + extra, pluck="name", limit_page_length=1))


def _like_filters(field, words):
	return [[field, "like", f"%{word}%"] for word in words]


def _conversation(words, doctype=None, name=None):
	out = []
	sources = (("Comment", "content", "reference_doctype", "reference_name", {"comment_type": "Comment"}, "comment_email"),
		("Communication", "content", "reference_doctype", "reference_name", {}, "sender"))
	for source, body, link, reference, base, author in sources:
		filters = dict(base)
		if doctype and name:
			filters.update({link: doctype, reference: name})
		rows = frappe.get_all(source, filters=filters, or_filters=_like_filters(body, words) if words else None, fields=[body, link, reference, author, "creation"], order_by="creation desc", limit_page_length=80)
		for row in rows:
			if _visible(row.get(link), row.get(reference)):
				out.append({"source": source, "doctype": row.get(link), "name": row.get(reference), "by": row.get(author), "on": str(row.creation)[:10], "text": _snippet(row.get(body), words)})
			if len(out) >= MATCHES:
				return out
	return out


def _long_fields(doctype):
	return guard.permitted(doctype, [df.fieldname for df in frappe.get_meta(doctype).fields if df.fieldtype in LONG_TYPES])


def _tables(wanted):
	readable = [name for name in catalog.parents() if name not in ("Comment", "Communication", "Version", "File", "AI Question", "AI Document", "Error Log", "Activity Log", "Access Log", "Route History", "Scheduled Job Log", "Email Queue", "Notification Log")]
	if wanted:
		return [name for name in wanted if name in catalog.parents()]
	own = set(catalog.own())
	return sorted(readable, key=lambda name: (name not in own, name))


def _in_fields(words, wanted):
	"""Records whose long text fields hold the words. Rows holding every word come first, and the scan goes on
	until it has enough of those, so a note naming both words is not crowded out by rows that hold just one."""
	out = []
	stop = time.time() + SCAN_SECONDS
	scanned = 0
	partial = False
	full = 0
	for doctype in _tables(wanted):
		if full >= MATCHES:
			break
		fields = _long_fields(doctype) if frappe.has_permission(doctype, "read") and not frappe.only_has_select_perm(doctype) else []
		if not fields:
			continue
		if scanned >= SCAN_TABLES or time.time() > stop:
			partial = True
			break
		scanned += 1
		guard.check_time(5)
		or_filters = [[field, "like", f"%{word}%"] for field in fields[:6] for word in words]
		for row in frappe.get_list(doctype, filters=extensions.table_filters(doctype, frappe.session.user), or_filters=or_filters, fields=["name"] + fields[:6], limit_page_length=3, order_by=f"`tab{doctype}`.`modified` desc"):
			texts = [str(row.get(field) or "").lower() for field in fields[:6]]
			score = sum(1 for word in words if any(word in text for text in texts))
			full += score == len(words)
			hit = max(fields[:6], key=lambda field: sum(1 for word in words if word in str(row.get(field) or "").lower()))
			out.append({"source": frappe.get_meta(doctype).get_label(hit), "doctype": doctype, "name": row.name, "text": _snippet(row.get(hit), words), "_score": score})
	out.sort(key=lambda row: -row["_score"])
	return [{key: value for key, value in row.items() if key != "_score"} for row in out], partial


def _file_names(words):
	out = []
	for row in frappe.get_all("File", or_filters=_like_filters("file_name", words), filters={"is_folder": 0, "attached_to_doctype": ("is", "set")}, fields=["file_name", "attached_to_doctype", "attached_to_name"], order_by="creation desc", limit_page_length=30):
		if _visible(row.attached_to_doctype, row.attached_to_name):
			out.append({"source": "File name", "doctype": row.attached_to_doctype, "name": row.attached_to_name, "text": row.file_name})
		if len(out) >= 8:
			break
	return out


def _record(doctype, name, words):
	if not _visible(doctype, name):
		return {"error": _("{0} {1} is not visible to you.").format(doctype, name)}
	doc = frappe.get_doc(doctype, name)
	found = _conversation(words, doctype, name)
	for field in _long_fields(doctype):
		text = _plain(doc.get(field))
		if text and (not words or any(word in text.lower() for word in words)):
			found.append({"source": frappe.get_meta(doctype).get_label(field), "doctype": doctype, "name": name, "text": _snippet(text, words) if words else text[:1500]})
	files = []
	for row in frappe.get_all("File", filters={"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0}, fields=["name"], order_by="creation desc", limit_page_length=8):
		file_doc = frappe.get_doc("File", row.name)
		text = _plain(read_file(file_doc))
		if not words or any(word in (file_doc.file_name or "").lower() or word in text.lower() for word in words):
			files.append({"file": file_doc.file_name, "text": (_snippet(text, words) if words else text[:1500]) or _("Its text cannot be read.")})
	return {"doctype": doctype, "name": name, "matches": found, "files": files}


def search_text(args):
	words = words_of(args.get("text"))
	doctype, name = args.get("doctype"), args.get("name")
	if doctype and name:
		if doctype not in catalog.parents():
			return {"error": _("{0} is not a document type on this site.").format(doctype)}
		return _record(doctype, name, words)
	if not words:
		return {"error": _("Give the words to search for.")}
	found = _conversation(words)
	fields, partial = _in_fields(words, [doctype] if doctype else args.get("doctypes"))
	found = found + fields + _file_names(words)
	return {"matches": found[:MATCHES * 2], "partial": partial, "note": _("File contents are only read when a record is named.")}


def _chunks(text):
	parts = []
	current = ""
	for block in re.split(r"\n\s*\n", str(text or "")):
		block = block.strip()
		if not block:
			continue
		if current and len(current) + len(block) > CHUNK:
			parts.append(current)
			current = ""
		current = f"{current}\n{block}".strip()
		while len(current) > CHUNK * 2:
			parts.append(current[:CHUNK])
			current = current[CHUNK:]
	if current:
		parts.append(current)
	return parts


# Company documents: who may get each one, and how much to trust it.
DOCUMENT = "AI Document"
OFFICIAL_BOOST = 1.5


def _document_manager(user=None):
	"""People who may change company documents see all of them, drafts and restricted ones included."""
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	from frappe.permissions import get_role_permissions
	return bool(get_role_permissions(frappe.get_meta(DOCUMENT), user).get("write"))


def _audience_has(column, user):
	roles = ", ".join(frappe.db.escape(role) for role in frappe.get_roles(user)) or "''"
	audience = f"SELECT 1 FROM `tabAI Tool Role` aud WHERE aud.`parent` = {column} AND aud.`parenttype` = 'AI Document' AND aud.`parentfield` = 'audience'"
	return f"(NOT EXISTS ({audience}) OR EXISTS ({audience} AND aud.`role` IN ({roles})))"


def document_query(user=None, **kwargs):
	"""permission_query_conditions for AI Document: drafts and documents meant for other roles are left out, in lists and reports too."""
	user = user or frappe.session.user
	if _document_manager(user):
		return ""
	return f"(IFNULL(`tabAI Document`.`status`, 'Official') != 'Draft' AND {_audience_has('`tabAI Document`.`name`', user)})"


def document_permission(doc, ptype=None, user=None, **kwargs):
	"""has_permission for AI Document: the same rule for one record, so a link or a shared chat opens nothing it should not."""
	user = user or frappe.session.user
	if _document_manager(user):
		return None
	if (doc.get("status") or "Official") == "Draft":
		return False
	roles = {row.role for row in doc.get("audience") or []}
	if roles and not roles & set(frappe.get_roles(user)):
		return False
	return None


def usable_documents(fields=("name",), or_filters=None, limit=300):
	"""The enabled, non-draft company documents this person may get, read through the permission rules above."""
	if not frappe.db.table_exists(DOCUMENT) or not frappe.has_permission(DOCUMENT, "read"):
		return []
	return frappe.get_list(DOCUMENT, filters={"enabled": 1, "status": ("!=", "Draft")}, or_filters=or_filters, fields=list(fields), limit_page_length=limit)


def _document_label(row):
	"""How an answer should describe a document: its status, and whether its review date has passed."""
	status = row.get("status") or "Official"
	stale = bool(row.get("review_on") and getdate(row.review_on) < getdate(nowdate()))
	return status, stale


def search_docs(args):
	words = words_of(args.get("text"))
	if not words:
		return {"error": _("Give the words to search for.")}
	if not frappe.has_permission(DOCUMENT, "read"):
		return {"error": _("AI Document records are not visible to you.")}
	scored = []
	for row in usable_documents(("name", "content", "status", "review_on")):
		title = row.name.lower()
		status, stale = _document_label(row)
		for part in _chunks(row.content):
			low = part.lower()
			hits = [word for word in words if word in low or word in title]
			if hits:
				score = len(hits) * 3 + sum(low.count(word) for word in hits)
				scored.append((score * (OFFICIAL_BOOST if status == "Official" else 1), status == "Official", row.name, part, status, stale, row.review_on))
	scored.sort(key=lambda item: (-item[0], not item[1]))
	if not scored:
		return {"matches": [], "note": _("No company document mentions this.")}
	matches = [{"document": name, "text": part, "status": status, **({"review_was_due": formatdate(review_on)} if stale else {})}
		for _score, _official, name, part, status, stale, review_on in scored[:5]]
	out = {"matches": matches}
	if any(row["status"] != "Official" for row in matches) or any(row.get("review_was_due") for row in matches):
		out["how_to_cite"] = ("Name the document an answer comes from. Prefer Official documents. If the answer comes from an Informal one, say it is an informal note, "
			"not official policy. If a document has review_was_due, say it may be out of date.")
	return out
