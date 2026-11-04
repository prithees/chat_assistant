<template>
	<Teleport to="body">
		<Transition name="nv-fab">
			<button v-if="visible && !open" type="button" class="nv-fab" :title="__('Ask NOVA')" :aria-label="__('Ask NOVA')" @click="show">
				<img :src="face" alt="">
				<span>{{ __("Ask") }}</span>
			</button>
		</Transition>
		<Transition name="nv-pop">
			<section v-if="visible && open" class="nv" role="dialog" :aria-label="__('NOVA')" tabindex="-1" @keydown.esc.stop="close">
				<header class="nv-head">
					<img :src="face" alt="" class="nv-avatar">
					<div class="nv-who">
						<strong>{{ __("NOVA") }}</strong>
						<small><i class="nv-dot"></i>{{ smart ? __("Live data · AI") : __("Live data · quick answers") }}</small>
					</div>
					<button v-if="canLog" type="button" class="nv-ic" :title="__('Question log')" :aria-label="__('Question log')" @click="openLog()"><NvIcon name="rows" /></button>
					<button type="button" class="nv-ic" :title="__('Start over')" :aria-label="__('Start over')" :disabled="!messages.length || pending" @click="reset"><NvIcon name="reset" /></button>
					<button type="button" class="nv-ic" :title="__('Close')" :aria-label="__('Close')" @click="close"><NvIcon name="close" /></button>
				</header>
				<div ref="log" class="nv-log" @click="onLogClick">
					<article class="nv-msg bot">
						<img :src="face" alt="" class="nv-mini">
						<div class="nv-bubble"><p>{{ hello }}</p></div>
					</article>
					<article v-for="(row, i) in messages" :key="i" class="nv-msg" :class="[row.role, { error: row.error, wide: row.table || row.action }]">
						<img v-if="row.role === 'bot'" :src="face" alt="" class="nv-mini">
						<div class="nv-bubble" :class="{ wide: row.table || row.action }">
							<div v-if="row.role === 'bot'" class="nv-text" v-html="render(row.text)"></div>
							<p v-else>{{ row.text }}</p>
							<div v-if="row.table && row.table.chart" class="nv-chart">
								<div v-for="(item, b) in row.table.rows" :key="b" class="nv-bar">
									<span class="nv-bar-label" :title="String(item[row.table.chart.label])">{{ item[row.table.chart.label] }}</span>
									<span class="nv-bar-track"><i :style="{ width: barWidth(row.table, item) }"></i></span>
									<span class="nv-bar-value">{{ figure(item[row.table.chart.value]) }}</span>
								</div>
							</div>
							<div v-else-if="row.table" class="nv-table">
								<table>
									<thead><tr><th v-for="column in row.table.columns" :key="column">{{ heading(column) }}</th></tr></thead>
									<tbody>
										<tr v-for="(item, b) in row.table.rows" :key="b">
											<td v-for="column in row.table.columns" :key="column" :class="{ num: typeof item[column] === 'number' }">
												<button v-if="row.table.doctype && column === 'name'" type="button" class="nv-ref" @click="openForm(row.table.doctype, item[column])">{{ item[column] }}</button>
												<span v-else :title="cell(item[column])">{{ cell(item[column]) }}</span>
											</td>
										</tr>
									</tbody>
								</table>
							</div>
							<div v-if="row.table" class="nv-table-foot">
								<span v-if="!row.table.chart">{{ countText(row.table) }}</span>
								<span v-if="row.log && row.table.export !== false" class="nv-downloads">
								<button type="button" @click="download(row.log, 'csv')"><NvIcon name="download" :size="13" />{{ __("CSV") }}</button>
								<button type="button" @click="download(row.log, 'xlsx')"><NvIcon name="download" :size="13" />{{ __("Excel") }}</button>
							</span>
							</div>
							<div v-if="row.links && row.links.length" class="nv-links">
								<button v-for="(link, b) in row.links" :key="b" type="button" @click="go(link)"><NvIcon :name="link.kind === 'url' ? 'download' : 'open'" :size="13" />{{ link.label }}</button>
							</div>
							<div v-if="row.action" class="nv-action">
								<strong>{{ row.action.title }}</strong>
								<dl>
									<template v-for="(item, b) in row.action.rows" :key="b">
										<dt>{{ item.label }}</dt>
										<dd><s v-if="item.old">{{ item.old }}</s>{{ item.value }}</dd>
									</template>
								</dl>
								<div v-if="row.action.state === 'open'" class="nv-action-buttons">
									<button type="button" class="yes" :disabled="row.action.busy" @click="decide(row, true)">{{ __("Confirm") }}</button>
									<button type="button" :disabled="row.action.busy" @click="decide(row, false)">{{ __("Cancel") }}</button>
								</div>
							</div>
							<time v-if="row.at">{{ clock(row.at) }}</time>
						</div>
						<span v-if="row.role === 'bot' && row.log" class="nv-rate" :class="{ rated: row.rating }">
							<button type="button" :class="{ on: row.rating === 'Up' }" :title="__('Helpful')" :aria-label="__('Helpful')" :aria-pressed="row.rating === 'Up'" @click="rate(row, 'Up')"><NvIcon name="up" :size="13" /></button>
							<button type="button" :class="{ on: row.rating === 'Down' }" :title="__('Not helpful')" :aria-label="__('Not helpful')" :aria-pressed="row.rating === 'Down'" @click="rate(row, 'Down')"><NvIcon name="down" :size="13" /></button>
							<button v-if="canLog" type="button" :title="__('How was this answered?')" :aria-label="__('How was this answered?')" @click="openLog(row.log)"><NvIcon name="info" :size="13" /></button>
						</span>
					</article>
					<article v-if="pending" class="nv-msg bot">
						<img :src="face" alt="" class="nv-mini">
						<div class="nv-bubble nv-typing" :aria-label="__('Thinking…')"><i></i><i></i><i></i><span v-if="step">{{ step }}</span></div>
					</article>
					<div v-if="!pending && suggest.length" class="nv-chips">
						<button v-for="chip in suggest.slice(0, 4)" :key="chip" type="button" @click="send(chip)">{{ chip }}</button>
					</div>
				</div>
				<form class="nv-form" @submit.prevent="send()">
					<textarea ref="input" v-model="draft" rows="1" :placeholder="__('Ask NOVA anything…')" :disabled="pending" @keydown.enter.exact.prevent="send()" @keydown.up="recall($event, -1)" @keydown.down="recall($event, 1)" @input="typed"></textarea>
					<button v-if="canSpeak" type="button" class="nv-mic" :class="{ on: listening }" :disabled="pending" :title="listening ? __('Stop') : __('Speak')" :aria-label="listening ? __('Stop') : __('Speak')" :aria-pressed="listening" @click="listen"><NvIcon name="mic" :size="16" /></button>
					<button type="submit" class="nv-send" :disabled="pending || !draft.trim()" :aria-label="__('Send')"><NvIcon name="send" :size="16" /></button>
				</form>
			</section>
		</Transition>
	</Teleport>
