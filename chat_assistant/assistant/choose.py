import re

import frappe

from chat_assistant.assistant import custom, erp, knowledge, tools

CORE = ("find_tables", "run_sql", "run_report", "get_record", "list_records", "aggregate", "calculate", "ask_user", "match_name")
GROUPS = (
	(("record_history", "linked_records", "print_link", "search_text"), r"histor|chang|edit|modif|updat|who (made|created|added|did)|link|connect|relat|made from|turn|became|convert|pdf|print|download|comment|note|remark"),
	(("search_text", "search_docs"), r"comment|note|remark|said|wrote|writ|complain|reason|feedback|e-?mail|document|policy|sop|process|procedure|how (do|to|can|should)|rule|guide|step|attach|file"),
	(("propose_action",), r"\b(create|add|new|make|update|change|set|mark|edit|rename|comment|enter|log|save|put|assign|validat\w*|prevent|block|stop)\b|don'?t (allow|let|save)"),
	(("my_day",), r"\b(my|me|i|today|todo|to do|tasks?|approv\w*|notif\w*|remind\w*|pending|day)\b"),
	(("why_no_access",), r"access|permission|can'?t|cannot|unable|not (able|allowed)|allowed|denied|restrict"),
	(("person_activity",), r"perform|activit|productiv|\bwork|\bdid\b|done by|how (is|was) |contribut|efficien"),
	(("find_duplicates", "missing_data"), r"duplicat|same (name|number|phone|mobile|e-?mail)|repeat|twice|missing|empty|blank|without|not (filled|entered|updated)|no (mobile|e-?mail|phone|gst|address)|incomplete|data quality|clean"),
	(("compare_periods",), r"compar|\bvs\b|versus|than|previous|last (week|month|quarter|year)|grow|drop|declin|increas|decreas|trend|why|change|better|worse"),
	(("open_view", "navigate"), r"\b(open|go to|goto|take me|navigate|show me the|page|settings|form|new)\b"),
	(("compare_lines", "linked_records"), r"\bmatch|tally|against|differ|mismatch|reconcil|same as|agree|compare (this|the|it|with)|check (this|the|it) (bill|invoice|with|against)"),
	(("stock_level",), r"stock|inventor|\bqty|quantit|warehouse|store|godown|available|on hand"),
	(("party_summary",), r"outstanding|\bowe|\bdue\b|balance|receivable|payable|ledger|\bpaid|payment|advance|customer|supplier|vendor|party|credit"),
	(("account_balance",), r"\bbank|\bcash|account|balance|ledger|\bgl\b|expense|income|loan|capital|tax|\bgst|\btds|fund|petty|deposit|reserve"),
	(("workflow_status", "propose_action"), r"approv|workflow|reject|pending (with|at|for)|stage|\bstate|next step|who (should|must|will|can|has to)|stuck|waiting|escalat|sign.?off"),
	(("remember",), r"\bremember|keep in mind|note (that|down|this)|make a note|from now on|\bforget|\balways (use|mean|show|take|treat)"),
	(("simulate",), r"what.?if|\bif (we|our|the|price|prices|cost|costs|supplier|suppliers)\b|scenario|simulat|suppos|pass(ed)? (it )?on|pass.?through|(raise|increase|cut|reduce|drop) (our |the )?(selling )?(price|prices|rate|rates)|price (rise|hike|increase|cut)|(impact|effect) on (the )?(margin|profit)"),
	(("schedule_question",), r"every (day|morning|evening|night|week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|\bdaily\b|\bweekly\b|\bmonthly\b|schedul|each (day|week|month)|send me .* (at|on|every)"),
)
ERP_ONLY = {"stock_level", "party_summary", "account_balance", "simulate"}


ACTING = re.compile(r"\b(confirm|card|created|updated|prepared|required|lead source|missing)\b|\[\[", re.I)


def _acting(rows):
	said = [row["text"] for row in rows if row.get("role") == "user"][-4:]
	replies = [row["text"] for row in rows if row.get("role") == "assistant"][-2:]
	return any(re.search(GROUPS[2][1], text.lower()) for text in said) and any(ACTING.search(text or "") for text in replies)


COMMON = {"the", "and", "for", "with", "from", "that", "this", "what", "which", "who", "how", "many", "much", "list", "show", "give", "all", "any", "our", "are", "was",
	"use", "now", "one", "each", "per", "get", "tell", "there", "have", "has", "can", "you", "leave", "empty", "only", "them", "they", "when", "where", "name", "part"}


def _stems(text):
	return {word[:5] for word in re.findall(r"[a-z]+", text.lower()) if len(word) > 2 and word not in COMMON}


def _custom(low):
	"""Company tools are offered only when the question shares a real word with the tool's name or description."""
	asked = _stems(low)
	return [tool for tool in custom.schemas() if asked & _stems(tool["name"].replace("_", " ") + " " + tool["description"])]


DOC_WORDS = 6


def _documents_mention(low):
	"""True when an enabled company document holds a real word of the question, so a rule asked without the word
	'policy' ("what is the charge for a late return?") still reaches search_docs."""
	words = [word for word in dict.fromkeys(re.findall(r"[a-z]{4,}", low)) if word not in COMMON][:DOC_WORDS]
	if not words:
		return False
	# Only documents this person may get count: a restricted or draft one must not even change which tools are offered.
	return bool(knowledge.usable_documents(or_filters=[["content", "like", f"%{word}%"] for word in words], limit=1))


def offered(text, rows, context):
	recent = [row["text"] for row in rows if row.get("role") == "user"][-2:]
	low = " ".join([text] + recent).lower()
	names = set(CORE)
	if _acting(rows):
		names.add("propose_action")
	for group, pattern in GROUPS:
		if re.search(pattern, low):
			names.update(group)
	if (context or {}).get("name") or tools.ID.search(low):
		names.update(GROUPS[0][0])
	if "search_docs" not in names and _documents_mention(text.lower()):
		names.add("search_docs")
	if getattr(frappe.local, "chat_assistant_files", None):
		# A question with a file usually means checking it against records or entering it.
		names.update(("compare_lines", "linked_records", "propose_action"))
	if not erp.available():
		names -= ERP_ONLY
	return _custom(low) + [tool for tool in tools.TOOLS if tool["name"] in names]
