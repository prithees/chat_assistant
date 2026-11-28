import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import frappe
import sqlparse
from frappe.utils import getdate, nowdate
from sqlparse import tokens as T

from chat_assistant.assistant import catalog, extensions
from chat_assistant.assistant.guard import masked as masked_fields

ROW_LIMIT = 200
SHOWN_ROWS = 60
TIMEOUT = 5
EXAMPLE_COUNT = 8
STANDARD = ("name", "creation", "modified", "owner", "docstatus", "parent", "idx")
SKIP_TYPES = catalog.SKIP_TYPES
BLOCK_WORDS = {"INTO", "OUTFILE", "DUMPFILE", "LOCK", "UNLOCK", "SHARE", "PROCEDURE", "RECURSIVE", "SET", "SHOW", "DESCRIBE", "EXPLAIN", "HANDLER", "LOAD",
	"CALL", "DO", "GRANT", "REVOKE", "DROP", "ALTER", "CREATE", "TRUNCATE", "INSERT", "UPDATE", "DELETE", "RENAME", "KILL", "PREPARE", "EXECUTE",
	"DEALLOCATE", "USE", "FLUSH", "RESET", "PURGE", "SHUTDOWN", "INSTALL", "UNINSTALL", "BINLOG", "XA", "COMMIT", "ROLLBACK", "SAVEPOINT", "BEGIN", "FOR UPDATE"}
BLOCK_CALLS = {"SLEEP", "BENCHMARK", "LOAD_FILE", "GET_LOCK", "RELEASE_LOCK", "RELEASE_ALL_LOCKS", "IS_FREE_LOCK", "IS_USED_LOCK", "MASTER_POS_WAIT",
	"MASTER_GTID_WAIT", "NEXTVAL", "SETVAL", "LASTVAL", "SYS_EVAL", "SYS_EXEC", "USER", "DATABASE", "SCHEMA", "VERSION", "CONNECTION_ID",
	"LAST_INSERT_ID", "ROW_COUNT", "FOUND_ROWS", "PASSWORD", "OLD_PASSWORD", "ENCRYPT", "DES_DECRYPT", "DES_ENCRYPT", "AES_DECRYPT"}
BLOCK_BARE = {"CURRENT_USER", "SESSION_USER", "SYSTEM_USER", "CURRENT_ROLE", "INFORMATION_SCHEMA", "MYSQL", "PERFORMANCE_SCHEMA", "SYS"}