</template>

<script>
import { h } from "vue";

const KEY = "nova.chat.";
const KEEP = 40;
const POLL = 1500;
const POLL_LIMIT = 220000;
const REF = /\[\[([^\]|]+)\|([^\]]*)\]\]/g;
const PATHS = {
	rows: "M4 6h16 M4 12h16 M4 18h16",
	reset: "M4 4v6h6 M20 12a8 8 0 1 1-2.3-5.7L20 9",
	close: "m6 6 12 12 M6 18 18 6",
	up: "M7 11v9H4v-9z M7 11l4-7a2 2 0 0 1 2 2v4h5a2 2 0 0 1 2 2.3l-1.2 6A2 2 0 0 1 16.8 20H7",
	down: "M17 13V4h3v9z M17 13l-4 7a2 2 0 0 1-2-2v-4H6a2 2 0 0 1-2-2.3l1.2-6A2 2 0 0 1 7.2 4H17",
	info: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z M12 11v5 M12 8h.01",
	send: "M4 12 20 4l-6 16-3-7z M11 13l9-9",
	download: "M12 4v11 M7 11l5 5 5-5 M5 20h14",
	open: "M14 4h6v6 M20 4l-9 9 M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
	mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z M5 11a7 7 0 0 0 14 0 M12 18v3",
};

