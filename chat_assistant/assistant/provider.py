import json
import re
import time

import frappe
import requests
from frappe import _
from frappe.utils import add_to_date, cstr, get_datetime, now_datetime

from chat_assistant.assistant import guard

API = "https://api.anthropic.com/v1/messages"
VERSION = "2023-06-01"
MODEL = "claude-opus-5-5"
CLAUDE_MODELS = "claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5"
CLAUDE_MAX_TOKENS = 8000
CLAUDE_EFFORT = "low"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
HISTORY = 6
OLD_REPLY = 600
DOWN_KEY = "chat_assistant:provider_down"
DOWN_FOR = 120
QUOTA_KEY = "chat_assistant:quota_until"
SLOW_KEY = "chat_assistant:slow:"
SLOW_FOR = 300


def settings():
	return frappe.get_cached_doc("AI Settings")


def avatar():
	"""The picture set in AI Settings, or None for the default icon."""
	try:
		return (settings().get("assistant_avatar") or "").strip() or None
	except Exception:
		return None


def name():
	"""What the assistant is called, set in AI Settings; AI Assistant until someone names it."""
	try:
		return (settings().get("assistant_name") or "").strip() or _("AI Assistant")
	except Exception:
		return _("AI Assistant")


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
		if role == "assistant" and len(content) > OLD_REPLY:
			content = content[:OLD_REPLY] + " …"
		if not content or (not messages and role != "user") or (messages and messages[-1]["role"] == role):
			continue
		messages.append({"role": role, "content": content})
	if messages and messages[-1]["role"] == "user":
		messages.pop()
	return messages


def _retry_after(reply, model=None):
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
			if model:
				_model_limit(model, delay)
			else:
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


def _model_limit(model, delay):
	"""One model's daily quota is used up: skip it until it resets, and mark the whole AI as used up only when every model is."""
	seconds = int(delay or 3600)
	frappe.cache.set_value(QUOTA_KEY + ":" + model, str(add_to_date(now_datetime(), seconds=seconds)), expires_in_sec=seconds)
	resting = [_resting_until(name) for name in models()]
	if all(resting):
		until = min(resting)
		frappe.cache.set_value(QUOTA_KEY, str(until), expires_in_sec=max(60, int((until - now_datetime()).total_seconds())))


def _resting_until(model):
	value = frappe.cache.get_value(QUOTA_KEY + ":" + model, expires=True)
	return get_datetime(value) if value else None


def _awake(chain):
	"""Models whose daily quota is not used up and that did not just time out, in order; all of them if none is left."""
	return [name for name in chain if not _resting_until(name) and not frappe.cache.get_value(SLOW_KEY + name, expires=True)] or list(chain)


def _busy(reply):
	"""Only a busy or broken provider pauses the AI for everyone; a request it refused (400, 404) is about this one question."""
	return reply is None or reply.status_code == 429 or reply.status_code >= 500


def _fail(reply):
	"""Raise the provider's refusal with what it said, so Error Log shows why (a bare 400 says nothing)."""
	if reply is None:
		raise requests.ConnectionError(_("The AI provider gave no answer."))
	try:
		reply.raise_for_status()
	except requests.HTTPError as error:
		raise requests.HTTPError(f"{error}: {reply.text[:1500]}", response=reply) from None


ACCOUNT_KEY = "chat_assistant:account_problem"
ACCOUNT_FOR = 600
ACCOUNT_WORDS = re.compile(r"credit|billing|balance|api.?key|invalid.?key|unauthori[sz]ed|permission|forbidden|insufficient_quota|quota exceeded|disabled|suspend|organization", re.I)