NOTES = """- MariaDB. Use only the listed tables and columns; wrap table names in backticks, e.g. `Sales Order`.
- One SELECT (WITH allowed). No comments, semicolons or variables.
- docstatus: 0 draft, 1 submitted, 2 cancelled; leave out 2 unless asked. Only tables marked (submittable) use it; never filter other tables on docstatus.
- Money still due (outstanding, unpaid, overdue, pending payment) counts only docstatus = 1.
- Use the table named after the thing asked and the column matching the words asked (when a delivery happened is `Delivery Note`.posting_date, not the order's delivery_date), not a similar planned or scheduled column of a related table.
- Child tables join on child.parent = parent.name and are never linked on their own: select child.parent as the id, with the parent's doctype. Count parent records with COUNT(DISTINCT child.parent).
- Columns marked name->Doctype hold that doctype's id; join on it to read that table.
- A record's id is its name column. The records listed for a table are its ids; use them to tell which table a word (team, group, type) belongs to.
- Everything the question names (item, warehouse, branch, customer, person, status, group, place) must be a filter. Items: (i.`item_code` LIKE '%used mobile%' OR i.`item_name` LIKE '%used mobile%'). If it is one of a table's listed records, use that exact id even if spelt differently (stores gi means 'Stores - GI'); otherwise LIKE each word separately ('%stores%' AND '%gi%'), never the whole phrase.
- Match people, customers, suppliers and items with LIKE on the first four letters ('%Kuma%' for Kumatesan) and return every match.
- Always select the id (name) and a readable title of each listed record, every column the question asks about (price, amount, quantity, date, status...) and the figure behind any ranking or total. When grouping by a link column, select it as the linked doctype's id.
- Setup records (`DocType`, `Print Format`, `Report`, `Page`, `Workspace`, `Custom Field`, `Property Setter`, `Notification`, `Server Script`, `Client Script`...) have a module column. Custom apps and their modules: {modules}. "Module X" or "added by X" means module = 'X'. A `Custom Field` belongs to the doctype in dt; a `Report` or `Print Format` to ref_doctype or doc_type.
- `User`.name is the login email; `Employee`.user_id links an employee to a user. Assignments are `ToDo` rows (allocated_to = user id, reference_type and reference_name = the record, status Open or Closed).
- At most 200 rows unless it is a count or total."""
GOLDEN = [
	("What is assigned to me?", "SELECT `name`, `reference_type`, `reference_name`, `priority`, `date` FROM `ToDo` WHERE `allocated_to` = '{user}' AND `status` = 'Open' ORDER BY `date`"),
	("Open assignments per person", "SELECT `allocated_to`, COUNT(*) AS open_items FROM `ToDo` WHERE `status` = 'Open' GROUP BY `allocated_to` ORDER BY open_items DESC"),
	("How many users are enabled?", "SELECT COUNT(*) AS users FROM `User` WHERE `enabled` = 1"),
	("Number of print formats in a module", "SELECT `module`, COUNT(*) AS print_formats FROM `Print Format` GROUP BY `module` ORDER BY print_formats DESC"),
	("Custom fields a module added on Lead", "SELECT `name`, `fieldname`, `label`, `fieldtype`, `module` FROM `Custom Field` WHERE `dt` = 'Lead' ORDER BY `module`, `fieldname`"),
	("Reports per module", "SELECT `module`, COUNT(*) AS reports FROM `Report` WHERE `disabled` = 0 GROUP BY `module` ORDER BY reports DESC"),
	("Orders this month and their value", "SELECT COUNT(*) AS orders, SUM(`grand_total`) AS value FROM `Sales Order` WHERE `docstatus` = 1 AND `transaction_date` >= DATE_FORMAT(CURDATE(), '%Y-%m-01')"),
	("Top 5 customers by order value", "SELECT `customer`, `customer_name`, SUM(`grand_total`) AS value, COUNT(*) AS orders FROM `Sales Order` WHERE `docstatus` = 1 GROUP BY `customer`, `customer_name` ORDER BY value DESC LIMIT 5"),
	("Total collected this month", "SELECT SUM(`paid_amount`) AS collected, COUNT(*) AS payments FROM `Payment Entry` WHERE `docstatus` = 1 AND `payment_type` = 'Receive' AND `posting_date` >= DATE_FORMAT(CURDATE(), '%Y-%m-01')"),
	("Payments still in draft", "SELECT `name`, `party_name`, `paid_amount`, `posting_date`, `mode_of_payment` FROM `Payment Entry` WHERE `docstatus` = 0 ORDER BY `posting_date` DESC"),
	("How many stock entries for an item this year", "SELECT COUNT(DISTINCT se.`name`) AS stock_entries, SUM(d.`qty`) AS qty FROM `Stock Entry` se JOIN `Stock Entry Detail` d ON d.`parent` = se.`name` WHERE se.`docstatus` = 1 AND (d.`item_code` LIKE '%Dell%' OR d.`item_name` LIKE '%Dell%') AND se.`posting_date` >= DATE_FORMAT(CURDATE(), '%Y-01-01')"),
	("Which items are out of stock?", "SELECT i.`name`, i.`item_name`, COALESCE(SUM(b.`actual_qty`), 0) AS in_stock FROM `Item` i LEFT JOIN `Bin` b ON b.`item_code` = i.`name` WHERE i.`disabled` = 0 AND i.`is_stock_item` = 1 GROUP BY i.`name`, i.`item_name` HAVING in_stock <= 0 ORDER BY i.`item_name`"),
	("Purchase orders still to receive", "SELECT `name`, `supplier_name`, `transaction_date`, `schedule_date`, `per_received`, `grand_total` FROM `Purchase Order` WHERE `docstatus` = 1 AND `status` IN ('To Receive and Bill', 'To Receive') ORDER BY `schedule_date`"),
	("Quotations made this week and their value", "SELECT COUNT(*) AS quotations, SUM(`grand_total`) AS value FROM `Quotation` WHERE `docstatus` < 2 AND `transaction_date` >= CURDATE() - INTERVAL WEEKDAY(CURDATE()) DAY"),
	("New leads by source this month", "SELECT COALESCE(`utm_source`, '(none)') AS source, COUNT(*) AS leads FROM `Lead` WHERE `creation` >= DATE_FORMAT(CURDATE(), '%Y-%m-01') GROUP BY COALESCE(`utm_source`, '(none)') ORDER BY leads DESC"),
	("Who is on leave today?", "SELECT `employee`, `employee_name`, `leave_type`, `from_date`, `to_date` FROM `Leave Application` WHERE `status` = 'Approved' AND `docstatus` = 1 AND CURDATE() BETWEEN `from_date` AND `to_date`"),
	("Who checked in today?", "SELECT `employee`, `employee_name`, MIN(`time`) AS first_in FROM `Employee Checkin` WHERE `log_type` = 'IN' AND DATE(`time`) = CURDATE() GROUP BY `employee`, `employee_name` ORDER BY first_in"),
	("Employees in the Sales department", "SELECT `name`, `employee_name`, `designation`, `cell_number` FROM `Employee` WHERE `status` = 'Active' AND `department` LIKE '%Sale%' ORDER BY `employee_name`"),
	("Projects past their expected end date", "SELECT `name`, `project_name`, `status`, `expected_end_date` FROM `Project` WHERE `status` = 'Open' AND `expected_end_date` < CURDATE() ORDER BY `expected_end_date`"),
]