const NvIcon = {
	props: { name: { type: String, required: true }, size: { type: Number, default: 15 } },
	render() {
		return h("svg", { width: this.size, height: this.size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" },
			[h("path", { d: PATHS[this.name] || PATHS.info })]);
	},
};

function escapeHtml(text) {
	return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function serverMessage(error) {
	try {
		const raw = error && (error._server_messages || (error.responseJSON && error.responseJSON._server_messages));
		if (raw) {
			const rows = JSON.parse(raw).map(row => { try { return JSON.parse(row).message; } catch (e) { return row; } });
			return String(rows[rows.length - 1] || "").replace(/<[^>]+>/g, "").trim();
		}
	} catch (e) {}
	return "";
}

export default {
	components: { NvIcon },
	props: { route: { type: String, default: "" } },
	data() {
		return { open: false, messages: [], draft: "", pending: false, suggest: [], smart: false, canLog: false, hidden: [], face: "/assets/nova/images/nova.png", at: -1, kept: "", step: "", waiting: null, listening: false, speech: null };
	},
	computed: {
		visible() { return !this.hidden.includes(this.route); },
		canSpeak() { return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition); },
		hello() {
			const name = (frappe.session.user_fullname || "").split(" ")[0];
			return name ? __("Hi {0}! Ask me about anything in this system you can see.", [name]) : __("Hi! Ask me about anything in this system you can see.");
		},
	},
	watch: {
		visible(now) {
			if (!now) this.close();
		},
	},
	mounted() {
		this.restore();
		if (this.waiting) this.resume();
		frappe.xcall("nova.api.chat.starters").then(data => {
			this.smart = Boolean(data && data.smart);
			this.canLog = Boolean(data && data.log);
			this.hidden = (data && data.hidden) || [];
			if (!this.suggest.length) this.suggest = ((data && data.suggest) || []).map(text => __(text));
		}).catch(() => {});
	},
	methods: {
		__(text, args) { return __(text, args); },
		key() { return KEY + frappe.session.user; },
		restore() {
			try {
				const saved = JSON.parse(sessionStorage.getItem(this.key()) || "null");
				if (saved && Array.isArray(saved.messages)) {
					this.messages = saved.messages.slice(-KEEP);
					this.suggest = saved.suggest || [];
					this.waiting = saved.waiting || null;
				}
			} catch (error) {}
		},
		save() {
			try {
				sessionStorage.setItem(this.key(), JSON.stringify({ messages: this.messages.slice(-KEEP), suggest: this.suggest, waiting: this.waiting }));
			} catch (error) {}
		},
		show() {
			this.open = true;
			this.$nextTick(() => {
				this.scroll();
				if (this.$refs.input) this.$refs.input.focus();
			});
		},
		close() {
			this.open = false;
			if (this.speech) this.speech.stop();
		},
		reset() {
			this.messages = [];
			this.save();
			this.$nextTick(() => this.$refs.input && this.$refs.input.focus());
		},
		clock(at) {
			try { return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch (error) { return ""; }
		},
		typed() {
			this.at = -1;
			this.grow();
		},
		recall(event, step) {
			const box = event.target;
			const asked = this.messages.filter(row => row.role === "user").map(row => row.text);
			if (!asked.length) return;
			const before = box.value.slice(0, box.selectionStart);
			const after = box.value.slice(box.selectionEnd);
			if (step < 0 && before.includes("\n")) return;
			if (step > 0 && (after.includes("\n") || this.at < 0)) return;
			event.preventDefault();
			if (this.at < 0) this.kept = this.draft;
			const next = this.at < 0 ? asked.length - 1 : this.at + step;
			if (next >= asked.length) {
				this.at = -1;
				this.draft = this.kept;
			} else if (next >= 0) {
				this.at = next;
				this.draft = asked[next];
			}
			this.$nextTick(() => {
				this.grow();
				box.setSelectionRange(box.value.length, box.value.length);
			});
		},
		grow() {
			const box = this.$refs.input;
			if (!box) return;
			box.style.height = "auto";
			box.style.height = Math.min(box.scrollHeight, 200) + "px";
		},
		scroll() {
			const log = this.$refs.log;
			if (log) log.scrollTop = log.scrollHeight;
		},
		render(text) {
			let html = "", list = false;
			for (const raw of String(text || "").split("\n")) {
				const line = raw.trim();
				const isItem = line.startsWith("- ") || line.startsWith("• ");
				if (list && !isItem) { html += "</ul>"; list = false; }
				if (!line) continue;
				const body = escapeHtml(isItem ? line.slice(2) : line)
					.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
					.replace(REF, (match, target, title) => `<button type="button" class="nv-ref" data-target="${escapeHtml(target.trim())}">${escapeHtml(title.trim() || target.trim())}</button>`);
				if (isItem) {
					if (!list) { html += "<ul>"; list = true; }
					html += `<li>${body}</li>`;
				} else {
					html += `<p>${body}</p>`;
				}
			}
			if (list) html += "</ul>";
			return html;
		},
		onLogClick(event) {
			const ref = event.target.closest && event.target.closest(".nv-ref");
			if (!ref || !ref.dataset.target) return;
			const value = ref.dataset.target;
			const cut = value.indexOf("/");
			if (cut > 0) frappe.set_route("Form", value.slice(0, cut), value.slice(cut + 1));
		},
		async rate(row, rating) {
			const next = row.rating === rating ? "" : rating;
			try {
				await frappe.xcall("nova.api.chat.rate", { name: row.log, rating: next });
				row.rating = next;
				this.save();
			} catch (error) {}
		},
		go(link) {
			if (link.kind === "url") {
				window.open(link.url, "_blank", "noopener");
			} else if (link.kind === "route") {
				frappe.set_route(...link.route);
			} else if (link.kind === "new") {
				frappe.new_doc(link.doctype, link.values || {});
			} else if (link.kind === "form") {
				frappe.set_route("Form", link.doctype, link.name);
			} else if (link.kind === "report") {
				frappe.route_options = link.filters || {};
				frappe.set_route("query-report", link.report);
			} else {
				frappe.route_options = link.filters || {};
				frappe.set_route("List", link.doctype);
			}
		},
		openForm(doctype, name) {
			frappe.set_route("Form", doctype, name);
		},
		heading(column) {
			const text = String(column).replace(/_/g, " ");
			return text.charAt(0).toUpperCase() + text.slice(1);
		},
		cell(value) {
			if (value === null || value === undefined) return "";
			return typeof value === "number" ? this.figure(value) : String(value);
		},
		figure(value) {
			const number = Number(value);
			return Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(value);
		},
		barWidth(table, item) {
			const top = Math.max(...table.rows.map(row => Math.abs(Number(row[table.chart.value])) || 0));
			return top ? `${Math.max(2, (Math.abs(Number(item[table.chart.value])) || 0) / top * 100)}%` : "2%";
		},
		countText(table) {
			return table.total > table.rows.length ? __("First {0} of {1} rows", [table.rows.length, table.total]) : __("{0} rows", [table.total]);
		},
		download(log, format) {
			window.open(`/api/method/nova.api.chat.export?log=${encodeURIComponent(log)}&format=${format}`, "_blank", "noopener");
		},
		listen() {
			if (this.listening) {
				if (this.speech) this.speech.stop();
				return;
			}
			const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
			const speech = new Speech();
			const start = this.draft ? this.draft.replace(/\s*$/, " ") : "";
			speech.lang = navigator.language || "en-IN";
			speech.interimResults = true;
			speech.continuous = false;
			speech.onresult = event => {
				this.draft = start + Array.from(event.results).map(result => result[0].transcript).join("");
				this.$nextTick(this.grow);
			};
			speech.onend = () => {
				this.listening = false;
				this.speech = null;
				if (this.$refs.input) this.$refs.input.focus();
			};
			speech.onerror = () => {
				this.listening = false;
			};
			this.speech = speech;
			this.listening = true;
			speech.start();
		},
		async decide(row, yes) {
			row.action.busy = true;
			try {
				const data = await frappe.xcall(yes ? "nova.api.chat.confirm" : "nova.api.chat.decline", { ticket: row.action.id });
				row.action.state = data.failed ? "failed" : yes ? "done" : "declined";
				this.messages.push({ role: "bot", text: data.answer, at: Date.now(), error: Boolean(data.failed) });
			} catch (error) {
				row.action.state = "failed";
				this.messages.push({ role: "bot", text: serverMessage(error) || __("That could not be saved."), at: Date.now(), error: true });
			} finally {
				row.action.busy = false;
				this.save();
				this.$nextTick(this.scroll);
			}
		},
		context() {
			return (frappe.get_route() || []).slice(0, 3);
		},
		wait(ms) {
			return new Promise(resolve => setTimeout(resolve, ms));
		},
		async follow(ticket) {
			const stop = Date.now() + POLL_LIMIT;
			while (Date.now() < stop) {
				await this.wait(POLL);
				const data = await frappe.xcall("nova.api.chat.result", { ticket });
				if (data.done) {
					if (data.lost) throw new Error("lost");
					return data.reply;
				}
				this.step = data.step || "";
			}
			throw new Error("timeout");
		},
		take(data) {
			this.messages.push({ role: "bot", text: data.answer, at: Date.now(), log: data.log || null, rating: "", table: data.table || null, action: data.action || null, links: data.links || null });
			this.suggest = (data.suggest || []).map(item => __(item));
			this.smart = data.source === "ai" || data.source === "sql" || this.smart;
			const auto = (data.links || []).find(link => link.auto);
			if (auto) this.go(auto);
		},
		finish() {
			this.pending = false;
			this.step = "";
			this.waiting = null;
			this.save();
			this.$nextTick(() => {
				this.scroll();
				if (this.$refs.input) this.$refs.input.focus();
			});
		},
		sorry(error) {
			this.messages.push({ role: "bot", text: serverMessage(error) || __("Sorry, I could not answer that just now. Please try again."), at: Date.now(), error: true });
		},
		async resume() {
			this.pending = true;
			try {
				this.take(await this.follow(this.waiting));
			} catch (error) {
				this.sorry(error);
			} finally {
				this.finish();
			}
		},
		openLog(name) {
			window.open(typeof name === "string" ? `/app/ai-question/${encodeURIComponent(name)}` : "/app/ai-question", "_blank", "noopener");
		},
		send(text) {
			const question = String(text == null ? this.draft : text).trim();
			if (!question || this.pending) return;
			this.draft = "";
			this.at = -1;
			this.kept = "";
			this.$nextTick(this.grow);
			this.ask(question);
		},
		async ask(text) {
			this.messages.push({ role: "user", text, at: Date.now() });
			this.pending = true;
			this.suggest = [];
			this.save();
			this.$nextTick(this.scroll);
			const history = this.messages.slice(-13, -1).map(row => ({ role: row.role === "bot" ? "assistant" : "user", text: row.text }));
			try {
				const data = await frappe.xcall("nova.api.chat.ask", { text, history, context: this.context() });
				if (data.queued) {
					this.waiting = data.ticket;
					this.save();
					this.take(await this.follow(data.ticket));
				} else {
					this.take(data);
				}
			} catch (error) {
				this.sorry(error);
			} finally {
				this.finish();
			}
		},
	},
};
</script>

<style>
.nv, .nv-fab { --pb-ink: #10213d; --pb-muted: #64748b; --pb-line: #e3e8ef; --pb-card: #fff; --pb-track: #edf1f6; --pb-accent: #2563eb; --pb-accent-deep: #1d4ed8; }
[data-theme="dark"] .nv, [data-theme="dark"] .nv-fab { --pb-ink: #e5ebf3; --pb-muted: #94a3b8; --pb-line: rgba(255,255,255,.1); --pb-card: #1f2328; --pb-track: rgba(255,255,255,.06); --pb-accent: #3b82f6; --pb-accent-deep: #60a5fa; }
.nv-fab { position: fixed; right: 22px; bottom: 22px; z-index: 1092; display: flex; align-items: center; gap: 6px; height: 54px; padding: 0 16px 0 6px; border: 1px solid var(--pb-line); border-radius: 999px; background: var(--pb-card); color: var(--pb-ink); font-size: .84rem; font-weight: 800; box-shadow: 0 14px 30px -10px rgba(15,23,42,.35); cursor: pointer; transition: transform .2s ease, box-shadow .2s ease, bottom .25s ease, right .25s ease; }
.nv-fab img { width: 42px; height: 42px; border-radius: 50%; object-fit: cover; object-position: 50% 0; background: #eef2ff; }
.nv-fab:hover { transform: translateY(-2px); box-shadow: 0 18px 34px -10px rgba(15,23,42,.4); }
.nv-fab-enter-from, .nv-fab-leave-to { opacity: 0; transform: scale(.6); }
.nv-fab-enter-active, .nv-fab-leave-active { transition: opacity .2s ease, transform .25s cubic-bezier(.3,1.4,.5,1); }
.nv { position: fixed; right: 22px; bottom: 22px; z-index: 1095; display: flex; flex-direction: column; width: 390px; max-width: calc(100vw - 24px); height: min(620px, calc(100vh - 44px)); border: 1px solid var(--pb-line); border-radius: 20px; background: var(--pb-card); color: var(--pb-ink); box-shadow: 0 24px 60px -16px rgba(15,23,42,.4); overflow: hidden; outline: none; transform-origin: 100% 100%; }
.nv-pop-enter-from, .nv-pop-leave-to { opacity: 0; transform: translateY(14px) scale(.96); }
.nv-pop-enter-active { transition: opacity .2s ease, transform .3s cubic-bezier(.3,1.3,.5,1); }
.nv-pop-leave-active { transition: opacity .15s ease, transform .15s ease; }
.nv-head { display: flex; align-items: center; gap: 10px; padding: 12px 12px 12px 14px; border-bottom: 1px solid var(--pb-line); background: linear-gradient(135deg, rgba(37,99,235,.08), rgba(79,70,229,.08)); }
.nv-avatar { width: 40px; height: 40px; border-radius: 50%; object-fit: cover; object-position: 50% 0; background: #eef2ff; }
.nv-who { display: flex; flex: 1; flex-direction: column; min-width: 0; }
.nv-who strong { font-size: .92rem; }
.nv-who small { display: flex; align-items: center; gap: 5px; color: var(--pb-muted); font-size: .72rem; font-weight: 600; }
.nv-dot { width: 7px; height: 7px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 0 3px rgba(34,197,94,.2); }
.nv-ic { display: grid; place-items: center; width: 32px; height: 32px; border: 0; border-radius: 10px; background: transparent; color: var(--pb-muted); cursor: pointer; }
.nv-ic:hover:not(:disabled) { background: var(--pb-track); color: var(--pb-ink); }
.nv-ic:disabled { opacity: .4; cursor: default; }
.nv-log { flex: 1; min-height: 0; padding: 14px 12px 8px; overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; scroll-behavior: smooth; }
.nv-msg { display: flex; min-width: 0; align-items: flex-end; gap: 8px; margin: 0 0 10px; animation: nv-in .25s ease both; }
@keyframes nv-in { from { opacity: 0; transform: translateY(6px); } }
.nv-msg.user { flex-direction: row-reverse; }
.nv-mini { width: 26px; height: 26px; flex: none; border-radius: 50%; object-fit: cover; object-position: 50% 0; background: #eef2ff; }
.nv-bubble { position: relative; max-width: 84%; padding: 9px 12px; border-radius: 16px 16px 16px 4px; background: var(--pb-track); color: var(--pb-ink); font-size: .86rem; line-height: 1.4; }
.nv-msg.user .nv-bubble { border-radius: 16px 16px 4px 16px; background: linear-gradient(135deg, #2563eb, #4f46e5); color: #fff; }
.nv-msg.error .nv-bubble { background: #fef2f2; color: #b91c1c; }
.nv-bubble p { margin: 0; white-space: pre-wrap; word-break: break-word; }
.nv-text p { margin: 0 0 4px; }
.nv-text p:last-child { margin: 0; }
.nv-text ul { margin: 2px 0 4px; padding-left: 16px; }
.nv-text li { margin: 0 0 3px; }
.nv-text strong { font-weight: 800; }
.nv-ref { display: inline; padding: 0 4px; border: 0; border-radius: 6px; background: rgba(37,99,235,.12); color: var(--pb-accent-deep); font: inherit; font-weight: 800; line-height: 1.3; cursor: pointer; }
.nv-ref:hover { background: rgba(37,99,235,.22); text-decoration: underline; }
.nv-bubble time { display: block; margin-top: 4px; font-size: .64rem; font-weight: 600; opacity: .6; }
.nv-typing { display: flex; gap: 4px; padding: 12px 14px; }
.nv-typing i { width: 7px; height: 7px; border-radius: 50%; background: var(--pb-muted); animation: nv-dots 1s infinite ease-in-out; }
.nv-typing i:nth-child(2) { animation-delay: .15s; }
.nv-typing i:nth-child(3) { animation-delay: .3s; }
@keyframes nv-dots { 0%, 80%, 100% { transform: translateY(0); opacity: .5; } 40% { transform: translateY(-4px); opacity: 1; } }
.nv-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 2px 0 6px 34px; }
.nv-chips button { padding: 6px 11px; border: 1px solid rgba(37,99,235,.35); border-radius: 999px; background: transparent; color: var(--pb-accent-deep); font-size: .76rem; font-weight: 700; cursor: pointer; transition: background .15s ease; }
.nv-chips button:hover { background: rgba(37,99,235,.1); }
.nv-form { display: flex; align-items: flex-end; gap: 8px; padding: 10px 12px 12px; border-top: 1px solid var(--pb-line); }
.nv-form textarea { flex: 1; min-height: 40px; max-height: 200px; padding: 10px 12px; overflow: hidden; scrollbar-width: none; border: 1px solid var(--pb-line); border-radius: 14px; background: var(--pb-track); color: var(--pb-ink); font: inherit; font-size: .86rem; line-height: 1.35; resize: none; outline: none; transition: border-color .15s ease, box-shadow .15s ease; }
.nv-form textarea::-webkit-scrollbar { display: none; }
.nv-form textarea:focus { border-color: var(--pb-accent); box-shadow: 0 0 0 3px rgba(37,99,235,.15); background: var(--pb-card); }
.nv-send { display: grid; place-items: center; width: 40px; height: 40px; flex: none; border: 0; border-radius: 12px; background: linear-gradient(135deg, #2563eb, #4f46e5); color: #fff; cursor: pointer; transition: transform .15s ease, opacity .15s ease; }
.nv-mic { display: grid; place-items: center; width: 40px; height: 40px; flex: none; border: 1px solid var(--pb-line); border-radius: 12px; background: var(--pb-card); color: var(--pb-muted); cursor: pointer; transition: background .15s ease, color .15s ease; }
.nv-mic:hover:not(:disabled) { color: var(--pb-ink); background: var(--pb-track); }
.nv-mic.on { border-color: rgba(220,38,38,.35); background: #fef2f2; color: #dc2626; animation: nv-pulse 1.2s infinite ease-in-out; }
.nv-mic:disabled { opacity: .45; cursor: default; }
@keyframes nv-pulse { 50% { box-shadow: 0 0 0 4px rgba(220,38,38,.15); } }
.nv-downloads { display: inline-flex; gap: 4px; margin-left: auto; }
.nv-table-foot .nv-downloads button { margin-left: 0; }
.nv-send:hover:not(:disabled) { transform: translateY(-1px); }
.nv-send:disabled { opacity: .45; cursor: default; }
@media (max-width: 480px) { .nv { right: 12px; left: 12px; bottom: 12px; width: auto; max-width: none; } .nv-fab { right: 14px; bottom: 14px; } }
@media (prefers-reduced-motion: reduce) { .nv-msg, .nv-typing i { animation: none; } .nv-log { scroll-behavior: auto; } }
.nv-rate { display: inline-flex; gap: 2px; align-self: flex-end; margin: 0 0 2px 2px; opacity: 0; transition: opacity .15s ease; }
.nv-msg:hover .nv-rate, .nv-rate.rated, .nv-rate:focus-within { opacity: 1; }
.nv-rate button { display: grid; place-items: center; width: 24px; height: 24px; border: 0; border-radius: 8px; background: transparent; color: var(--pb-muted); cursor: pointer; }
.nv-rate button:hover { background: var(--pb-track); color: var(--pb-ink); }
.nv-rate button.on { background: rgba(37,99,235,.12); color: var(--pb-accent-deep); }
.nv-msg.blocked .nv-bubble { border-left: 3px solid #f59e0b; }
.nv-msg.failed .nv-bubble { border-left: 3px solid #dc2626; }
.nv-hidden { display: none; }
.nv-bubble.wide { width: calc(100% - 34px); max-width: none; min-width: 0; }
.nv-msg.wide { flex-wrap: wrap; }
.nv-msg.wide .nv-rate { margin: 0 0 0 34px; }
.nv-typing { align-items: center; }
.nv-typing span { margin-left: 6px; color: var(--pb-muted); font-size: .76rem; font-weight: 600; }
.nv-table { max-width: 100%; max-height: 260px; margin-top: 8px; overflow: auto; border: 1px solid var(--pb-line); border-radius: 10px; background: var(--pb-card); }
.nv-table table { width: max-content; min-width: 100%; margin: 0; table-layout: auto; border-collapse: collapse; font-size: .74rem; }
.nv-table th { position: sticky; top: 0; z-index: 1; padding: 6px 8px; background: var(--pb-track); color: var(--pb-muted); font-weight: 700; text-align: left; white-space: nowrap; }
.nv-table td { max-width: 220px; padding: 5px 8px; overflow: hidden; border-top: 1px solid var(--pb-line); color: var(--pb-ink); text-overflow: ellipsis; white-space: nowrap; }
.nv-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
.nv-table-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 6px; color: var(--pb-muted); font-size: .72rem; font-weight: 600; }
.nv-table-foot button { display: inline-flex; margin-left: auto; align-items: center; gap: 4px; padding: 3px 8px; border: 0; border-radius: 8px; background: rgba(37,99,235,.1); color: var(--pb-accent-deep); font: inherit; cursor: pointer; }
.nv-table-foot button:hover { background: rgba(37,99,235,.18); }
.nv-chart { display: grid; gap: 5px; margin-top: 8px; }
.nv-bar { display: grid; grid-template-columns: 34% 1fr auto; align-items: center; gap: 6px; font-size: .73rem; }
.nv-bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-bar-track { height: 9px; border-radius: 5px; background: var(--pb-card); overflow: hidden; }
.nv-bar-track i { display: block; height: 100%; border-radius: 5px; background: #bfd3fb; }
.nv-bar-value { font-weight: 700; font-variant-numeric: tabular-nums; }
.nv-links { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.nv-links button { display: inline-flex; align-items: center; gap: 5px; padding: 5px 10px; border: 1px solid rgba(37,99,235,.3); border-radius: 8px; background: rgba(37,99,235,.08); color: var(--pb-accent-deep); font: inherit; font-size: .76rem; font-weight: 700; cursor: pointer; }
.nv-links button:hover { background: rgba(37,99,235,.16); }
.nv-action { margin-top: 8px; padding: 10px; border: 1px solid var(--pb-line); border-radius: 10px; background: var(--pb-card); }
.nv-action strong { display: block; margin-bottom: 6px; font-size: .8rem; }
.nv-action dl { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; margin: 0; font-size: .76rem; }
.nv-action dt { color: var(--pb-muted); font-weight: 600; }
.nv-action dd { margin: 0; word-break: break-word; }
.nv-action s { margin-right: 6px; color: var(--pb-muted); }
.nv-action-buttons { display: flex; gap: 6px; margin-top: 10px; }
.nv-action-buttons button { flex: 1; padding: 6px 10px; border: 1px solid var(--pb-line); border-radius: 8px; background: var(--pb-card); color: var(--pb-ink); font: inherit; font-size: .78rem; font-weight: 700; cursor: pointer; }
.nv-action-buttons button.yes { border-color: rgba(37,99,235,.35); background: rgba(37,99,235,.12); color: var(--pb-accent-deep); }
.nv-action-buttons button:disabled { opacity: .5; cursor: default; }
</style>