def account_problem(error):
	"""The provider's own words when it refuses because of the account (no credits, wrong key, no access), else None.
	Kept for a few minutes, so the chat says it at once instead of asking again and failing the same way."""
	reply = getattr(error, "response", None)
	if reply is None or reply.status_code not in (400, 401, 402, 403):
		return None
	try:
		body = reply.json()
		body = body[0] if isinstance(body, list) else body
		message = cstr((body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error") or body.get("message"))
	except Exception:
		message = cstr(reply.text)[:300]
	if reply.status_code == 400 and not ACCOUNT_WORDS.search(message):
		return None
	message = (message or _("The provider refused the request ({0}).").format(reply.status_code)).strip()[:300]
	frappe.cache.set_value(ACCOUNT_KEY, message, expires_in_sec=ACCOUNT_FOR)
	return message


def account_issue():
	return frappe.cache.get_value(ACCOUNT_KEY, expires=True)


def _usage(model, data):
	usage = (data or {}).get("usage") or {}
	used = getattr(frappe.local, "chat_assistant_usage", None)
	if used is None:
		used = frappe.local.chat_assistant_usage = {"input": 0, "output": 0, "calls": 0, "model": model}
	used["input"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
	output = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
	# Gemini bills its hidden thinking as output but leaves it out of completion_tokens; total_tokens still counts it.
	thinking = int(usage.get("total_tokens") or 0) - int(usage.get("prompt_tokens") or 0) - output if usage.get("total_tokens") else 0
	used["output"] += output + max(0, thinking)
	used["calls"] += 1
	used["model"] = model


def openai(system, messages, chain=None, tools=None, tool_choice="auto", timeout=60, light=False, live=False):
	last = None
	body = {"messages": [{"role": "system", "content": system}] + messages, "temperature": 0.2}
	if light and "generativelanguage" in (settings().assistant_base_url or ""):
		body["reasoning_effort"] = "low"
	if tools:
		body.update({"tools": [{"type": "function", "function": {"name": tool["name"], "description": tool["description"], "parameters": tool["input_schema"]}} for tool in tools],
			"tool_choice": tool_choice})
	base = settings().assistant_base_url.rstrip("/")
	streaming = live and not getattr(frappe.local, "chat_assistant_no_stream", False)
	order = _awake(chain or models())
	for place, model in enumerate(order):
		final = place == len(order) - 1
		for attempt in range(3):
			try:
				# A model that hangs must not eat the whole answer time: earlier models get part of it, the last one the rest.
				wait_for = timeout if final else min(timeout, max(8.0, guard.remaining() * 0.4))
				ticket = _live_ticket(streaming)
				extra = {"stream": True, "stream_options": {"include_usage": True}} if ticket else {}
				reply = requests.post(base + "/chat/completions", headers={"Authorization": f"Bearer {key()}", "content-type": "application/json"},
					json={**body, **extra, "model": model}, timeout=guard.timeout(wait_for), stream=bool(ticket))
				if ticket and reply.status_code == 200:
					data = _streamed(reply, ticket, wait_for)
					_usage(model, data)
					return data["choices"][0]["message"], model
			except requests.Timeout:
				if final:
					raise
				frappe.cache.set_value(SLOW_KEY + model, 1, expires_in_sec=SLOW_FOR)
				reply = None
				break
			except requests.ConnectionError:
				frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
				raise
			if reply.status_code == 400 and streaming:
				# Some endpoints reject streaming: ask the same model again the plain way, and stop streaming for this answer.
				streaming = False
				frappe.local.chat_assistant_no_stream = True
				continue
			if reply.status_code in (400, 404):
				# This model is gone or rejects the request: the next model may still answer.
				last = reply
				break
			if reply.status_code in (429, 503):
				last = reply
				wait = _retry_after(reply, model)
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
	if _busy(last):
		frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=max(DOWN_FOR, int((until - now_datetime()).total_seconds())) if until else DOWN_FOR)
	_fail(last)


PART_KEY = "chat_assistant:part:"
PART_LIFE = 600
PART_EVERY = 0.35


def _live_ticket(streaming):
	"""The answer being followed live, when this call may stream its words to the page."""
	ticket = getattr(frappe.local, "chat_assistant_ticket", None)
	return ticket if streaming and ticket else None


def show_part(ticket, text):
	frappe.cache.set_value(PART_KEY + ticket, text, expires_in_sec=PART_LIFE)


def clear_part(ticket):
	frappe.cache.delete_value(PART_KEY + ticket)


def _streamed(reply, ticket, wait_for):
	"""Read a streamed reply into the same shape as a plain one, showing its words on the page as they come.

	Text is shown only while the model is writing an answer; once it asks for a tool, the shown text is taken
	back, since that round's words were only a lead-in to looking something up."""
	content, calls, usage, extra = [], {}, None, None
	shown = last = 0.0
	stop = time.time() + max(wait_for, 8.0) * 3
	# Server-sent events are always UTF-8, but the stream names no charset, so requests would read it as Latin-1
	# and turn ₹, Tamil and every other non-ASCII letter into mojibake (â‚¹).
	reply.encoding = "utf-8"
	try:
		for line in reply.iter_lines(decode_unicode=True):
			if time.time() > stop or guard.remaining() <= 1:
				raise requests.Timeout("The streamed answer ran out of time.")
			if not line or not line.startswith("data:"):
				continue
			chunk = line[5:].strip()
			if chunk == "[DONE]":
				break
			try:
				data = json.loads(chunk)
			except ValueError:
				continue
			usage = data.get("usage") or usage
			for choice in data.get("choices") or []:
				delta = choice.get("delta") or {}
				extra = delta.get("extra_content") or extra
				for place, call in enumerate(delta.get("tool_calls") or []):
					index = call.get("index")
					if index is None:
						# No index given: a new id starts a new call, otherwise it continues the last one.
						known = {row["id"]: key for key, row in calls.items()}
						index = known.get(call.get("id"), max(calls, default=place) if not call.get("id") else max(calls, default=-1) + 1)
					row = calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
					row["id"] = call.get("id") or row["id"]
					function = call.get("function") or {}
					row["function"]["name"] += function.get("name") or ""
					row["function"]["arguments"] += function.get("arguments") or ""
					# Gemini's thinking models sign each tool call (extra_content.google.thought_signature) and refuse the
					# next turn with a 400 unless the signature comes back with the call.
					if call.get("extra_content"):
						row["extra_content"] = call["extra_content"]
					if shown:
						clear_part(ticket)
						shown = 0
				if delta.get("content"):
					content.append(delta["content"])
					if not calls and time.time() - last >= PART_EVERY:
						show_part(ticket, "".join(content))
						shown = last = time.time()
	finally:
		reply.close()
	if calls:
		clear_part(ticket)
	elif content:
		show_part(ticket, "".join(content))
	message = {"role": "assistant", "content": "".join(content) or None}
	if extra:
		message["extra_content"] = extra
	if calls:
		message["tool_calls"] = [{**row, "id": row["id"] or f"call_{index}"} for index, row in sorted(calls.items())]
	return {"choices": [{"message": message}], "usage": usage or {}}


def claude(system, messages, chain=None, tools=None, tool_choice=None, max_tokens=CLAUDE_MAX_TOKENS, timeout=50):
	last = None
	# Current Claude models always think, and the thinking counts toward max_tokens, so the cap leaves room for it;
	# low effort keeps chat answers quick and cheap.
	body = {"max_tokens": max(max_tokens, CLAUDE_MAX_TOKENS), "system": system, "messages": messages, "output_config": {"effort": CLAUDE_EFFORT}}
	if tools:
		body["tools"] = tools
	if tool_choice:
		body["tool_choice"] = {"type": tool_choice}
	fallback = not getattr(frappe.local, "chat_assistant_no_fallback", False)
	for model in _awake(chain or models()):
		for _attempt in range(2):
			headers = {"x-api-key": key(), "anthropic-version": VERSION, "content-type": "application/json"}
			extra = {}
			if fallback:
				# A request the model declines is answered by Anthropic's chosen fallback model instead of failing.
				headers["anthropic-beta"] = FALLBACK_BETA
				extra["fallbacks"] = "default"
			try:
				reply = requests.post(API, headers=headers, json={**body, **extra, "model": model}, timeout=guard.timeout(timeout))
			except requests.ConnectionError:
				frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
				raise
			if reply.status_code == 400 and fallback:
				# This account or model does not take the fallback option: ask again without it, and stop sending it.
				fallback = False
				frappe.local.chat_assistant_no_fallback = True
				continue
			break
		if reply.status_code in (404, 429) or reply.status_code >= 500:
			last = reply
			continue
		if reply.status_code >= 400:
			_fail(reply)
		data = reply.json()
		_usage(model, data)
		if data.get("stop_reason") == "refusal" and model != (chain or models())[-1]:
			# Still declined: the next model in the chain may answer.
			continue
		return data, model
	if _busy(last):
		frappe.cache.set_value(DOWN_KEY, 1, expires_in_sec=DOWN_FOR)
	_fail(last)


def complete(system, messages, timeout=25, quick=False):
	if openai_mode() and quick:
		chain = _awake(models())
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


def _question(text, attached):
	"""The user's turn: the question, the text of any attached files, and attached images as pictures."""
	from chat_assistant.assistant import files

	body = text + files.prompt_text(attached)
	pictures = files.images(attached)
	if not pictures:
		return body
	if openai_mode():
		return [{"type": "text", "text": body}] + [{"type": "image_url", "image_url": {"url": f"data:{row['media_type']};base64,{row['data']}"}} for row in pictures]
	return [{"type": "text", "text": body}] + [{"type": "image", "source": {"type": "base64", "media_type": row["media_type"], "data": row["data"]}} for row in pictures]


def converse(system, text, rows, tools, run, rounds=12, review=None, attached=None):
	messages = history(rows) + [{"role": "user", "content": _question(text, attached)}]
	reviewed = review is None
	chain = _awake(models())
	if openai_mode():
		message = None
		for _round in range(rounds):
			guard.check_time(6)
			message, used = openai(system, messages, chain=chain, tools=tools, live=True)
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
			message, used = openai(system, messages, chain=chain[1:] or chain, tools=tools, tool_choice="none", live=True)
			answer = str((message or {}).get("content") or "").strip()
		return answer
	reply = None
	for _round in range(rounds):
		guard.check_time(6)
		reply, used = claude(system, messages, chain=chain, tools=tools)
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
		reply, used = claude(system, messages, chain=chain[1:] or chain, tools=tools, tool_choice="none")
		answer = _text(reply)
	return answer


def _text(reply):
	return "\n".join(block["text"] for block in (reply or {}).get("content") or [] if block["type"] == "text").strip()