class Refused(Exception):
	pass


def fits(query, names):
	used = {name for pair in re.findall(r"FROM `([^`]+)`|JOIN `([^`]+)`", query) for name in pair if name}
	if not used <= set(names):
		return False
	columns = set(STANDARD)
	for name in used:
		columns |= set(_columns(name, frappe.session.user))
	return set(re.findall(r"`([^`]+)`", query)) - used <= columns


def golden(names=None):
	rows = GOLDEN + extensions.examples()
	return rows if names is None else [row for row in rows if fits(row[1], names)]


def specs():
	cached = getattr(frappe.local, "chat_assistant_specs", None)
	if cached is not None:
		return cached
	out = {name: {} for name in catalog.parents()}
	for child, parent in catalog.children().items():
		if child not in out and parent in out:
			out[child] = {"parent": parent, "parents": [name for name in catalog.owners(child) if name in out and not out[name]]}
	frappe.local.chat_assistant_specs = out
	return out


def _parents(name, user):
	"""Parents of a child table whose rows this user may read; a child shared by several doctypes keeps them all."""
	seen = getattr(frappe.local, "chat_assistant_parents", None)
	if seen is None:
		seen = frappe.local.chat_assistant_parents = {}
	key = (name, user)
	if key not in seen:
		spec = specs()[name]
		seen[key] = [parent for parent in spec.get("parents") or [spec["parent"]]
			if not frappe.only_has_select_perm(parent, user=user) and frappe.has_permission(parent, "read", user=user)]
	return seen[key]


def _readable(name, user):
	if specs()[name].get("parent"):
		return bool(_parents(name, user))
	return bool(frappe.has_permission(name, "read", user=user))


def tables(user=None):
	user = user or frappe.session.user
	return [name for name in specs() if _readable(name, user)]


