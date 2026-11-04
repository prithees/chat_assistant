import time

import frappe
import requests
from frappe import _
from frappe.utils import add_to_date, get_datetime, now_datetime

from nova.assistant import guard

API = "https://api.anthropic.com/v1/messages"
VERSION = "2023-06-01"
MODEL = "claude-sonnet-5-5"
HISTORY = 12
DOWN_KEY = "nova:provider_down"
DOWN_FOR = 120
QUOTA_KEY = "nova:quota_until"


def settings():
	return frappe.get_cached_doc("AI Settings")


def key():
	try:
		return settings().get_password("claude_api_key", raise_exception=False)
	except Exception:
		return None


def openai_mode():
	current = settings()
	return current.get("assistant_provider") == "OpenAI compatible" and bool(current.get("assistant_base_url"))


def models():
	return [name.strip() for name in str(settings().get("claude_model") or "").split(",") if name.strip()] or [MODEL]


def down():
	return bool(frappe.cache.get_value(DOWN_KEY, expires=True))


def unavailable(error):
	if isinstance(error, requests.Timeout):
		return False
	if isinstance(error, requests.ConnectionError):
		return True
	reply = getattr(error, "response", None)
	return reply is not None and (reply.status_code == 429 or reply.status_code >= 500)


def history(rows):
	messages = []
	for row in rows[-HISTORY:]:
		role = "user" if row.get("role") == "user" else "assistant"
		content = str(row.get("text") or "").strip()
		if not content or (not messages and role != "user") or (messages and messages[-1]["role"] == role):
			continue
		messages.append({"role": role, "content": content})
	if messages and messages[-1]["role"] == "user":
		messages.pop()
	return messages


def _retry_after(reply):
	try:
		body = reply.json()
		error = (body[0] if isinstance(body, list) else body).get("error") or {}
		daily = False
		delay = None
		for detail in error.get("details") or []:
			if any("PerDay" in str(row.get("quotaId") or "") for row in detail.get("violations") or []):
				daily = True
			text = str(detail.get("retryDelay") or "")
			if text.endswith("s"):
				delay = float(text[:-1])
		if daily:
			_daily_limit(delay)
			return -1
		if delay is not None:
			return min(20.0, delay)
	except Exception:
		pass
	return None


def _daily_limit(delay):
	seconds = int(delay or 3600)
	frappe.cache.set_value(QUOTA_KEY, str(add_to_date(now_datetime(), seconds=seconds)), expires_in_sec=seconds)


def quota_until():
	value = frappe.cache.get_value(QUOTA_KEY, expires=True)
	return get_datetime(value) if value else None


def _usage(model, data):
	usage = (data or {}).get("usage") or {}
	used = getattr(frappe.local, "nova_usage", None)
	if used is None:
		used = frappe.local.nova_usage = {"input": 0, "output": 0, "calls": 0, "model": model}
	used["input"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
	used["output"] += int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
	used["calls"] += 1
	used["model"] = model


def openai(system, messages, chain=None, tools=None, tool_choice="auto", timeout=60, light=False):
	last = None
	body = {"messages": [{"role": "system", "content": system}] + messages, "temperature": 0.2}
	if light and "generativelanguage" in (settings().assistant_base_url or ""):
		body["reasoning_effort"] = "low"
	if tools:
		body.update({"tools": [{"type": "function", "function": {"name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"]}} for tool in tools],
			"tool_choice": tool_choice})
	base = settings().assistant_base_url.rstrip("/")
	for model in chain or models():
		for attempt in range(3):
			try:
				reply = requests.post(base + "/chat/completions", headers={"Authorization": f"Bearer {key()}", "content-type": "application/json"},
					json={**body, "model": model}, timeout=guard.timeout(timeout))
			except requests.ConnectionError:
				frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
				raise
			if reply.status_code in (429, 503):
				last = reply
				wait = _retry_after(reply)
				if reply.status_code == 503 or wait is not None and wait < 0:
					break
				if attempt < 2 and guard.remaining() > (wait or 2.0 * (attempt + 1)) + 6:
					time.sleep(wait or 2.0 * (attempt + 1))
					continue
				break
			reply.raise_for_status()
			data = reply.json()
			_usage(model, data)
			return data["choices"][0]["message"], model
	until = quota_until()
	frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=max(DOWN_FOR, int((until - now_datetime()).total_seconds())) if until else DOWN_FOR)
	last.raise_for_status()


