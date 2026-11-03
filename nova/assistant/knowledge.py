import io
import os
import re
import time
import zipfile

import frappe
from frappe import _
from frappe.utils import strip_html_tags

from nova.assistant import catalog, extensions, guard

LONG_TYPES = ("Small Text", "Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor")
MAX_FILE = 5 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_PAGES = 60
MAX_SHEET_ROWS = 800
MAX_CONTENT = 200000
SCAN_SECONDS = 12
SCAN_TABLES = 40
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
	out = []
	stop = time.time() + SCAN_SECONDS
	scanned = 0
	partial = False
	for doctype in _tables(wanted):
		if len(out) >= MATCHES:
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
		for row in frappe.get_list(doctype, filters=extensions.table_filters(doctype, frappe.session.user), or_filters=or_filters, fields=["name"] + fields[:6], limit_page_length=3, order_by="modified desc"):
			hit = next((field for field in fields[:6] if any(word in str(row.get(field) or "").lower() for word in words)), fields[0])
			out.append({"source": frappe.get_meta(doctype).get_label(hit), "doctype": doctype, "name": row.name, "text": _snippet(row.get(hit), words)})
	return out, partial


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


def search_docs(args):
	words = words_of(args.get("text"))
	if not words:
		return {"error": _("Give the words to search for.")}
	if not frappe.has_permission("AI Document", "read"):
		return {"error": _("AI Document records are not visible to you.")}
	scored = []
	for row in frappe.get_list("AI Document", filters={"enabled": 1}, fields=["name", "content"], limit_page_length=300):
		title = row.name.lower()
		for part in _chunks(row.content):
			low = part.lower()
			hits = [word for word in words if word in low or word in title]
			if hits:
				scored.append((len(hits) * 3 + sum(low.count(word) for word in hits), row.name, part))
	scored.sort(key=lambda item: -item[0])
	if not scored:
		return {"matches": [], "note": _("No company document mentions this.")}
	return {"matches": [{"document": name, "text": part} for _score, name, part in scored[:5]]}