def _columns(name, user):
	meta = frappe.get_meta(name)
	parent = specs()[name].get("parent")
	if parent:
		parents = _parents(name, user) or [parent]
		permitted = set.intersection(*(set(meta.get_permitted_fieldnames(parenttype=owner, user=user, with_virtual_fields=False)) for owner in parents))
	else:
		parents = []
		permitted = set(meta.get_permitted_fieldnames(user=user, with_virtual_fields=False))
	standard = ["name", "creation", "modified", "owner", "docstatus"] + (["parent", "idx"] if parent else []) + (["parenttype"] if len(parents) > 1 else [])
	chosen = [df.fieldname for df in meta.fields if df.fieldname in permitted and df.fieldtype not in SKIP_TYPES]
	# Fields AI Settings keeps from the AI are left out of the table itself, so no query can select or filter on them.
	hidden = masked_fields(name)
	columns = [column for column in dict.fromkeys(standard + chosen) if column not in hidden]
	return columns if parent else _selectable(name, columns, user)


def _selectable(name, columns, user):
	seen = getattr(frappe.local, "chat_assistant_selectable", None)
	if seen is None:
		seen = frappe.local.chat_assistant_selectable = {}
	key = (name, user)
	if key not in seen:
		query = str(frappe.get_list(name, fields=columns, limit_page_length=0, run=0))
		head = query[:re.search(r"\sfrom\s", query, re.I).start()]
		seen[key] = set(re.findall(r"`(\w+)`(?=\s*(?:,|$))", head))
	return [column for column in columns if column in seen[key]]


def about(name):
	parent = specs().get(name, {}).get("parent")
	return catalog.about(name) + (f" (child rows of {parent})" if parent else "")


def _standard(name, column):
	parent = specs().get(name, {}).get("parent")
	owners = specs().get(name, {}).get("parents") or ([parent] if parent else [])
	return {"name": "id", "creation": "created at", "modified": "last changed at", "owner": "created by (user id)", "docstatus": "0 draft, 1 submitted, 2 cancelled",
		"parent": " or ".join(f"{owner} id" for owner in owners) if owners else "parent id", "idx": "row number",
		"parenttype": "which parent the row belongs to: " + " | ".join(owners) + "; filter on it when joining to one parent"}.get(column, column)


def describe(name, user):
	meta = frappe.get_meta(name)
	lines = []
	for column in _columns(name, user):
		df = meta.get_field(column)
		if not df:
			text = _standard(name, column)
		elif df.fieldtype == "Link":
			text = f"{df.label} -> `{df.options}`" if df.options in specs() else f"{df.label} (a {df.options} id)"
		elif df.fieldtype == "Select":
			options = [option for option in (df.options or "").split("\n") if option]
			text = f"{df.label}: " + " | ".join(options[:15])
		elif df.fieldtype == "Dynamic Link":
			text = f"{df.label} (id of the doctype named in {df.options})"
		elif df.fieldtype == "Check":
			text = f"{df.label} (0 or 1)"
		else:
			text = f"{df.label} ({df.fieldtype})"
		lines.append(f"  {column}: {text}")
	known = catalog.values(name)
	submittable = " (submittable)" if meta.is_submittable else " (not submittable: docstatus is always 0)"
	limited = "\n  This user may only see the columns below; the table has others they have no access to." if not specs().get(name, {}).get("parent") and frappe.only_has_select_perm(name, user=user) else ""
	owned = [] if specs().get(name, {}).get("parent") else [df.options for df in meta.get_table_fields() if df.options in specs() and _readable(df.options, user)]
	kids = f"\n  child tables (join child.parent = {name}.name): " + ", ".join(f"`{child}`" for child in dict.fromkeys(owned)) if owned else ""
	return f"`{name}`{submittable} - {about(name)}{limited}\n" + "\n".join(lines) + (f"\n  records: {', '.join(known)}" if known else "") + kids


