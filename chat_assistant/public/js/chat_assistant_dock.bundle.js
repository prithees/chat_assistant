import { createApp, h, reactive, ref } from "vue";
import ChatDock from "./chat_assistant/ChatDock.vue";

const state = reactive({ route: "" });
const dock = ref(null);

window.solarRunChatAssistant = window.solarRunChatAssistant || "chat_assistant";

function sync() {
	state.route = (frappe.get_route() || [])[0] || "";
}

function start() {
	if (window.chatAssistantDock || !frappe.session || frappe.session.user === "Guest") return;
	const mount = document.createElement("div");
	mount.className = "chat-assistant-dock";
	document.body.appendChild(mount);
	window.chatAssistantDock = createApp({ render: () => h(ChatDock, { route: state.route, ref: dock }) }).mount(mount);
	sync();
	frappe.router.on("change", sync);
}

// The assistant page (/app/ai-assistant) mounts the same chat full size; the floating dock hides itself there.
window.chatAssistantMountPage = function (element) {
	const app = createApp({ render: () => h(ChatDock, { page: true, route: "ai-assistant" }) });
	app.mount(element);
	return app;
};

// Open the side chat about one record; its questions then run with that record as "this".
window.chatAssistantAsk = function (doctype, name, title) {
	if (dock.value) dock.value.openFor(doctype, name, title);
};

// "Ask AI" on every saved record's form, except the assistant's own setup records.
$(document).on("form-refresh", (event, frm) => {
	if (!frm || !frm.doc || frm.is_new() || !frappe.session || frappe.session.user === "Guest") return;
	if (frm.meta.issingle || frm.meta.istable || String(frm.doctype).startsWith("AI ")) return;
	frm.add_custom_button(__("Ask AI"), () => {
		const title = frm.get_title ? frm.get_title() : frm.doc.name;
		window.chatAssistantAsk(frm.doctype, frm.doc.name, title);
	});
});

$(document).on("app_ready", start);
