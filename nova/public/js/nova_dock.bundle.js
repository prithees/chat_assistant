import { createApp, h, reactive } from "vue";
import ChatDock from "./nova/ChatDock.vue";

const state = reactive({ route: "" });

window.solarRunNova = window.solarRunNova || "nova";

function sync() {
	state.route = (frappe.get_route() || [])[0] || "";
}

function start() {
	if (window.novaDock || !frappe.session || frappe.session.user === "Guest") return;
	const mount = document.createElement("div");
	mount.className = "nova-dock";
	document.body.appendChild(mount);
	window.novaDock = createApp({ render: () => h(ChatDock, { route: state.route }) }).mount(mount);
	sync();
	frappe.router.on("change", sync);
}

$(document).on("app_ready", start);