def _closure(names, user=None):
	user = user or frappe.session.user
	order = []

	def add(name):
		if name in order:
			return
		need = specs().get(name, {}).get("parent")
		if need:
			for owner in _parents(name, user) or [need]:
				add(owner)
		order.append(name)

	for name in names:
		add(name)
	return order


def _body(name, user):
	columns = _columns(name, user)
	parent = specs()[name].get("parent")
	if parent:
		select = ", ".join(f"`{column}`" for column in columns)
		where = " OR ".join(f"(`parenttype` = {frappe.db.escape(owner)} AND `parent` IN (SELECT `name` FROM `{owner}`))" for owner in _parents(name, user) or [parent])
		return f"SELECT {select} FROM `tab{name}` WHERE {where}"
	return str(frappe.get_list(name, fields=columns, filters=extensions.table_filters(name, user), limit_page_length=0, run=0))


def _significant(tokens, start):
	for index in range(start, len(tokens)):
		if not tokens[index].is_whitespace:
			return index
	return None


def _plain(value):
	return value.strip("`").strip()


def guard(sql, allowed, limit=ROW_LIMIT):
	text = str(sql or "").strip().rstrip(";").strip()
	if not text:
		raise Refused("Empty query.")
	statements = [part for part in sqlparse.split(text) if part.strip().strip(";").strip()]
	if len(statements) != 1:
		raise Refused("Send exactly one SELECT statement.")
	parsed = sqlparse.parse(text)[0]
	if parsed.get_type() != "SELECT":
		raise Refused("Only SELECT queries are allowed.")
	tokens = list(parsed.flatten())
	canonical = {name.lower(): name for name in allowed}
	defined = set()
	used = []
	depth = 0
	top_limit = False
	limit_at = None
	expect = False
	after_table = False
	first = _significant(tokens, 0)
	for index, token in enumerate(tokens):
		if token.is_whitespace:
			continue
		ttype, value = token.ttype, token.value
		upper = value.upper()
		if ttype in T.Comment:
			raise Refused("Comments are not allowed.")
		if ttype in T.String or ttype in T.Number:
			expect = after_table = False
			continue
		if "@" in value:
			raise Refused("Variables are not allowed.")
		if value == ";":
			raise Refused("Send exactly one statement.")
		following = _significant(tokens, index + 1)
		nxt = tokens[following].value if following is not None else ""
		if ttype in T.Keyword and (upper in BLOCK_WORDS or any(word in BLOCK_WORDS for word in upper.split())):
			raise Refused(f"{value} is not allowed.")
		if _plain(upper) in BLOCK_BARE:
			raise Refused(f"{value} is not allowed.")
		if nxt == "(" and _plain(upper) in BLOCK_CALLS:
			raise Refused(f"{value}() is not allowed.")
		if value == "(":
			depth += 1
		elif value == ")":
			depth -= 1
		if depth == 0 and ttype in T.Keyword and upper == "LIMIT":
			top_limit = True
			limit_at = index
		if ttype in T.Name and nxt.upper() == "AS":
			after_as = _significant(tokens, following + 1)
			previous = None
			for back in range(index - 1, -1, -1):
				if not tokens[back].is_whitespace:
					previous = tokens[back]
					break
			if after_as is not None and tokens[after_as].value == "(" and previous is not None and (previous.ttype in T.Keyword.CTE or previous.value == ","):
				name = _plain(value)
				if name.lower() in canonical:
					raise Refused(f"Do not name your own CTE {name}; that name is a table.")
				defined.add(name.lower())
				continue
		if expect:
			expect = False
			if value == "(":
				continue
			if ttype not in T.Name and ttype not in T.Keyword:
				raise Refused(f"Unexpected {value} after FROM or JOIN.")
			if nxt == ".":
				raise Refused("Use the table names exactly as listed, without a schema.")
			name = _plain(value)
			if name.lower() in defined:
				after_table = True
				continue
			if name.lower() not in canonical:
				if name in specs():
					raise Refused(f"This user has no permission to read `{name}`. Tell them plainly that they do not have access to it; do not report zero.")
				raise Refused(f"`{name}` is not a table you can use. Call find_tables to find the right one.")
			token.value = f"`{canonical[name.lower()]}`"
			used.append(canonical[name.lower()])
			after_table = True
			continue
		if after_table:
			if value == ",":
				expect = True
				after_table = False
				continue
			if upper == "AS" or ttype in T.Name:
				continue
			after_table = False
		if ttype in T.Keyword and (upper == "FROM" or upper.endswith("JOIN")):
			expect = True
	if limit_at is not None:
		first_number = _significant(tokens, limit_at + 1)
		if first_number is None or tokens[first_number].ttype not in T.Number:
			raise Refused("LIMIT must be a number.")
		after = _significant(tokens, first_number + 1)
		count = _significant(tokens, after + 1) if after is not None and tokens[after].value == "," else first_number
		if count is None or tokens[count].ttype not in T.Number:
			raise Refused("LIMIT must be a number.")
		if int(float(tokens[count].value)) > limit + 1:
			tokens[count].value = str(limit + 1)
	rebuilt = "".join(token.value for token in tokens).strip().rstrip(";").strip()
	starts_with = tokens[first].ttype in T.Keyword.CTE if first is not None else False
	return rebuilt, list(dict.fromkeys(used)), starts_with, top_limit