def claude(system, messages, chain=None, tools=None, tool_choice=None, max_tokens=1500, timeout=50):
	last = None
	body = {"max_tokens": max_tokens, "system": system, "messages": messages}
	if tools:
		body["tools"] = tools
	if tool_choice:
		body["tool_choice"] = {"type": tool_choice}
	for model in chain or models():
		try:
			reply = requests.post(API, headers={"x-api-key": key(), "anthropic-version": VERSION, "content-type": "application/json"}, json={**body, "model": model}, timeout=guard.timeout(timeout))
		except requests.ConnectionError:
			frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
			raise
		if reply.status_code == 429 or reply.status_code >= 500:
			last = reply
			continue
		reply.raise_for_status()
		data = reply.json()
		_usage(model, data)
		return data, model
	frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
	last.raise_for_status()


def complete(system, messages, timeout=25, quick=False):
	if openai_mode() and quick:
		chain = models()
		for place, model in enumerate(chain):
			guard.check_time(4)
			try:
				message, _used = openai(system, messages, chain=[model], timeout=min(timeout, max(4.0, guard.remaining() * (0.6 if place < len(chain) - 1 else 1))), light=True)
				return str(message.get("content") or ""), _used
			except (requests.Timeout, requests.HTTPError):
				frappe.local.message_log = []
		raise guard.DeadlineExceeded(_("The answer took too long."))
	if openai_mode():
		message, _used = openai(system, messages, timeout=timeout)
		return str(message.get("content") or ""), _used
	data, model = claude(system, messages, timeout=timeout)
	return _text(data), model


def converse(system, text, rows, tools, run, rounds=12, review=None):
	messages = history(rows) + [{"role": "user", "content": text}]
	reviewed = review is None
	chain = models()
	if openai_mode():
		message = None
		for _round in range(rounds):
			guard.check_time(6)
			message, used = openai(system, messages, chain=chain, tools=tools)
			chain = [used] + [name for name in chain if name != used]
			calls = message.get("tool_calls") or []
			messages.append({**message, "role": "assistant", "content": message.get("content") or ""})
			if not calls:
				note = None if reviewed else review(str(message.get("content") or ""))
				reviewed = True
				if not note or guard.remaining() < 10:
					break
				messages.append({"role": "user", "content": note})
				continue
			for call in calls:
				function = call.get("function") or {}
				try:
					args = frappe.parse_json(function.get("arguments") or "{}") or {}
				except Exception:
					args = {}
				messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": frappe.as_json(run(function.get("name"), args), indent=None)})
		answer = str((message or {}).get("content") or "").strip()
		if not answer and message:
			messages.append({"role": "user", "content": _("Answer now from what you already have.")})
			message, used = openai(system, messages, chain=chain[1:] or chain, tools=tools, tool_choice="none")
			answer = str((message or {}).get("content") or "").strip()
		return answer
	reply = None
	for _round in range(rounds):
		guard.check_time(6)
		reply, used = claude(system, messages, chain=chain, tools=tools, max_tokens=1200)
		chain = [used] + [name for name in chain if name != used]
		messages.append({"role": "assistant", "content": reply["content"]})
		if reply.get("stop_reason") != "tool_use":
			note = None if reviewed else review(_text(reply))
			reviewed = True
			if not note or guard.remaining() < 10:
				break
			messages.append({"role": "user", "content": note})
			continue
		results = [{"type": "tool_result", "tool_use_id": block["id"], "content": frappe.as_json(run(block["name"], block.get("input")), indent=None)}
			for block in reply["content"] if block["type"] == "tool_use"]
		messages.append({"role": "user", "content": results})
	answer = _text(reply)
	if not answer and reply:
		if reply.get("stop_reason") == "tool_use":
			messages.append({"role": "user", "content": [{"type": "text", "text": _("Answer now from what you already have.")}]})
		reply, used = claude(system, messages, chain=chain[1:] or chain, tools=tools, tool_choice="none", max_tokens=1200)
		answer = _text(reply)
	return answer


def _text(reply):
	return "\n".join(block["text"] for block in (reply or {}).get("content") or [] if block["type"] == "text").strip()
