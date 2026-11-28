frappe.pages["ai-assistant"].on_page_load = function (wrapper) {
	const name = frappe.boot.ai_assistant_name || __("AI Assistant");
	const page = frappe.ui.make_app_page({ parent: wrapper, title: name, single_column: true });
	$(wrapper).addClass("ai-assistant-wrapper");
	const mount = document.createElement("div");
	mount.className = "ai-assistant-page";
	page.main.append(mount);
	// The chat lives in chat_assistant_dock.bundle.js, loaded on every desk page.
	if (window.chatAssistantMountPage) {
		wrapper.assistant_app = window.chatAssistantMountPage(mount);
	} else {
		$(mount).html(`<p class="text-muted">${__("{0} could not load. Reload the page.", [frappe.utils.escape_html(name)])}</p>`);
	}
};