def _value(value):
	if isinstance(value, (datetime, date)):
		return str(value)
	if isinstance(value, timedelta):
		return str(value)
	if isinstance(value, Decimal):
		return float(value)
	return value


def run(sql, user=None, allowed=None, limit=ROW_LIMIT):
	user = user or frappe.session.user
	allowed = allowed or tables(user)
	rebuilt, used, has_with, top_limit = guard(sql, allowed, limit)
	order = _closure(used, user)
	definitions = ", ".join(f"`{name}` AS ({_body(name, user)})" for name in order)
	if definitions:
		final = f"WITH {definitions}, {rebuilt[4:].lstrip()}" if has_with else f"WITH {definitions} {rebuilt}"
	else:
		final = rebuilt
	if not top_limit:
		final = f"{final} LIMIT {limit + 1}"
	frappe.db.savepoint("chat_assistant_sql")
	try:
		rows = frappe.db.sql(f"SET STATEMENT max_statement_time={TIMEOUT} FOR {final}", as_dict=True)
	finally:
		frappe.db.rollback(save_point="chat_assistant_sql")
	frappe.local.chat_assistant_sql_truncated = len(rows) > limit
	return [{key: _value(value) for key, value in row.items()} for row in rows[:limit]], used


def currency():
	return frappe.db.get_default("currency") or "INR"


def me_text(me):
	return (f"The user is {me.get('full_name') or me.get('user')} (user id '{me.get('user')}'" + (f", employee id '{me['employee']}'" if me.get("employee") else "") + "). "
		f"Today is {getdate(nowdate()).strftime('%A')} {nowdate()}.")


def notes():
	modules = "; ".join(f"{app}: " + ", ".join(f"'{name}'" for name in frappe.get_module_list(app)) for app in catalog.custom_apps()) or "none"
	extra = extensions.notes()
	return NOTES.replace("{modules}", modules) + (("\n" + extra) if extra else "")


def examples(text, names, me, count=EXAMPLE_COUNT):
	words = {word for word in re.findall(r"[a-z]+", text.lower()) if len(word) > 2}
	usable = []
	for question, sql in golden(names):
		score = len(words & {word for word in re.findall(r"[a-z]+", question.lower()) if len(word) > 2})
		usable.append((score, question, sql.replace("{user}", me.get("user") or "")))
	usable.sort(key=lambda row: -row[0])
	return "\n".join(f"Q: {question}\nSQL: {sql}" for _score, question, sql in usable[:count])
