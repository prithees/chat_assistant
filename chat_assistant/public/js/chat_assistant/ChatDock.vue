<template>
	<Teleport to="body" :disabled="page">
		<Transition name="nv-fab">
			<button v-if="!page && visible && !open" type="button" class="nv-fab" :title="__('Ask {0}', [assistantName])" :aria-label="insightNew ? __('Ask {0}, {1} new alerts', [assistantName, insightNew]) : __('Ask {0}', [assistantName])" @click="show">
				<NvFace :avatar="avatar" size="fab" />
				<span>{{ __("Ask AI") }}</span>
				<em v-if="insightNew" class="nv-badge" aria-hidden="true">{{ insightNew > 9 ? "9+" : insightNew }}</em>
			</button>
		</Transition>
		<!-- A plain fact about the record on screen (date passed, money due, waiting for you); opens the chat about it. -->
		<Transition name="nv-fab">
			<div v-if="!page && visible && !open && hints.length && hintPeek" class="nv-peek" :class="hints[0].level.toLowerCase()" role="status">
				<button type="button" class="nv-peek-main" @click="openHint(hints[0])">
					<NvIcon :name="hints[0].level === 'Info' ? 'info' : 'alert'" :size="14" />
					<span>{{ hints[0].text }}</span>
					<small v-if="hints.length > 1">{{ __("+{0} more", [hints.length - 1]) }}</small>
				</button>
				<button type="button" class="nv-peek-x" :title="__('Hide')" :aria-label="__('Hide')" @click="hintPeek = false"><NvIcon name="close" :size="12" /></button>
			</div>
		</Transition>
		<Transition name="nv-pop" :css="!page">
			<section v-if="page || (visible && open)" ref="panel" class="nv" :class="{ 'nv-page': page }" :role="page ? 'region' : 'dialog'" :aria-label="assistantName" tabindex="-1" @keydown.esc.stop="!page && close()">
				<!-- Sidebar: conversations kept in ERPNext, plus the Manage panel -->
				<aside v-if="page" class="nv-side" :class="{ slim: side.slim }">
					<div class="nv-brand">
						<NvFace :avatar="avatar" />
						<strong v-if="!side.slim">{{ assistantName }}</strong>
						<button type="button" class="nv-ic" :title="side.slim ? __('Open sidebar') : __('Close sidebar')" :aria-label="side.slim ? __('Open sidebar') : __('Close sidebar')" :aria-expanded="!side.slim" @click="toggleSlim"><NvIcon name="sidebar" /></button>
					</div>
					<button type="button" class="nv-new" :disabled="pending" :title="__('New chat')" @click="newChat"><NvIcon name="pen" :size="15" /><span v-if="!side.slim">{{ __("New chat") }}</span></button>
					<template v-if="side.slim">
						<button type="button" class="nv-ic nv-rail" :title="__('Search chats')" :aria-label="__('Search chats')" @click="openSearch"><NvIcon name="search" /></button>
						<button v-if="manage && manage.kinds.length" type="button" class="nv-ic nv-rail" :title="__('Manage')" :aria-label="__('Manage')" @click="openGroup('manage')"><NvIcon name="tool" /></button>
					</template>
					<template v-else>
						<label class="nv-search">
							<NvIcon name="search" :size="14" />
							<input ref="search" v-model="filter" type="search" :placeholder="__('Search chats')" :aria-label="__('Search chats')" @keydown.esc="filter = ''">
						</label>
						<div class="nv-side-scroll" @click="menuFor = null">
							<template v-for="block in chatGroups" :key="block.label">
								<p class="nv-when">{{ block.label }}</p>
								<div v-for="row in block.rows" :key="row.name" class="nv-chat" :class="{ current: row.name === current, menu: menuFor === row.name }">
									<input v-if="renaming && renaming.name === row.name" v-model="renaming.title" class="nv-rename" :aria-label="__('Chat title')" maxlength="80" @click.stop @keydown.enter.prevent="saveRename" @keydown.esc.prevent="renaming = null" @blur="saveRename">
									<button v-else type="button" class="nv-chat-main" :disabled="pending" :title="row.title" @click="openChat(row.name)">
										<NvIcon v-if="row.pinned" name="pin" :size="12" /><NvIcon v-else-if="row.shared" name="users" :size="12" /><span>{{ row.title }}</span>
									</button>
									<button v-if="!renaming || renaming.name !== row.name" type="button" class="nv-chat-more" :title="__('More')" :aria-label="__('More')" :aria-expanded="menuFor === row.name" @click.stop="menuFor = menuFor === row.name ? null : row.name"><NvIcon name="dots" :size="15" /></button>
									<div v-if="menuFor === row.name" class="nv-menu" role="menu" @click.stop>
										<p v-if="row.shared" class="nv-menu-note">{{ __("Shared by {0}", [row.shared_by]) }}</p>
										<template v-if="!row.shared">
											<button type="button" role="menuitem" @click="pinChat(row)"><NvIcon name="pin" :size="14" />{{ row.pinned ? __("Unpin") : __("Pin") }}</button>
											<button type="button" role="menuitem" @click="startRename(row)"><NvIcon name="pen" :size="14" />{{ __("Rename") }}</button>
											<button type="button" role="menuitem" @click="share(row)"><NvIcon name="users" :size="14" />{{ __("Share") }}</button>
										</template>
										<button type="button" role="menuitem" @click="pdf(row.name)"><NvIcon name="download" :size="14" />{{ __("Download PDF") }}</button>
										<button v-if="!row.shared" type="button" role="menuitem" class="danger" @click="deleteChat(row)"><NvIcon name="trash" :size="14" />{{ __("Delete") }}</button>
									</div>
								</div>
							</template>
							<p v-if="!chatGroups.length" class="nv-none">{{ filter ? __("No chats match.") : __("Your chats will show up here.") }}</p>
							<section v-if="manage && manage.kinds.length" class="nv-group nv-manage-group">
								<button type="button" class="nv-group-head" :aria-expanded="!side.closed.manage" @click="toggleGroup('manage')">
									<NvIcon name="chev" :size="12" :class="{ turned: side.closed.manage }" class="nv-chev" />{{ __("Manage") }}
								</button>
								<div v-show="!side.closed.manage" class="nv-manage">
									<div class="nv-tabs" role="tablist">
										<button v-for="kind in manage.kinds" :key="kind.key" type="button" role="tab" :aria-selected="kind.key === manageKind.key" :class="{ on: kind.key === manageKind.key }" @click="manageTab = kind.key">
											<NvIcon :name="kind.icon" :size="13" /><span>{{ kind.label }}</span><em>{{ kind.items.length }}</em>
										</button>
									</div>
									<button v-if="manageKind.can_create" type="button" class="nv-add" @click="create(manageKind.key)"><NvIcon name="plus" :size="14" />{{ __("New {0}", [manageKind.singular]) }}</button>
									<div v-for="row in manageItems" :key="row.name" class="nv-item nv-thing" :class="{ off: !row.enabled }">
										<button type="button" class="nv-item-main" :title="__('Open {0}', [row.title])" @click="openThing(row)">
											<NvIcon :name="manageKind.icon" :size="13" /><span class="nv-item-text"><b>{{ row.title }}</b><small v-if="row.sub">{{ row.sub }}</small></span>
										</button>
										<label v-if="manageKind.can_write" class="nv-switch" :title="row.enabled ? __('On, click to turn off') : __('Off, click to turn on')">
											<input type="checkbox" :checked="Boolean(row.enabled)" :disabled="row.busy" :aria-label="__('Turn {0} on or off', [row.title])" @change="toggleThing(row, $event)"><i></i>
										</label>
									</div>
									<p v-if="!manageItems.length" class="nv-none">{{ filter ? __("Nothing matches.") : __("None yet.") }}</p>
									<template v-if="manageKind.key === 'tools' && manage.builtin.length">
										<button type="button" class="nv-group-head nv-sub-head" :aria-expanded="showBuiltin" @click="showBuiltin = !showBuiltin">
											<NvIcon name="chev" :size="12" :class="{ turned: !showBuiltin }" class="nv-chev" />{{ __("Built in") }}<em>{{ builtinShown.length }}</em>
										</button>
										<div v-show="showBuiltin">
											<div v-for="tool in builtinShown" :key="tool.name" class="nv-builtin" :title="tool.about">
												<NvIcon name="spark" :size="12" /><span><b>{{ tool.label }}</b><small>{{ tool.about }}</small></span>
											</div>
										</div>
									</template>
								</div>
							</section>
						</div>
						<div class="nv-side-foot">
							<div v-if="isAdmin" class="nv-setup-row">
								<a v-for="item in setup" :key="item.route" class="nv-tile" :href="'/app/' + item.route" :title="__(item.label)" @click.prevent="goRoute(item.route)"><NvIcon :name="item.icon" :size="14" /><span>{{ __(item.label) }}</span></a>
							</div>
							<div class="nv-me"><span class="nv-initials">{{ initials }}</span><span>{{ fullName }}</span></div>
						</div>
					</template>
				</aside>

				<div class="nv-main" :class="{ empty: !messages.length && !pending }">
					<header class="nv-head">
						<NvFace v-if="!page" :avatar="avatar" />
						<div class="nv-who">
							<strong :title="page ? chatTitle : assistantName">{{ page ? chatTitle : assistantName }}</strong>
							<small><i class="nv-dot" :class="{ busy: pending }"></i>{{ pending ? (step || __("Thinking…")) : __("Answers from your ERPNext data") }}</small>
						</div>
						<select v-if="profiles.length" class="nv-profile" :value="profile || '-'" :disabled="pending" :title="__('Profile: which tools, notes and starters the assistant uses')" :aria-label="__('Profile')" @change="setProfile($event.target.value)">
							<option value="-">{{ __("General") }}</option>
							<option v-for="row in profiles" :key="row.name" :value="row.name">{{ row.name }}</option>
						</select>
						<button v-if="!page" type="button" class="nv-ic" :title="__('New chat')" :aria-label="__('New chat')" :disabled="!messages.length || pending" @click="newChat"><NvIcon name="pen" /></button>
						<button v-if="page && current && !readOnly" type="button" class="nv-ic" :title="__('Share')" :aria-label="__('Share')" @click="share({ name: current, title: chatTitle })"><NvIcon name="users" /></button>
						<button v-if="page && current" type="button" class="nv-ic" :title="__('Download PDF')" :aria-label="__('Download PDF')" @click="pdf(current)"><NvIcon name="download" /></button>
						<button v-if="page && canFull" type="button" class="nv-ic" :title="full ? __('Exit full screen') : __('Full screen')" :aria-label="full ? __('Exit full screen') : __('Full screen')" :aria-pressed="full" @click="toggleFull"><NvIcon :name="full ? 'shrink' : 'expand'" /></button>
						<button v-if="canLog" type="button" class="nv-ic" :title="__('Question log')" :aria-label="__('Question log')" @click="openLog()"><NvIcon name="rows" /></button>
						<button v-if="!page" type="button" class="nv-ic" :title="__('Open full page')" :aria-label="__('Open full page')" @click="expand"><NvIcon name="expand" /></button>
						<button v-if="!page" type="button" class="nv-ic" :title="__('Close')" :aria-label="__('Close')" @click="close"><NvIcon name="close" /></button>
					</header>

					<div v-if="healthShown.length" class="nv-health">
						<div v-for="row in healthShown" :key="row.key" class="nv-alert" :class="row.level" role="status">
							<NvIcon :name="row.level === 'error' ? 'alert' : 'info'" :size="15" />
							<div class="nv-alert-text"><b>{{ row.title }}</b><small v-if="row.detail">{{ row.detail }}</small></div>
							<button v-if="row.action" type="button" class="nv-alert-go" @click="goRoute(row.action.route)">{{ row.action.label }}</button>
							<button type="button" class="nv-alert-x" :title="__('Dismiss')" :aria-label="__('Dismiss')" @click="dismiss(row.key)"><NvIcon name="close" :size="13" /></button>
						</div>
					</div>
					<!-- For you: what the AI Watches found for this person, and the day at a glance. -->
					<section v-if="!readOnly && (insights.length || briefShown || approvals.length)" class="nv-foryou" :class="{ shut: !forYouOpen }">
						<button type="button" class="nv-foryou-head" :aria-expanded="forYouOpen" @click="toggleForYou">
							<NvIcon name="bell" :size="14" />
							<b>{{ __("For you") }}</b>
							<em v-if="insights.length || approvals.length">{{ insights.length + approvals.length }}</em>
							<span class="nv-grow"></span>
							<NvIcon name="chev" :size="13" class="nv-chev" :class="{ turned: !forYouOpen }" />
						</button>
						<div v-show="forYouOpen" class="nv-foryou-body">
							<!-- Approvals: changes proposed to this person that still wait, from any chat; checked again on approval. -->
							<div v-if="approvals.length" class="nv-ins-group">
								<p class="nv-ins-label">{{ __("Waiting for your approval") }} <em>{{ approvals.length }}</em></p>
								<div v-for="item in approvals" :key="item.id" class="nv-ins" :class="item.problem ? 'urgent' : 'warning'">
									<i class="nv-ins-dot"></i>
									<div class="nv-ins-text">
										<b class="nv-ins-title">{{ item.title }}</b>
										<small>{{ approvalLine(item) }}</small>
										<small v-if="item.problem" class="nv-appr-problem">{{ __("Changed since it was proposed:") }} {{ item.problem }}</small>
										<div class="nv-ins-acts">
											<button v-if="!item.problem" type="button" class="go" :disabled="pending || item.busy" @click="decideApproval(item, true)">{{ __("Approve") }}</button>
											<button type="button" :disabled="pending || item.busy" @click="inspectApproval(item)"><NvIcon name="eye" :size="12" />{{ __("Inspect") }}</button>
											<button type="button" class="x" :disabled="item.busy" :title="__('Reject')" :aria-label="__('Reject')" @click="decideApproval(item, false)"><NvIcon name="close" :size="12" /></button>
										</div>
									</div>
								</div>
							</div>
							<div v-if="briefShown" class="nv-brief">
								<p><NvIcon name="spark" :size="13" /><span>{{ greeting }} <b>{{ briefLine }}</b></span></p>
								<div class="nv-brief-asks">
									<button v-for="text in brief.asks" :key="text" type="button" :disabled="pending" @click="send(text)">{{ text }}</button>
									<button type="button" class="nv-brief-x" :title="__('Hide for today')" :aria-label="__('Hide for today')" @click="hideBrief"><NvIcon name="close" :size="12" /></button>
								</div>
							</div>
							<div v-for="group in insightGroups" :key="group.key" class="nv-ins-group">
								<p class="nv-ins-label">{{ group.label }} <em>{{ group.rows.length }}</em></p>
								<div v-for="item in group.shown" :key="item.name" class="nv-ins" :class="[item.severity.toLowerCase(), { fresh: item.status === 'New' }]">
									<i class="nv-ins-dot" :title="__(item.severity)"></i>
									<div class="nv-ins-text">
										<button v-if="item.reference_doctype && item.reference_name" type="button" class="nv-ins-title" :title="__('Open')" @click="openInsight(item)">{{ item.title }}</button>
										<b v-else class="nv-ins-title">{{ item.title }}</b>
										<small v-if="item.detail">{{ item.detail }}</small>
										<div class="nv-ins-acts">
											<button v-if="item.act" type="button" class="go" :disabled="pending || item.busy" @click="actInsight(item)">{{ item.act === "Assign To Me" ? __("Assign to me") : __("Add follow-up") }}</button>
											<button v-if="item.ask" type="button" :disabled="pending" @click="askInsight(item)"><NvIcon name="spark" :size="12" />{{ __("Ask") }}</button>
											<button type="button" :disabled="item.busy" :title="__('Remind me tomorrow')" @click="snoozeInsight(item)"><NvIcon name="clock" :size="12" />{{ __("Later") }}</button>
											<button type="button" class="x" :disabled="item.busy" :title="__('Dismiss')" :aria-label="__('Dismiss')" @click="dismissInsight(item)"><NvIcon name="close" :size="12" /></button>
										</div>
									</div>
								</div>
								<button v-if="group.rows.length > group.shown.length" type="button" class="nv-ins-more" @click="expanded = { ...expanded, [group.key]: true }">{{ __("Show all {0}", [group.rows.length]) }}</button>
							</div>
						</div>
					</section>
					<div ref="log" class="nv-log" @click="onLogClick" @scroll="onScroll">
						<div class="nv-column">
							<div v-if="!messages.length && !pending" class="nv-welcome">
								<NvFace :avatar="avatar" size="big" />
								<h2>{{ __("What can I help with?") }}</h2>
								<p>{{ hello }}</p>
							</div>
							<article v-for="(row, i) in messages" :key="i" class="nv-turn" :class="[row.role, { error: row.error, wide: !row.typing && (row.table || row.action || row.scenario) }]">
								<template v-if="row.role === 'user'">
									<div v-if="editing === i" class="nv-edit">
										<textarea v-model="editText" rows="3" :aria-label="__('Edit your message')" @keydown.enter.exact.prevent="resendEdit(i)" @keydown.esc.prevent="editing = null"></textarea>
										<div><button type="button" @click="editing = null">{{ __("Cancel") }}</button><button type="button" class="yes" :disabled="!editText.trim() || pending" @click="resendEdit(i)">{{ __("Send") }}</button></div>
									</div>
									<template v-else>
										<div v-if="row.files && row.files.length" class="nv-files sent">
											<a v-for="file in row.files" :key="file.name" :href="file.url || null" target="_blank" rel="noopener"><NvIcon name="file" :size="13" /><span>{{ file.file_name }}</span></a>
										</div>
										<div class="nv-user"><p>{{ row.text }}</p></div>
										<div class="nv-acts">
											<button type="button" :title="row.copied ? __('Copied') : __('Copy')" :aria-label="__('Copy')" @click="copy(row)"><NvIcon :name="row.copied ? 'check' : 'copy'" :size="14" /></button>
											<button type="button" :title="__('Edit')" :aria-label="__('Edit')" :disabled="pending" @click="startEdit(i)"><NvIcon name="pen" :size="14" /></button>
										</div>
									</template>
								</template>
								<template v-else>
									<NvFace :avatar="avatar" size="small" />
									<div class="nv-answer">
										<div class="nv-text" :class="{ typing: row.typing }" v-html="render(row.typing ? row.text.slice(0, row.reveal || 0) : row.text)"></div>
										<template v-if="!row.typing">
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
											<!-- What-if: the baseline comes from the server; moving a slider re-runs the same arithmetic here, with no new question. -->
											<div v-if="row.scenario && row.scenario.base" class="nv-scn">
												<div class="nv-scn-head"><NvIcon name="spark" :size="14" /><b>{{ __("What if") }}</b><small>{{ scenarioWhen(row.scenario) }}</small></div>
												<div class="nv-scn-knobs">
													<label v-for="knob in scenarioKnobs" :key="knob.key">
														<span>{{ knob.label }}</span>
														<input type="range" :min="knob.min" :max="knob.max" step="0.5" :value="row.scenario.changes[knob.key] || 0" :aria-label="knob.label"
															@input="setKnob(row, knob.key, $event.target.value)" @change="persistSoon()">
														<output>{{ signed(row.scenario.changes[knob.key] || 0) }}%</output>
													</label>
												</div>
												<div class="nv-scn-scroll">
													<table>
														<thead><tr><th></th><th>{{ __("Now") }}</th><th>{{ __("What if") }}</th><th>{{ __("Change") }}</th></tr></thead>
														<tbody><tr v-for="line in scenarioLines(row.scenario)" :key="line.key"><th>{{ line.label }}</th><td>{{ line.now }}</td><td>{{ line.then }}</td><td :class="line.tone">{{ line.change }}</td></tr></tbody>
													</table>
												</div>
												<p v-if="scenarioEven(row.scenario) != null && row.scenario.changes.cost" class="nv-scn-even">{{ __("To keep the margin as it is, selling prices would need to change by {0}%.", [signed(scenarioEven(row.scenario))]) }}</p>
												<details class="nv-scn-more">
													<summary>{{ __("Items and assumptions") }}</summary>
													<div v-if="row.scenario.items && row.scenario.items.length" class="nv-scn-scroll">
														<table>
															<thead><tr><th>{{ __("Item") }}</th><th>{{ __("Margin now") }}</th><th>{{ __("Change") }}</th></tr></thead>
															<tbody><tr v-for="item in scenarioItems(row.scenario)" :key="item.item_code"><th :title="item.item_code">{{ item.item_name || item.item_code }}</th><td>{{ item.now }}</td><td :class="item.tone">{{ item.change }}</td></tr></tbody>
														</table>
													</div>
													<ul><li v-for="(text, a) in [...(row.scenario.assumptions || []), ...(row.scenario.notes || [])]" :key="a">{{ text }}</li></ul>
												</details>
											</div>
											<!-- Where the figures came from, built from the lookups themselves; collapsed so the answer stays short. -->
											<details v-if="row.evidence && row.evidence.length" class="nv-evidence">
												<summary><NvIcon name="shield" :size="13" /><span>{{ __("Evidence") }}</span><em>{{ row.evidence.length === 1 ? __("1 source") : __("{0} sources", [row.evidence.length]) }}</em></summary>
												<ul>
													<li v-for="(src, s) in row.evidence" :key="s">
														<div class="nv-ev-head"><b>{{ src.label }}</b><time v-if="src.at" :title="__('When the data was read')">{{ src.at }}</time></div>
														<p class="nv-ev-method">{{ src.method }}<span v-if="src.count != null"> · {{ src.count === 1 ? __("1 row") : __("{0} rows", [src.count]) }}</span></p>
														<div v-if="src.records && src.records.names && src.records.names.length" class="nv-ev-records">
															<button v-for="name in src.records.names" :key="name" type="button" class="nv-ref" @click="openForm(src.records.doctype, name)">{{ name }}</button>
															<small v-if="src.records.more">{{ __("+{0} more", [src.records.more]) }}</small>
														</div>
														<p v-for="(note, n) in src.notes || []" :key="n" class="nv-ev-note"><NvIcon name="info" :size="12" />{{ note }}</p>
													</li>
												</ul>
											</details>
											<div v-if="row.action" class="nv-action" :class="row.action.state">
												<strong>{{ row.action.title }}</strong>
												<dl>
													<template v-for="(item, b) in row.action.rows" :key="b">
														<dt>{{ item.label }}</dt>
														<dd><s v-if="item.old">{{ item.old }}</s>{{ item.value }}</dd>
													</template>
												</dl>
												<div v-for="(part, t) in row.action.tables || []" :key="'t' + t" class="nv-action-table">
													<small>{{ part.label }}</small>
													<div class="nv-action-scroll">
														<table>
															<thead><tr><th v-for="col in part.columns" :key="col">{{ col }}</th></tr></thead>
															<tbody><tr v-for="(line, r) in part.rows" :key="r"><td v-for="(cell, c) in line" :key="c">{{ cell }}</td></tr></tbody>
														</table>
													</div>
													<small v-if="part.more">{{ __("and {0} more rows", [part.more]) }}</small>
													<p v-if="part.total != null" class="nv-action-total"><span>{{ __("Total before tax") }}</span><b>{{ money(part.total) }}</b></p>
												</div>
												<p v-if="row.action.note" class="nv-action-note"><NvIcon name="info" :size="13" />{{ row.action.note }}</p>
												<div v-if="row.action.state === 'open'" class="nv-action-buttons">
													<button type="button" class="yes" :disabled="row.action.busy" @click="decide(row, true)">{{ __("Confirm") }}</button>
													<button type="button" :disabled="row.action.busy" @click="decide(row, false)">{{ __("Cancel") }}</button>
												</div>
												<em v-else class="nv-action-state">{{ row.action.state === 'done' ? __("Done") : row.action.state === 'declined' ? __("Cancelled") : __("Not saved") }}</em>
											</div>
											<div class="nv-acts" :class="{ last: i === lastBot }">
												<button type="button" :title="row.copied ? __('Copied') : __('Copy')" :aria-label="__('Copy')" @click="copy(row)"><NvIcon :name="row.copied ? 'check' : 'copy'" :size="14" /></button>
												<template v-if="row.log">
													<button type="button" :class="{ on: row.rating === 'Up' }" :title="__('Good answer')" :aria-label="__('Good answer')" :aria-pressed="row.rating === 'Up'" @click="rate(row, 'Up')"><NvIcon name="up" :size="14" /></button>
													<button type="button" :class="{ on: row.rating === 'Down' }" :title="__('Bad answer')" :aria-label="__('Bad answer')" :aria-pressed="row.rating === 'Down'" @click="rate(row, 'Down')"><NvIcon name="down" :size="14" /></button>
												</template>
												<button v-if="canRead && row.text && !row.error" type="button" :class="{ on: speaking === i }" :title="speaking === i ? __('Stop reading') : __('Read aloud')" :aria-label="speaking === i ? __('Stop reading') : __('Read aloud')" :aria-pressed="speaking === i" @click="readAloud(row, i)"><NvIcon :name="speaking === i ? 'square' : 'speaker'" :size="14" /></button>
												<button v-if="row.log && row.table && !readOnly" type="button" :title="__('Pin to my workspace')" :aria-label="__('Pin to my workspace')" @click="pinAnswer(row, i)"><NvIcon name="pin" :size="14" /></button>
												<button v-if="questionBefore(i) !== null" type="button" :title="__('Try again')" :aria-label="__('Try again')" :disabled="pending" @click="retry(i)"><NvIcon name="reset" :size="14" /></button>
												<button v-if="canLog && row.log" type="button" :title="__('How was this answered?')" :aria-label="__('How was this answered?')" @click="openLog(row.log)"><NvIcon name="info" :size="14" /></button>
												<time v-if="row.at">{{ clock(row.at) }}</time>
											</div>
										</template>
									</div>
								</template>
							</article>
							<article v-if="pending" class="nv-turn bot">
								<NvFace :avatar="avatar" size="small" />
								<div class="nv-answer">
									<div v-if="partial" class="nv-text typing" aria-live="polite" v-html="render(partial)"></div>
									<div v-else class="nv-thinking"><i></i><span>{{ step || __("Thinking…") }}</span></div>
								</div>
							</article>
							<div v-if="!pending && messages.length && suggest.length" class="nv-chips">
								<button v-for="chip in suggest.slice(0, 4)" :key="chip" type="button" @click="send(chip)">{{ chip }}</button>
							</div>
						</div>
					</div>

					<button v-if="!atBottom && messages.length" type="button" class="nv-down" :title="__('Jump to latest')" :aria-label="__('Jump to latest')" @click="scroll(true)"><NvIcon name="arrowdown" :size="16" /></button>

					<div v-if="readOnly" class="nv-readonly">
						<div class="nv-column">
							<p><NvIcon name="users" :size="15" /><span>{{ __("Shared with you by {0}. You can read it but not change it.", [sharedBy]) }}</span></p>
							<button type="button" @click="continueCopy">{{ __("Continue in my own chat") }}</button>
						</div>
					</div>
					<form v-else class="nv-form" @submit.prevent="send()">
						<div class="nv-column">
							<div v-if="about" class="nv-about">
								<div class="nv-about-chip">
									<NvIcon name="doc" :size="13" />
									<span>{{ __("About") }} <b>{{ __(about.doctype) }} {{ about.title }}</b></span>
									<button type="button" :title="__('Stop asking about this record')" :aria-label="__('Stop asking about this record')" @click="about = null"><NvIcon name="close" :size="12" /></button>
								</div>
								<div v-if="aboutHints.length" class="nv-hints">
									<button v-for="hint in aboutHints" :key="hint.text" type="button" :class="hint.level.toLowerCase()" :disabled="pending || !hint.ask" :title="hint.ask || hint.text" @click="hint.ask && send(hint.ask)">
										<NvIcon :name="hint.level === 'Info' ? 'info' : 'alert'" :size="12" />{{ hint.text }}
									</button>
								</div>
								<div v-if="!pending" class="nv-about-asks">
									<button v-for="text in aboutAsks" :key="text" type="button" @click="send(text)">{{ text }}</button>
								</div>
							</div>
							<div class="nv-composer" :class="{ focus: focused, drop: dropping }" @dragover.prevent="dropping = !readOnly" @dragleave="dropping = false" @drop.prevent="dropped">
								<div v-if="files.length || uploading" class="nv-files">
									<span v-for="(file, f) in files" :key="file.name" :title="__('Sent with each question in this chat until you remove it')">
										<NvIcon name="file" :size="13" /><span>{{ file.file_name }}</span>
										<button type="button" :title="__('Remove')" :aria-label="__('Remove {0}', [file.file_name])" :disabled="pending" @click="files.splice(f, 1)"><NvIcon name="close" :size="11" /></button>
									</span>
									<span v-if="uploading" class="busy"><i class="nv-dot busy"></i>{{ __("Uploading…") }}</span>
								</div>
								<textarea ref="input" v-model="draft" rows="1" :placeholder="files.length ? __('Ask about the file or your data') : __('Ask anything about your data')" :disabled="pending" @focus="focused = true" @blur="focused = false" @keydown.enter.exact.prevent="send()" @keydown.up="recall($event, -1)" @keydown.down="recall($event, 1)" @input="typed" @paste="pasted"></textarea>
								<div class="nv-composer-row">
									<button type="button" class="nv-mic" :disabled="pending || uploading || files.length >= MAX_FILES" :title="__('Attach a file (PDF, Excel, CSV, text or image)')" :aria-label="__('Attach a file')" @click="$refs.picker.click()"><NvIcon name="clip" :size="17" /></button>
									<input ref="picker" type="file" hidden multiple :accept="ACCEPT" @change="picked" />
									<label v-if="languages.length" class="nv-lang" :title="__('Answer language')">
										<NvIcon name="globe" :size="14" />
										<select v-model="lang" :aria-label="__('Answer language')" :disabled="pending">
											<option value="">{{ __("Auto") }}</option>
											<option v-for="item in languages" :key="item.code" :value="item.code">{{ item.label }}</option>
										</select>
									</label>
									<label v-if="languages.length" class="nv-lang" :class="{ set: lang2 }" :title="__('Also answer in a second language')">
										<NvIcon name="plus" :size="13" />
										<select v-model="lang2" :aria-label="__('Also answer in')" :disabled="pending">
											<option value="">{{ __("One language") }}</option>
											<option v-for="item in languages.filter(item => item.code !== lang)" :key="item.code" :value="item.code">{{ __("Also in {0}", [item.label]) }}</option>
										</select>
									</label>
									<span class="nv-grow"></span>
									<button v-if="canSpeak" type="button" class="nv-mic" :class="{ on: listening }" :disabled="pending" :title="listening ? __('Stop listening') : __('Speak')" :aria-label="listening ? __('Stop listening') : __('Speak')" :aria-pressed="listening" @click="listen"><NvIcon name="mic" :size="17" /></button>
									<button v-if="pending" type="button" class="nv-send stop" :title="__('Stop')" :aria-label="__('Stop')" @click="stop"><NvIcon name="square" :size="13" /></button>
									<button v-else type="submit" class="nv-send" :disabled="!draft.trim()" :aria-label="__('Send')"><NvIcon name="arrowup" :size="17" /></button>
								</div>
							</div>
							<div v-if="!messages.length && !pending && starters.length" class="nv-starters">
								<button v-for="text in starters.slice(0, 4)" :key="text" type="button" @click="send(text)"><NvIcon name="spark" :size="13" />{{ text }}</button>
							</div>
							<small class="nv-hint">{{ __("Answers come only from the ERPNext data you are allowed to see. Check important figures.") }}</small>
						</div>
					</form>
				</div>
			</section>
		</Transition>
	</Teleport>
</template>

<script>
import { h } from "vue";
import { CREATE } from "./manage.js";
import { shareChat } from "./share.js";

const KEY = "chat_assistant.chat.";
const KEEP = 60;
const POLL = 1500;
const POLL_LIVE = 500;
const MAX_FILES = 3;
const MAX_FILE_MB = 8;
const ACCEPT = ".pdf,.xlsx,.xlsm,.csv,.tsv,.txt,.md,.json,.xml,.png,.jpg,.jpeg,.webp";
const POLL_LIMIT = 220000;
const SAVE_DELAY = 700;
const REF = /\[\[([^\]|]+)\|([^\]]*)\]\]/g;
const PAGE_ROUTE = "ai-assistant";
const LANG_KEY = "chat_assistant.lang.";
const LANG2_KEY = "chat_assistant.lang2.";
const TWO_PARTS = /^---\s*([^-\n][^\n]*?)\s*---$/;
const SIDE_KEY = "chat_assistant.side.";
const BRIEF_KEY = "chat_assistant.brief.";
const COUNT_EVERY = 180000;
const HINT_DELAY = 700;
const GROUP_SHOWN = 3;
const INDIAN = ["ta", "hi", "te", "kn", "ml", "mr", "bn", "gu", "ur", "en"];
const SETUP = [
	{ route: "ai-settings", label: "Settings", icon: "gear" }, { route: "ai-document", label: "Documents", icon: "doc" },
	{ route: "ai-question", label: "Question log", icon: "rows" }, { route: "ai-memory", label: "Memory", icon: "spark" },
	{ route: "query-report/AI Usage", label: "Usage", icon: "chart" },
];
const PATHS = {
	rows: "M4 6h16 M4 12h16 M4 18h16",
	reset: "M4 4v6h6 M20 12a8 8 0 1 1-2.3-5.7L20 9",
	close: "m6 6 12 12 M6 18 18 6",
	up: "M7 11v9H4v-9z M7 11l4-7a2 2 0 0 1 2 2v4h5a2 2 0 0 1 2 2.3l-1.2 6A2 2 0 0 1 16.8 20H7",
	down: "M17 13V4h3v9z M17 13l-4 7a2 2 0 0 1-2-2v-4H6a2 2 0 0 1-2-2.3l1.2-6A2 2 0 0 1 7.2 4H17",
	info: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z M12 11v5 M12 8h.01",
	download: "M12 4v11 M7 11l5 5 5-5 M5 20h14",
	open: "M14 4h6v6 M20 4l-9 9 M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
	clip: "M20 11.5 12.4 19a5 5 0 0 1-7.1-7.1l8-8a3.4 3.4 0 0 1 4.8 4.8l-8 8a1.7 1.7 0 0 1-2.4-2.4l7.3-7.3",
	file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M9 13h6 M9 17h6",
	speaker: "M4 9h4l5-4v14l-5-4H4z M16 9a3 3 0 0 1 0 6 M18.5 6.5a7 7 0 0 1 0 11",
	mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z M5 11a7 7 0 0 0 14 0 M12 18v3",
	expand: "M14 4h6v6 M20 4l-7 7 M10 20H4v-6 M4 20l7-7",
	shrink: "M4 14h6v6 M10 14l-7 7 M20 10h-6V4 M14 10l7-7",
	plus: "M12 5v14 M5 12h14",
	chev: "M6 9l6 6 6-6",
	search: "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14z M20 20l-4-4",
	spark: "M12 3v4 M12 17v4 M3 12h4 M17 12h4 M6 6l2.5 2.5 M15.5 15.5 18 18 M6 18l2.5-2.5 M15.5 8.5 18 6",
	gear: "M12 9a3 3 0 1 0 0 6a3 3 0 0 0 0-6z M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.4.9a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-.9-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.4-.9a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4.9 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z",
	globe: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z M3 12h18 M12 3c2.5 2.5 3.8 5.5 3.8 9s-1.3 6.5-3.8 9c-2.5-2.5-3.8-5.5-3.8-9S9.5 5.5 12 3z",
	shield: "M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6z M9 12l2 2 4-4",
	bolt: "M13 3L5 13h6l-1 8 8-10h-6z",
	tool: "M14.7 6.3a4 4 0 0 0-5.4 5.4L4 17l3 3 5.3-5.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.5-.5-.5-2.5z",
	note: "M6 3h9l4 4v14H6z M14 3v5h5 M9 13h7 M9 17h5",
	doc: "M7 3h7l5 5v13H7z M13 3v6h6",
	sidebar: "M4 5h16v14H4z M9 5v14",
	pen: "M4 20h4L19 9l-4-4L4 16z M14 6l4 4",
	dots: "M6 12h.01 M12 12h.01 M18 12h.01",
	pin: "M9 4h6l-1 6 3 3H7l3-3z M12 13v7",
	trash: "M4 7h16 M10 11v6 M14 11v6 M6 7l1 13h10l1-13 M9 7V4h6v3",
	copy: "M9 9h11v11H9z M5 15H4V4h11v1",
	check: "M5 12l5 5L20 7",
	arrowup: "M12 19V5 M6 11l6-6 6 6",
	arrowdown: "M12 5v14 M6 13l6 6 6-6",
	square: "M7 7h10v10H7z",
	chart: "M4 20h16 M7 16v-5 M12 16V7 M17 16v-8",
	alert: "M12 3l9.5 17h-19z M12 10v4 M12 17h.01",
	bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z M10 20a2 2 0 0 0 4 0",
	clock: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z M12 7v5l3 2",
	eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 0 6a3 3 0 0 0 0-6z",
	users: "M9 11a3.5 3.5 0 1 0 0-7a3.5 3.5 0 0 0 0 7z M2.5 20a6.5 6.5 0 0 1 13 0 M16 4.5a3.5 3.5 0 0 1 0 6.5 M18 14a6 6 0 0 1 3.5 6",
};

function savedLang(key = LANG_KEY) {
	try { return localStorage.getItem(key + frappe.session.user) || ""; } catch (error) { return ""; }
}

const HEALTH_KEY = "chat_assistant.health.";

function savedDismissed() {
	try { return JSON.parse(sessionStorage.getItem(HEALTH_KEY + frappe.session.user) || "[]"); } catch (error) { return []; }
}

function savedSide() {
	const plain = { slim: false, closed: { manage: true } };
	try { return Object.assign(plain, JSON.parse(localStorage.getItem(SIDE_KEY + frappe.session.user) || "{}")); } catch (error) { return plain; }
}

const NvIcon = {
	props: { name: { type: String, required: true }, size: { type: Number, default: 16 } },
	render() {
		const fill = this.name === "square" || this.name === "dots";
		return h("svg", { width: this.size, height: this.size, viewBox: "0 0 24 24", fill: fill ? "currentColor" : "none", stroke: "currentColor", "stroke-width": this.name === "dots" ? 3 : 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" },
			[h("path", { d: PATHS[this.name] || PATHS.info })]);
	},
};

// The assistant's face: the picture from AI Settings cropped to a circle, or a sparkle icon when none is set.
const SPARKLE = "M12 2.5l1.9 5.6 5.6 1.9-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.9z M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z";
const NvFace = {
	props: { avatar: { type: String, default: null }, size: { type: String, default: "" } },
	render() {
		const inner = this.avatar
			? h("img", { src: this.avatar, alt: "" })
			: h("svg", { viewBox: "0 0 24 24", fill: "currentColor", "aria-hidden": "true" }, [h("path", { d: SPARKLE })]);
		return h("span", { class: ["nv-face", this.size] }, [inner]);
	},
};

function escapeHtml(text) {
	return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function inline(text) {
	return escapeHtml(text)
		.replace(/`([^`]+)`/g, "<code>$1</code>")
		.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
		.replace(REF, (match, target, title) => `<button type="button" class="nv-ref" data-target="${escapeHtml(target.trim())}">${escapeHtml(title.trim() || target.trim())}</button>`);
}

function plain(text) {
	return String(text || "").replace(REF, (match, target, title) => title.trim() || target.trim()).replace(/\*\*([^*]+)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");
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

function dayStart(offset) {
	const day = new Date();
	day.setHours(0, 0, 0, 0);
	day.setDate(day.getDate() - offset);
	return day.getTime();
}

export default {
	components: { NvIcon, NvFace },
	props: { route: { type: String, default: "" }, page: { type: Boolean, default: false } },
	data() {
		return {
			open: false, messages: [], draft: "", pending: false, step: "", partial: "", speaking: -1, voiceAsked: false, files: [], uploading: false, dropping: false, MAX_FILES, ACCEPT, waiting: null, suggest: [], starters: [], profiles: [], profile: null, smart: false, canLog: false, hidden: [],
			languages: [], lang: savedLang(), lang2: savedLang(LANG2_KEY), assistantName: frappe.boot.ai_assistant_name || __("AI Assistant"), avatar: frappe.boot.ai_assistant_avatar || null,
			isAdmin: frappe.user.has_role("System Manager"), full: false, focused: false, live: true, listening: false, speech: null, at: -1, kept: "",
			current: null, title: "", chats: [], filter: "", menuFor: null, renaming: null, editing: null, editText: "", atBottom: true, stopToken: 0,
			readOnly: false, sharedBy: "", health: [], dismissed: savedDismissed(), about: null, side: savedSide(), manage: null, manageTab: "tools", showBuiltin: false, setup: SETUP, saving: false, dirty: false,
			insights: [], approvals: [], insightNew: 0,
			scenarioKnobs: [{ key: "price", label: __("Selling price"), min: -30, max: 50 }, { key: "cost", label: __("Cost"), min: -30, max: 50 }, { key: "volume", label: __("Quantity sold"), min: -50, max: 50 }], forYouOpen: true, expanded: {}, brief: null, briefHidden: "", hints: [], hintKey: "", hintPeek: true,
		};
	},
	computed: {
		visible() { return this.page || (this.route !== PAGE_ROUTE && !this.hidden.includes(this.route)); },
		canSpeak() { return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition); },
		canRead() { return Boolean(window.speechSynthesis && window.SpeechSynthesisUtterance); },
		canFull() { return Boolean(document.fullscreenEnabled); },
		fullName() { return frappe.session.user_fullname || frappe.session.user; },
		initials() { return (this.fullName || "?").split(/\s+/).filter(Boolean).slice(0, 2).map(word => word[0].toUpperCase()).join(""); },
		chatTitle() { return this.title || __("New chat"); },
		hello() {
			const name = (frappe.session.user_fullname || "").split(" ")[0];
			return name ? __("Hi {0}! Ask about anything in ERPNext you are allowed to see.", [name]) : __("Ask about anything in ERPNext you are allowed to see.");
		},
		healthShown() {
			// The page shows every problem; the small dock only those that stop answers.
			return this.health.filter(row => !this.dismissed.includes(row.key) && (this.page || row.level === "error"));
		},
		greeting() {
			const hour = new Date().getHours();
			const name = (frappe.session.user_fullname || "").split(" ")[0];
			const part = hour < 12 ? __("Good morning") : hour < 17 ? __("Good afternoon") : __("Good evening");
			return name ? `${part}, ${name}.` : `${part}.`;
		},
		briefLine() {
			const parts = [...((this.brief && this.brief.summary) || [])];
			if (this.insights.length) parts.push(this.insights.length === 1 ? __("1 thing to look at") : __("{0} things to look at", [this.insights.length]));
			return parts.join(" · ") || __("Nothing urgent today.");
		},
		briefShown() {
			return Boolean(this.brief && (!this.brief.empty || this.insights.length) && this.briefHidden !== this.brief.date);
		},
		insightGroups() {
			// Alerts grouped by the watch that found them, so one busy watch does not bury the rest.
			const groups = [];
			for (const item of this.insights) {
				const key = item.watch || item.name;
				let group = groups.find(row => row.key === key);
				if (!group) {
					group = { key, label: item.watch_title || "", rows: [] };
					groups.push(group);
				}
				group.rows.push(item);
			}
			return groups.map(group => ({ ...group, shown: this.expanded[group.key] ? group.rows : group.rows.slice(0, GROUP_SHOWN) }));
		},
		aboutHints() {
			return this.about && this.hintKey === `${this.about.doctype}/${this.about.name}` ? this.hints : [];
		},
		aboutAsks() {
			return [__("Summarise this"), __("What is pending or overdue here?"), __("What was made from this?"), __("Who changed this recently?")];
		},
		lastBot() {
			for (let i = this.messages.length - 1; i >= 0; i--) if (this.messages[i].role === "bot") return i;
			return -1;
		},
		chatGroups() {
			const words = this.filter.trim().toLowerCase();
			const rows = words ? this.chats.filter(row => String(row.title || "").toLowerCase().includes(words)) : this.chats;
			const blocks = [[__("Pinned"), null], [__("Shared with me"), null], [__("Today"), dayStart(0)], [__("Yesterday"), dayStart(1)], [__("Previous 7 days"), dayStart(7)], [__("Previous 30 days"), dayStart(30)], [__("Older"), -Infinity]];
			const out = blocks.map(([label]) => ({ label, rows: [] }));
			for (const row of rows) {
				if (row.pinned) { out[0].rows.push(row); continue; }
				if (row.shared) { out[1].rows.push(row); continue; }
				const at = row.last_activity ? new Date(String(row.last_activity).replace(" ", "T")).getTime() : 0;
				out[blocks.findIndex(([, from], index) => index > 1 && at >= from)].rows.push(row);
			}
			return out.filter(block => block.rows.length);
		},
		manageKind() {
			const kinds = (this.manage && this.manage.kinds) || [];
			return kinds.find(kind => kind.key === this.manageTab) || kinds[0] || { key: "", items: [] };
		},
		manageItems() {
			const words = this.filter.trim().toLowerCase();
			const items = this.manageKind.items || [];
			return words ? items.filter(row => `${row.title} ${row.sub}`.toLowerCase().includes(words)) : items;
		},
		builtinShown() {
			const words = this.filter.trim().toLowerCase();
			const rows = (this.manage && this.manage.builtin) || [];
			return words ? rows.filter(row => `${row.label} ${row.about}`.toLowerCase().includes(words)) : rows;
		},
	},
	watch: {
		lang(now) {
			try { localStorage.setItem(LANG_KEY + frappe.session.user, now || ""); } catch (error) {}
			if (now && now === this.lang2) this.lang2 = "";
			window.dispatchEvent(new CustomEvent("chat_assistant:lang", { detail: now || "" }));
		},
		lang2(now) {
			try { localStorage.setItem(LANG2_KEY + frappe.session.user, now || ""); } catch (error) {}
			window.dispatchEvent(new CustomEvent("chat_assistant:lang2", { detail: now || "" }));
		},
		visible(now) {
			// The page and the dock share one conversation: whichever is showing owns it and finishes a question still running.
			this.live = now;
			if (!now) {
				this.close();
				return;
			}
			this.restore();
			if (this.waiting && !this.pending) this.resume();
		},
	},
	mounted() {
		// Some browsers fill the voice list a moment after it is first asked for.
		if (this.canRead) window.speechSynthesis.getVoices();
		this._uid = Math.random().toString(36).slice(2);
		window.addEventListener("chat_assistant:saved", this.synced);
		window.addEventListener("chat_assistant:lang", this.langChanged);
		window.addEventListener("chat_assistant:lang2", this.lang2Changed);
		document.addEventListener("fullscreenchange", this.fullChanged);
		this.restore();
		if (this.waiting && this.visible) this.resume();
		this.loadHealth();
		try { this.briefHidden = localStorage.getItem(BRIEF_KEY + frappe.session.user) || ""; } catch (error) {}
		this.loadCount();
		this._countTimer = setInterval(() => (this.open || this.page ? this.loadInsights() : this.loadCount()), COUNT_EVERY);
		if (frappe.realtime && frappe.realtime.on) frappe.realtime.on("chat_assistant_insights", this.insightsArrived);
		if (!this.page && frappe.router && frappe.router.on) {
			frappe.router.on("change", this.routeChanged);
			this.routeChanged();
		}
		if (this.page) this.loadInsights(true);
		if (this.page) {
			this.loadChats();
			this.loadManage();
			this.$nextTick(() => { this.scroll(true); this.$refs.input && this.$refs.input.focus(); });
		}
		frappe.xcall("chat_assistant.api.chat.starters").then(data => this.applyStarters(data)).catch(() => {});
	},
	beforeUnmount() {
		this.live = false;
		clearInterval(this._countTimer);
		clearTimeout(this._hintTimer);
		if (frappe.realtime && frappe.realtime.off) frappe.realtime.off("chat_assistant_insights", this.insightsArrived);
		if (!this.page && frappe.router && frappe.router.off) frappe.router.off("change", this.routeChanged);
		this.stopReading();
		window.removeEventListener("chat_assistant:saved", this.synced);
		window.removeEventListener("chat_assistant:lang", this.langChanged);
		window.removeEventListener("chat_assistant:lang2", this.lang2Changed);
		document.removeEventListener("fullscreenchange", this.fullChanged);
		if (this.full && document.exitFullscreen) document.exitFullscreen().catch(() => {});
		if (this.saveTimer) { clearTimeout(this.saveTimer); this.persist(); }
	},
	methods: {
		__(text, args) { return __(text, args); },
		key() { return KEY + frappe.session.user; },
		applyStarters(data) {
			this.smart = Boolean(data && data.smart);
			this.canLog = Boolean(data && data.log);
			this.hidden = (data && data.hidden) || [];
			this.languages = (data && data.languages) || [];
			if (data && data.name) this.assistantName = data.name;
			if (data) this.avatar = data.avatar || null;
			if (this.lang && !this.languages.some(item => item.code === this.lang)) this.lang = "";
			this.starters = ((data && data.suggest) || []).map(text => __(text));
			this.profiles = (data && data.profiles) || [];
			this.profile = (data && data.profile) || null;
		},
		// A profile changes the tools, notes and starters of the next questions; the chat itself stays.
		setProfile(name) {
			frappe.xcall("chat_assistant.api.chat.set_profile", { name }).then(data => this.applyStarters(data)).catch(() => {});
		},

		// Live state shared by the page and the dock (this browser tab only).
		restore() {
			try {
				const saved = JSON.parse(sessionStorage.getItem(this.key()) || "null");
				if (saved && Array.isArray(saved.messages)) {
					this.messages = saved.messages.slice(-KEEP).map(row => ({ ...row, typing: false, copied: false }));
					this.suggest = saved.suggest || [];
					this.waiting = saved.waiting || null;
					this.current = saved.current || null;
					this.title = saved.title || "";
					this.readOnly = Boolean(saved.readOnly);
					this.sharedBy = saved.sharedBy || "";
				}
			} catch (error) {}
		},
		save() {
			try {
				sessionStorage.setItem(this.key(), JSON.stringify({ messages: this.messages.slice(-KEEP), suggest: this.suggest, waiting: this.waiting, current: this.current, title: this.title, readOnly: this.readOnly, sharedBy: this.sharedBy }));
			} catch (error) {}
			window.dispatchEvent(new CustomEvent("chat_assistant:saved", { detail: this._uid }));
		},
		synced(event) {
			if (event.detail === this._uid || this.pending) return;
			const before = this.current;
			this.restore();
			if (this.page && before !== this.current) this.loadChats();
			this.$nextTick(() => this.scroll());
		},
		langChanged(event) {
			if (this.lang !== event.detail) this.lang = event.detail;
		},
		lang2Changed(event) {
			if (this.lang2 !== event.detail) this.lang2 = event.detail;
		},

		// Conversations kept in ERPNext.
		persistSoon() {
			clearTimeout(this.saveTimer);
			this.saveTimer = setTimeout(() => { this.saveTimer = null; this.persist(); }, SAVE_DELAY);
		},
		async persist() {
			if (!this.messages.length || this.readOnly) return;
			if (this.saving) { this.dirty = true; return; }
			this.saving = true;
			const fresh = !this.current;
			try {
				const out = await frappe.xcall("chat_assistant.api.conversation.save", { name: this.current, messages: JSON.stringify(this.messages.map(({ typing, reveal, copied, ...row }) => row)) });
				if (out && out.name) {
					this.current = out.name;
					if (out.title) this.title = out.title;
					this.save();
					if (fresh || this.page) this.loadChats();
				}
			} catch (error) {
				// A chat that was deleted elsewhere is saved again as a new one.
				if (this.current && /no longer exists/.test(serverMessage(error))) { this.current = null; this.dirty = true; }
			} finally {
				this.saving = false;
				if (this.dirty) { this.dirty = false; this.persist(); }
			}
		},
		loadChats() {
			if (!this.page) return;
			frappe.xcall("chat_assistant.api.conversation.chats").then(rows => { this.chats = rows || []; }).catch(() => {});
		},
		async openChat(name) {
			if (this.pending || name === this.current) return;
			try {
				const data = await frappe.xcall("chat_assistant.api.conversation.get", { name });
				this.stopReading();
				this.messages = (data.messages || []).map(row => ({ ...row, typing: false, copied: false }));
				this.current = data.name;
				this.title = data.title;
				this.readOnly = Boolean(data.read_only);
				this.sharedBy = data.shared_by || "";
				const lastAsked = [...this.messages].reverse().find(row => row.role === "user");
				this.files = !this.readOnly && lastAsked && lastAsked.files ? lastAsked.files.map(file => ({ ...file })) : [];
				this.suggest = [];
				this.editing = null;
				this.save();
				this.$nextTick(() => { this.scroll(true); this.$refs.input && this.$refs.input.focus(); });
			} catch (error) {
				this.loadChats();
			}
		},
		newChat() {
			if (this.pending) return;
			if (this.saveTimer) { clearTimeout(this.saveTimer); this.saveTimer = null; this.persist(); }
			this.stopReading();
			this.messages = [];
			this.forYouOpen = true;
			this._forYouTouched = false;
			this.files = [];
			this.current = null;
			this.title = "";
			this.suggest = [];
			this.editing = null;
			this.about = null;
			this.readOnly = false;
			this.sharedBy = "";
			this.save();
			this.$nextTick(() => this.$refs.input && this.$refs.input.focus());
		},
		pinAnswer(row, index) {
			// Pin a table answer to the private AI Pins workspace; it reruns, as the viewer, whenever the workspace opens.
			const asked = this.questionBefore(index);
			const table = row.table || {};
			const kinds = ["Table"];
			if (table.chart || (table.columns || []).length >= 2) kinds.push("Chart");
			if ((table.rows || []).length === 1) kinds.unshift("Number");
			const dialog = new frappe.ui.Dialog({
				title: __("Pin to my workspace"),
				fields: [
					{ fieldname: "title", fieldtype: "Data", label: __("Title"), reqd: 1, default: asked !== null ? this.messages[asked].text.slice(0, 80) : "" },
					{ fieldname: "show_as", fieldtype: "Select", label: __("Show As"), options: kinds.join("\n"), default: table.chart ? "Chart" : kinds[0] },
					{ fieldname: "hint", fieldtype: "HTML", options: `<p class="text-muted small">${__("It is worked out again from live data each time you open the AI Pins workspace.")}</p>` },
				],
				primary_action_label: __("Pin"),
				primary_action: values => {
					dialog.disable_primary_action();
					frappe.xcall("chat_assistant.api.pin.create", { log: row.log, title: values.title, show_as: values.show_as, chart: table.chart ? JSON.stringify(table.chart) : null }).then(out => {
						dialog.hide();
						frappe.show_alert({ message: __("Pinned. {0}", [`<a href="/app/${out.route}">${__("Open AI Pins")}</a>`]), indicator: "green" }, 8);
						if (this.page) this.loadManage();
					}).catch(() => dialog.enable_primary_action());
				},
			});
			dialog.show();
		},
		share(row) {
			this.menuFor = null;
			shareChat(row.name, row.title);
		},
		pdf(name) {
			this.menuFor = null;
			window.open(`/api/method/chat_assistant.api.conversation.export_pdf?name=${encodeURIComponent(name)}`, "_blank", "noopener");
		},
		continueCopy() {
			// Someone else's chat becomes a new chat of your own: answers stay, but their ratings and open confirm cards do not carry over.
			this.messages = this.messages.map(({ log, rating, ...row }) => (row.action && row.action.state === "open" ? { ...row, action: { ...row.action, state: "declined" } } : row));
			this.current = null;
			this.title = "";
			this.readOnly = false;
			this.sharedBy = "";
			this.save();
			this.persist();
			this.$nextTick(() => this.$refs.input && this.$refs.input.focus());
		},
		startRename(row) {
			this.menuFor = null;
			this.renaming = { name: row.name, title: row.title };
		},
		async saveRename() {
			const job = this.renaming;
			this.renaming = null;
			if (!job || !job.title.trim()) return;
			try {
				const out = await frappe.xcall("chat_assistant.api.conversation.rename", { name: job.name, title: job.title.trim() });
				const row = this.chats.find(item => item.name === job.name);
				if (row) row.title = out.title;
				if (job.name === this.current) { this.title = out.title; this.save(); }
			} catch (error) {}
		},
		async pinChat(row) {
			this.menuFor = null;
			try {
				await frappe.xcall("chat_assistant.api.conversation.pin", { name: row.name, pinned: row.pinned ? 0 : 1 });
				this.loadChats();
			} catch (error) {}
		},
		deleteChat(row) {
			this.menuFor = null;
			frappe.confirm(__("Delete the chat {0}?", [`<b>${escapeHtml(row.title)}</b>`]), async () => {
				try {
					await frappe.xcall("chat_assistant.api.conversation.delete", { name: row.name });
					if (row.name === this.current) { this.current = null; this.newChat(); }
					this.loadChats();
				} catch (error) {}
			});
		},

		// Manage panel.
		loadManage() {
			frappe.xcall("chat_assistant.api.manage.overview").then(data => { this.manage = data; }).catch(() => {});
		},
		create(key) {
			const make = CREATE[key];
			if (make) make(() => this.loadManage(), Boolean(this.manage && this.manage.can_share_notes));
		},
		openThing(row) {
			frappe.set_route("Form", this.manageKind.doctype, row.name);
		},
		async toggleThing(row, event) {
			const wanted = event.target.checked;
			row.busy = true;
			try {
				const out = await frappe.xcall("chat_assistant.api.manage.toggle", { kind: this.manageKind.key, name: row.name, enabled: wanted ? 1 : 0 });
				row.enabled = out.enabled;
			} catch (error) {
				event.target.checked = Boolean(row.enabled);
			} finally {
				row.busy = false;
			}
		},

		// Sidebar and window.
		keepSide() {
			try { localStorage.setItem(SIDE_KEY + frappe.session.user, JSON.stringify(this.side)); } catch (error) {}
		},
		toggleSlim() {
			this.side.slim = !this.side.slim;
			this.keepSide();
		},
		toggleGroup(name) {
			this.side.closed = { ...this.side.closed, [name]: !this.side.closed[name] };
			this.keepSide();
		},
		openGroup(name) {
			this.side.slim = false;
			this.side.closed = { ...this.side.closed, [name]: false };
			this.keepSide();
		},
		openSearch() {
			this.side.slim = false;
			this.keepSide();
			this.$nextTick(() => this.$refs.search && this.$refs.search.focus());
		},
		toggleFull() {
			if (document.fullscreenElement) {
				document.exitFullscreen().catch(() => {});
			} else if (this.$refs.panel && this.$refs.panel.requestFullscreen) {
				this.$refs.panel.requestFullscreen().catch(() => {});
			}
		},
		fullChanged() {
			this.full = Boolean(document.fullscreenElement) && document.fullscreenElement === this.$refs.panel;
		},
		goRoute(route) {
			frappe.set_route(route);
		},
		show() {
			this.open = true;
			this.loadInsights(true);
			this.$nextTick(() => {
				this.scroll(true);
				if (this.$refs.input) this.$refs.input.focus();
			});
		},
		// Proactive alerts: the For you list, the button's badge, the morning briefing and hints about the record on screen.
		loadCount() {
			frappe.xcall("chat_assistant.api.insights.count").then(data => { this.insightNew = (data && data.new) || 0; }).catch(() => {});
		},
		loadApprovals() {
			frappe.xcall("chat_assistant.api.approvals.mine").then(rows => { this.approvals = (rows || []).map(row => ({ ...row, busy: false })); }).catch(() => {});
		},
		approvalLine(item) {
			const rows = (item.rows || []).slice(0, 2).map(row => `${row.label}: ${row.old ? row.old + " → " : ""}${row.value}`);
			return [...rows, __("expires {0}", [item.expires])].join(" · ");
		},
		// The full card in the chat, with the usual Confirm and Cancel.
		inspectApproval(item) {
			this.messages.push({ role: "bot", text: __("This change was proposed {0} and is waiting for you.", [item.proposed]), at: Date.now(),
				action: { id: item.id, title: item.title, rows: item.rows, tables: item.tables, note: item.note, state: "open" } });
			this.forYouOpen = false;
			this.save();
			this.$nextTick(() => this.scroll(true));
		},
		async decideApproval(item, yes) {
			item.busy = true;
			try {
				const data = await frappe.xcall(yes ? "chat_assistant.api.chat.confirm" : "chat_assistant.api.chat.decline", { ticket: item.id });
				frappe.show_alert({ message: escapeHtml(plain(data.answer)), indicator: data.failed ? "red" : yes ? "green" : "gray" });
			} catch (error) {
				frappe.show_alert({ message: serverMessage(error) || __("That did not work. Try again."), indicator: "red" });
			} finally {
				this.loadApprovals();
			}
		},
		loadInsights(withBrief) {
			this.loadApprovals();
			frappe.xcall("chat_assistant.api.insights.mine").then(rows => {
				this.insights = (rows || []).map(row => ({ ...row, busy: false }));
				this.insightNew = this.insights.filter(row => row.status === "New").length;
				// Open by itself only on an empty chat; mid-conversation, new alerts just update the bar's count.
				if (!this.messages.length && !this.pending) this.forYouOpen = true;
				else if (!this._forYouTouched) this.forYouOpen = false;
				this.markSeen();
			}).catch(() => {});
			const today = frappe.datetime.get_today();
			if (withBrief && this.briefHidden !== today && (!this.brief || this.brief.date !== today)) {
				frappe.xcall("chat_assistant.api.insights.briefing").then(data => { this.brief = data || null; }).catch(() => {});
			}
		},
		markSeen() {
			const fresh = this.insights.filter(row => row.status === "New").map(row => row.name);
			if (!fresh.length || !(this.open || this.page) || !this.forYouOpen) return;
			// Shown for a moment before it counts as seen, so a quick open and close keeps the badge.
			clearTimeout(this._seenTimer);
			this._seenTimer = setTimeout(() => {
				frappe.xcall("chat_assistant.api.insights.seen", { names: JSON.stringify(fresh) }).then(data => { this.insightNew = (data && data.new) || 0; }).catch(() => {});
			}, 2500);
		},
		insightsArrived() {
			if (this.open || this.page) this.loadInsights();
			else this.loadCount();
		},
		toggleForYou() {
			this.forYouOpen = !this.forYouOpen;
			this._forYouTouched = true;
			if (this.forYouOpen) this.markSeen();
		},
		hideBrief() {
			this.briefHidden = this.brief ? this.brief.date : "";
			try { localStorage.setItem(BRIEF_KEY + frappe.session.user, this.briefHidden); } catch (error) {}
		},
		dropInsight(item) {
			this.insights = this.insights.filter(row => row.name !== item.name);
			this.insightNew = this.insights.filter(row => row.status === "New").length;
		},
		async closeInsight(item, method, args) {
			item.busy = true;
			try {
				await frappe.xcall(`chat_assistant.api.insights.${method}`, { name: item.name, ...(args || {}) });
				this.dropInsight(item);
			} catch (error) {
				item.busy = false;
				frappe.show_alert({ message: serverMessage(error) || __("That did not work. Try again."), indicator: "red" });
			}
		},
		snoozeInsight(item) { this.closeInsight(item, "snooze", { hours: 24 }); },
		dismissInsight(item) { this.closeInsight(item, "dismiss"); },
		openInsight(item) {
			frappe.set_route("Form", item.reference_doctype, item.reference_name);
		},
		askInsight(item) {
			if (item.reference_doctype && item.reference_name) this.about = { doctype: item.reference_doctype, name: item.reference_name, title: item.reference_name };
			this.forYouOpen = false;
			this.send(item.ask);
		},
		async actInsight(item) {
			item.busy = true;
			try {
				const data = await frappe.xcall("chat_assistant.api.insights.act", { name: item.name });
				this.messages.push({ role: "bot", text: data.answer, action: data.action || null, insight: data.action ? item.name : null, at: Date.now(), error: Boolean(data.failed) });
				this.forYouOpen = false;
				this.save();
				this.$nextTick(() => this.scroll(true));
			} catch (error) {
				frappe.show_alert({ message: serverMessage(error) || __("That cannot be done from here."), indicator: "red" });
			} finally {
				item.busy = false;
			}
		},
		routeChanged() {
			const route = frappe.get_route() || [];
			const record = route[0] === "Form" && route[1] && route[2] && !String(route[2]).startsWith("new-") ? `${route[1]}/${route[2]}` : "";
			if (record === this.hintKey) return;
			this.hintKey = record;
			this.hints = [];
			this.hintPeek = true;
			clearTimeout(this._hintTimer);
			if (!record) return;
			this._hintTimer = setTimeout(() => {
				frappe.xcall("chat_assistant.api.insights.hints", { doctype: route[1], name: route[2] }).then(rows => {
					if (this.hintKey === record) this.hints = rows || [];
				}).catch(() => {});
			}, HINT_DELAY);
		},
		openHint(hint) {
			const [doctype, ...rest] = this.hintKey.split("/");
			const name = rest.join("/");
			this.openFor(doctype, name, name);
			if (hint && hint.ask) this.$nextTick(() => { this.draft = hint.ask; this.grow && this.grow(); });
		},
		loadHealth() {
			frappe.xcall("chat_assistant.api.health.status").then(data => { this.health = (data && data.items) || []; }).catch(() => {});
		},
		dismiss(key) {
			this.dismissed = [...this.dismissed, key];
			try { sessionStorage.setItem(HEALTH_KEY + frappe.session.user, JSON.stringify(this.dismissed)); } catch (error) {}
		},
		openFor(doctype, name, title) {
			// Opened from a form's Ask AI button: start a fresh chat about that record unless this chat is already about it.
			const same = this.about && this.about.doctype === doctype && this.about.name === name;
			if (!same && this.messages.length && !this.pending) this.newChat();
			this.about = { doctype, name, title: title && title !== name ? `${name} · ${title}` : name };
			this.show();
		},
		expand() {
			this.close();
			frappe.set_route(PAGE_ROUTE);
		},
		close() {
			this.open = false;
			if (this.speech) this.speech.stop();
		},

		// Composer.
		typed() {
			this.at = -1;
			this.voiceAsked = false;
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
			box.style.height = Math.min(box.scrollHeight, 220) + "px";
		},
		onScroll() {
			const log = this.$refs.log;
			if (log) this.atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
		},
		scroll(force) {
			const log = this.$refs.log;
			if (!log || (!force && !this.atBottom)) return;
			log.scrollTop = log.scrollHeight;
			this.atBottom = true;
		},

		// Messages.
		render(text) {
			let html = "", list = null;
			const close = () => { if (list) { html += `</${list}>`; list = null; } };
			for (const raw of String(text || "").split("\n")) {
				const line = raw.trim();
				const bullet = /^[-•*] /.test(line);
				const numbered = /^\d+[.)] /.test(line);
				const kind = bullet ? "ul" : numbered ? "ol" : null;
				if (list && list !== kind) close();
				if (!line) continue;
				const split = TWO_PARTS.exec(line);
				if (split) { close(); html += `<div class="nv-langsplit" role="separator"><span>${frappe.utils.escape_html(this.langLabel(split[1]))}</span></div>`; continue; }
				const heading = /^#{1,4} /.exec(line);
				if (heading) { html += `<h4>${inline(line.slice(heading[0].length))}</h4>`; continue; }
				if (kind) {
					if (!list) { html += `<${kind}>`; list = kind; }
					html += `<li>${inline(line.replace(/^([-•*]|\d+[.)]) /, ""))}</li>`;
				} else {
					html += `<p>${inline(line)}</p>`;
				}
			}
			close();
			return html;
		},
		onLogClick(event) {
			const ref = event.target.closest && event.target.closest(".nv-ref");
			if (!ref || !ref.dataset.target) return;
			const value = ref.dataset.target;
			const cut = value.indexOf("/");
			if (cut > 0) frappe.set_route("Form", value.slice(0, cut), value.slice(cut + 1));
		},
		questionBefore(index) {
			for (let i = index - 1; i >= 0; i--) if (this.messages[i].role === "user") return i;
			return null;
		},
		async copy(row) {
			try {
				await navigator.clipboard.writeText(plain(row.text));
				row.copied = true;
				setTimeout(() => { row.copied = false; }, 1500);
			} catch (error) {}
		},
		startEdit(index) {
			this.editing = index;
			this.editText = this.messages[index].text;
		},
		resendEdit(index) {
			const text = this.editText.trim();
			if (!text || this.pending) return;
			this.editing = null;
			if (this.messages[index] && this.messages[index].files) this.files = this.messages[index].files.map(file => ({ ...file }));
			this.messages = this.messages.slice(0, index);
			this.ask(text);
		},
		retry(index) {
			const asked = this.questionBefore(index);
			if (asked === null || this.pending) return;
			const text = this.messages[asked].text;
			if (this.messages[asked].files) this.files = this.messages[asked].files.map(file => ({ ...file }));
			this.messages = this.messages.slice(0, asked);
			this.ask(text);
		},
		async rate(row, rating) {
			const next = row.rating === rating ? "" : rating;
			try {
				await frappe.xcall("chat_assistant.api.chat.rate", { name: row.log, rating: next });
				row.rating = next;
				this.save();
				this.persistSoon();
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
			window.open(`/api/method/chat_assistant.api.chat.export?log=${encodeURIComponent(log)}&format=${format}`, "_blank", "noopener");
		},
		clock(at) {
			try { return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch (error) { return ""; }
		},
		openLog(name) {
			window.open(typeof name === "string" ? `/app/ai-question/${encodeURIComponent(name)}` : "/app/ai-question", "_blank", "noopener");
		},
		listen() {
			if (this.listening) {
				if (this.speech) this.speech.stop();
				return;
			}
			const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
			const speech = new Speech();
			const start = this.draft ? this.draft.replace(/\s*$/, " ") : "";
			speech.lang = this.lang ? (INDIAN.includes(this.lang) ? `${this.lang}-IN` : this.lang) : (navigator.language || "en-IN");
			speech.interimResults = true;
			speech.continuous = false;
			speech.onresult = event => {
				this.draft = start + Array.from(event.results).map(result => result[0].transcript).join("");
				this.voiceAsked = true;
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
				const data = await frappe.xcall(yes ? "chat_assistant.api.chat.confirm" : "chat_assistant.api.chat.decline", { ticket: row.action.id });
				row.action.state = data.failed ? "failed" : yes ? "done" : "declined";
				if (row.insight && yes && !data.failed) frappe.xcall("chat_assistant.api.insights.done", { name: row.insight }).then(() => this.loadInsights()).catch(() => {});
				this.messages.push({ role: "bot", text: data.answer, at: Date.now(), error: Boolean(data.failed) });
			} catch (error) {
				row.action.state = "failed";
				this.messages.push({ role: "bot", text: serverMessage(error) || __("That could not be saved."), at: Date.now(), error: true });
			} finally {
				row.action.busy = false;
				this.loadApprovals();
				this.save();
				this.persistSoon();
				this.$nextTick(() => this.scroll(true));
			}
		},

		// Asking.
		context() {
			if (this.about) return ["Form", this.about.doctype, this.about.name];
			return this.page ? [] : (frappe.get_route() || []).slice(0, 3);
		},
		// Reading answers aloud with the browser's own voices; nothing is sent anywhere.
		spokenText(text) {
			return String(text || "")
				.replace(/\[\[[^\]|]+\|([^\]]*)\]\]/g, "$1")
				.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
				.replace(/`([^`]*)`/g, "$1")
				.replace(/[*_#>]+/g, "")
				.replace(/^\s*(?:[-•]|\d+[.)])\s+/gm, "")
				.replace(/\n{2,}/g, ".\n")
				.trim();
		},
		speechLang(text) {
			if (this.lang) return INDIAN.includes(this.lang) ? `${this.lang}-IN` : this.lang;
			const scripts = [[/[\u0B80-\u0BFF]/, "ta-IN"], [/[\u0C00-\u0C7F]/, "te-IN"], [/[\u0C80-\u0CFF]/, "kn-IN"], [/[\u0D00-\u0D7F]/, "ml-IN"],
				[/[\u0980-\u09FF]/, "bn-IN"], [/[\u0A80-\u0AFF]/, "gu-IN"], [/[\u0600-\u06FF]/, "ur-IN"], [/[\u0900-\u097F]/, "hi-IN"]];
			const found = scripts.find(([pattern]) => pattern.test(text));
			return found ? found[1] : (navigator.language || "en-IN");
		},
		pickVoice(lang) {
			const voices = window.speechSynthesis.getVoices() || [];
			const base = lang.split("-")[0].toLowerCase();
			return voices.find(voice => voice.lang.toLowerCase() === lang.toLowerCase())
				|| voices.find(voice => voice.lang.toLowerCase().replace("_", "-").startsWith(base + "-") || voice.lang.toLowerCase() === base) || null;
		},
		readAloud(row, index) {
			if (!this.canRead) return;
			if (this.speaking === index) { this.stopReading(); return; }
			this.stopReading();
			// A two-language answer is read part by part, each in its own voice.
			const pieces = [];
			let current = { text: "", code: this.lang };
			for (const raw of String(row.text || "").split("\n")) {
				const split = TWO_PARTS.exec(raw.trim());
				if (split) {
					pieces.push(current);
					const found = this.languages.find(item => item.name.toLowerCase() === split[1].toLowerCase() || item.label.toLowerCase() === split[1].toLowerCase());
					current = { text: "", code: found ? found.code : "" };
				} else {
					current.text += raw + "\n";
				}
			}
			pieces.push(current);
			const queue = [];
			let warned = false;
			for (const piece of pieces) {
				const text = this.spokenText(piece.text);
				if (!text) continue;
				const lang = piece.code ? (INDIAN.includes(piece.code) ? `${piece.code}-IN` : piece.code) : this.speechLang(text);
				const voice = this.pickVoice(lang);
				if (!voice && !warned && (window.speechSynthesis.getVoices() || []).length && !lang.startsWith("en")) {
					warned = true;
					frappe.show_alert({ message: __("This device has no voice for this language, so it may sound wrong. Add one in your system's speech settings."), indicator: "orange" });
				}
				// Long text is spoken a sentence group at a time: some browsers stop a single long utterance partway.
				const parts = text.match(/[^.!?।\n]+[.!?।]*\s*/g) || [text];
				const chunks = [];
				for (const part of parts) {
					if (chunks.length && (chunks[chunks.length - 1] + part).length < 220) chunks[chunks.length - 1] += part;
					else chunks.push(part);
				}
				chunks.forEach(chunk => queue.push({ text: chunk.trim(), lang, voice }));
			}
			if (!queue.length) return;
			const token = (this.readToken = (this.readToken || 0) + 1);
			this.speaking = index;
			queue.forEach((item, n) => {
				const say = new SpeechSynthesisUtterance(item.text);
				say.lang = item.voice ? item.voice.lang : item.lang;
				if (item.voice) say.voice = item.voice;
				say.rate = 1;
				if (n === queue.length - 1) say.onend = () => { if (this.readToken === token) this.speaking = -1; };
				say.onerror = () => { if (this.readToken === token) this.speaking = -1; };
				window.speechSynthesis.speak(say);
			});
		},
		langLabel(name) {
			// The divider names the language in English; show the picker's own name for it.
			const found = this.languages.find(item => item.name.toLowerCase() === String(name).toLowerCase());
			return found ? found.label : name;
		},
		stopReading() {
			this.readToken = (this.readToken || 0) + 1;
			this.speaking = -1;
			if (this.canRead) window.speechSynthesis.cancel();
		},
		// What-if card: the same arithmetic as whatif.outcome on the server.
		scenarioAt(sc, price, cost, volume) {
			const p = price / 100, c = cost / 100, v = volume / 100, base = sc.base || {};
			const revenue = (base.revenue || 0) * (1 + p) * (1 + v), costed = (base.costed || 0) * (1 + p) * (1 + v), spent = (base.cost || 0) * (1 + c) * (1 + v);
			const margin = costed - spent;
			return { revenue, cost: spent, margin, pct: costed ? (margin / costed) * 100 : null };
		},
		scenarioNow(sc) { return this.scenarioAt(sc, 0, 0, 0); },
		scenarioThen(sc) { const ch = sc.changes || {}; return this.scenarioAt(sc, ch.price || 0, ch.cost || 0, ch.volume || 0); },
		scenarioMoney(sc, value) {
			return typeof window.format_currency === "function" ? window.format_currency(value, sc.currency, 0) : Math.round(value).toLocaleString();
		},
		signed(value) {
			const number = Math.round(Number(value || 0) * 100) / 100;
			return (number > 0 ? "+" : "") + number;
		},
		scenarioLines(sc) {
			const now = this.scenarioNow(sc), then = this.scenarioThen(sc);
			const line = (key, label, a, b, good) => {
				const diff = b - a;
				return { key, label, now: this.scenarioMoney(sc, a), then: this.scenarioMoney(sc, b), change: (diff > 0 ? "+" : "") + this.scenarioMoney(sc, diff),
					tone: Math.abs(diff) < 0.5 ? "" : (diff > 0) === good ? "up" : "down" };
			};
			const rows = [line("revenue", __("Revenue"), now.revenue, then.revenue, true), line("cost", __("Cost of goods"), now.cost, then.cost, false), line("margin", __("Margin"), now.margin, then.margin, true)];
			if (now.pct != null && then.pct != null) {
				const diff = then.pct - now.pct;
				rows.push({ key: "pct", label: __("Margin %"), now: now.pct.toFixed(1) + "%", then: then.pct.toFixed(1) + "%", change: this.signed(diff.toFixed(2)) + " " + __("pts"), tone: Math.abs(diff) < 0.01 ? "" : diff > 0 ? "up" : "down" });
			}
			return rows;
		},
		scenarioEven(sc) {
			const base = sc.base || {}, ch = sc.changes || {};
			if (!base.costed) return null;
			const c = (ch.cost || 0) / 100, v = (ch.volume || 0) / 100;
			return ((base.costed - base.cost) / (1 + v) + base.cost * (1 + c)) / base.costed * 100 - 100;
		},
		scenarioItems(sc) {
			const ch = sc.changes || {};
			return (sc.items || []).map(item => {
				const before = this.scenarioAt({ base: item }, 0, 0, 0).margin, after = this.scenarioAt({ base: item }, ch.price || 0, ch.cost || 0, ch.volume || 0).margin, diff = after - before;
				return { ...item, now: this.scenarioMoney(sc, before), change: (diff > 0 ? "+" : "") + this.scenarioMoney(sc, diff), tone: Math.abs(diff) < 0.5 ? "" : diff > 0 ? "up" : "down" };
			});
		},
		scenarioWhen(sc) {
			const day = value => (frappe.datetime && frappe.datetime.str_to_user ? frappe.datetime.str_to_user(value) : value);
			return [typeof sc.scope === "string" ? sc.scope : Object.values(sc.scope || {}).join(", "), `${day(sc.from)} – ${day(sc.to)}`].filter(Boolean).join(" · ");
		},
		setKnob(row, key, value) {
			row.scenario.changes = { ...(row.scenario.changes || {}), [key]: Number(value) };
		},
		money(value) {
			return typeof window.format_currency === "function" ? window.format_currency(value) : Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
		},
		// Attachments.
		picked(event) {
			this.addFiles(Array.from(event.target.files || []));
			event.target.value = "";
		},
		dropped(event) {
			this.dropping = false;
			if (!this.readOnly && !this.pending) this.addFiles(Array.from((event.dataTransfer && event.dataTransfer.files) || []));
		},
		pasted(event) {
			const items = Array.from((event.clipboardData && event.clipboardData.files) || []).filter(file => file.type.startsWith("image/"));
			if (!items.length) return;
			event.preventDefault();
			this.addFiles(items.map((file, i) => new File([file], file.name && file.name !== "image.png" ? file.name : `pasted-${Date.now()}-${i}.png`, { type: file.type })));
		},
		async addFiles(list) {
			const allowed = ACCEPT.split(",");
			for (const file of list) {
				if (this.files.length >= MAX_FILES) {
					frappe.show_alert({ message: __("Attach at most {0} files.", [MAX_FILES]), indicator: "orange" });
					break;
				}
				const ext = "." + String(file.name.split(".").pop() || "").toLowerCase();
				if (!allowed.includes(ext)) {
					frappe.show_alert({ message: __("{0} cannot be read. Use PDF, Excel, CSV, text or an image.", [file.name]), indicator: "orange" });
					continue;
				}
				if (file.size > MAX_FILE_MB * 1024 * 1024) {
					frappe.show_alert({ message: __("{0} is larger than {1} MB.", [file.name, MAX_FILE_MB]), indicator: "orange" });
					continue;
				}
				this.uploading = true;
				try {
					this.files.push(await this.upload(file));
				} catch (error) {
					frappe.show_alert({ message: __("Could not upload {0}.", [file.name]), indicator: "red" });
				}
				this.uploading = false;
			}
			this.$nextTick(() => this.$refs.input && this.$refs.input.focus());
		},
		async upload(file) {
			// A private file of the user's own; the server reads it only after checking they may open it.
			const form = new FormData();
			form.append("file", file, file.name);
			form.append("is_private", "1");
			form.append("folder", "Home");
			const reply = await fetch("/api/method/upload_file", { method: "POST", body: form, headers: { "X-Frappe-CSRF-Token": frappe.csrf_token, Accept: "application/json" } });
			if (!reply.ok) throw new Error("upload");
			const doc = (await reply.json()).message || {};
			return { name: doc.name, file_name: doc.file_name || file.name, url: doc.file_url || "" };
		},
		wait(ms) {
			return new Promise(resolve => setTimeout(resolve, ms));
		},
		async follow(ticket, token) {
			const stop = Date.now() + POLL_LIMIT;
			while (Date.now() < stop) {
				await this.wait(this.partial ? POLL_LIVE : POLL);
				if (!this.live) throw new Error("handoff");
				if (token !== this.stopToken) throw new Error("stopped");
				const data = await frappe.xcall("chat_assistant.api.chat.result", { ticket });
				if (data.done) {
					if (data.lost) throw new Error("lost");
					return data.reply;
				}
				this.step = data.step || "";
				if ((data.part || "") !== this.partial) {
					this.partial = data.part || "";
					this.$nextTick(() => this.scroll());
				}
			}
			throw new Error("timeout");
		},
		reveal(row) {
			// Show a new answer word by word; tables and cards appear once the text is in.
			const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
			if (reduce || !row.text) return;
			row.typing = true;
			row.reveal = 0;
			const step = Math.max(3, Math.ceil(row.text.length / 70));
			const tick = () => {
				row.reveal = Math.min(row.text.length, (row.reveal || 0) + step);
				if (row.reveal < row.text.length) {
					setTimeout(tick, 16);
				} else {
					row.typing = false;
					this.$nextTick(() => this.scroll());
				}
				this.scroll();
			};
			setTimeout(tick, 16);
		},
		take(data) {
			this.messages.push({ role: "bot", text: data.answer, at: Date.now(), log: data.log || null, rating: "", table: data.table || null, action: data.action || null, links: data.links || null, evidence: data.evidence || null, scenario: data.scenario || null });
			// Words already shown live need no second word-by-word reveal.
			if (!this.partial) this.reveal(this.messages[this.messages.length - 1]);
			this.partial = "";
			// A question asked by voice gets its answer read back.
			if (this.askedByVoice && this.canRead) this.readAloud(this.messages[this.messages.length - 1], this.messages.length - 1);
			this.suggest = (data.suggest || []).map(item => __(item));
			this.smart = data.source === "ai" || data.source === "sql" || this.smart;
			const auto = (data.links || []).find(link => link.auto);
			if (auto) this.go(auto);
		},
		handoff(error) {
			// The other view took over this question: leave the ticket for it and do not report an error.
			if (!error || error.message !== "handoff") return false;
			this.pending = false;
			this.step = "";
			this.partial = "";
			return true;
		},
		finish() {
			this.loadHealth();
			this.pending = false;
			this.step = "";
			this.partial = "";
			this.waiting = null;
			this.save();
			this.persistSoon();
			this.$nextTick(() => {
				this.scroll(true);
				if (this.$refs.input) this.$refs.input.focus();
			});
		},
		sorry(error) {
			if (error && error.message === "stopped") {
				this.messages.push({ role: "bot", text: __("Stopped."), at: Date.now(), stopped: true });
				return;
			}
			this.messages.push({ role: "bot", text: serverMessage(error) || __("Sorry, I could not answer that just now. Please try again."), at: Date.now(), error: true });
		},
		stop() {
			this.stopToken += 1;
		},
		async resume() {
			this.pending = true;
			const token = this.stopToken;
			try {
				this.take(await this.follow(this.waiting, token));
			} catch (error) {
				if (this.handoff(error)) return;
				this.sorry(error);
			}
			this.finish();
		},
		send(text) {
			const question = String(text == null ? this.draft : text).trim();
			if (!question || this.pending) return;
			// The conversation needs the room: alerts fold to their one-line bar until clicked again.
			this.forYouOpen = false;
			this.draft = "";
			this.at = -1;
			this.kept = "";
			this.$nextTick(this.grow);
			this.ask(question);
		},
		async ask(text) {
			const history = this.messages.slice(-12).filter(row => !row.stopped).map(row => ({ role: row.role === "bot" ? "assistant" : "user", text: row.text }));
			const files = this.files.map(file => ({ ...file }));
			this.stopReading();
			this.askedByVoice = this.voiceAsked;
			this.voiceAsked = false;
			this.messages.push({ role: "user", text, at: Date.now(), ...(files.length ? { files } : {}) });
			this.pending = true;
			this.suggest = [];
			this.save();
			this.persistSoon();
			this.$nextTick(() => this.scroll(true));
			const token = this.stopToken;
			try {
				const data = await frappe.xcall("chat_assistant.api.chat.ask", { text, history, context: this.context(), lang: this.lang || null, lang2: this.lang2 || null, files: files.map(file => file.name) });
				if (token !== this.stopToken) throw new Error("stopped");
				if (data.queued) {
					this.waiting = data.ticket;
					this.save();
					this.take(await this.follow(data.ticket, token));
				} else {
					this.take(data);
				}
			} catch (error) {
				if (this.handoff(error)) return;
				this.sorry(error);
			}
			this.finish();
		},
	},
};
</script>

<style>
.nv, .nv-fab, .nv-peek {
	--ai-ink: #0f172a; --ai-muted: #64748b; --ai-faint: #94a3b8; --ai-line: #e5e9f0; --ai-card: #ffffff; --ai-soft: #f4f6fa; --ai-soft-2: #eef1f7;
	--ai-accent: #0f766e; --ai-accent-2: #0369a1; --ai-accent-ink: #115e59; --ai-accent-soft: rgba(13,148,136,.10); --ai-accent-line: rgba(13,148,136,.32);
	--ai-grad: linear-gradient(135deg, #0f766e 0%, #0e7490 55%, #0369a1 100%); --ai-grad-hover: linear-gradient(135deg, #0d9488 0%, #0891b2 55%, #0284c7 100%); --ai-glow: 13,148,136; --ai-ok: #16a34a; --ai-warn: #d97706; --ai-bad: #dc2626; --ai-bad-soft: #fef2f2;
	--ai-shadow: 0 24px 64px -18px rgba(15,23,42,.35), 0 2px 6px rgba(15,23,42,.06);
}
[data-theme="dark"] .nv, [data-theme="dark"] .nv-fab, [data-theme="dark"] .nv-peek {
	--ai-ink: #e6eaf2; --ai-muted: #9aa6b8; --ai-faint: #6b778a; --ai-line: rgba(255,255,255,.09); --ai-card: #1b1f26; --ai-soft: #222731; --ai-soft-2: #2a303b;
	--ai-accent: #2dd4bf; --ai-accent-2: #38bdf8; --ai-accent-ink: #5eead4; --ai-accent-soft: rgba(45,212,191,.14); --ai-accent-line: rgba(45,212,191,.38);
	--ai-bad-soft: rgba(220,38,38,.14); --ai-shadow: 0 24px 64px -18px rgba(0,0,0,.6);
}


/* Tables, charts, links, confirm cards */
.nv-table { max-width: 100%; max-height: 280px; margin-top: 8px; overflow: auto; border: 1px solid var(--ai-line); border-radius: 12px; background: var(--ai-card); }
.nv-table table { width: max-content; min-width: 100%; margin: 0; border-collapse: collapse; font-size: .76rem; }
.nv-table th { position: sticky; top: 0; z-index: 1; padding: 7px 10px; background: var(--ai-soft); color: var(--ai-muted); font-weight: 700; text-align: left; white-space: nowrap; }
.nv-table td { max-width: 240px; padding: 6px 10px; overflow: hidden; border-top: 1px solid var(--ai-line); color: var(--ai-ink); text-overflow: ellipsis; white-space: nowrap; }
.nv-table tbody tr:hover td { background: var(--ai-soft); }
.nv-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
.nv-table-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 6px; color: var(--ai-muted); font-size: .72rem; font-weight: 600; }
.nv-downloads { display: inline-flex; gap: 4px; margin-left: auto; }
.nv-downloads button, .nv-links button { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border: 1px solid var(--ai-accent-line); border-radius: 8px; background: var(--ai-accent-soft); color: var(--ai-accent-ink); font: inherit; font-size: .74rem; font-weight: 700; cursor: pointer; }
.nv-downloads button:hover, .nv-links button:hover { filter: brightness(.97); }
.nv-links { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.nv-chart { display: grid; gap: 6px; margin-top: 8px; padding: 10px; border: 1px solid var(--ai-line); border-radius: 12px; }
.nv-bar { display: grid; grid-template-columns: 34% 1fr auto; align-items: center; gap: 8px; font-size: .74rem; }
.nv-bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-bar-track { height: 10px; border-radius: 6px; background: var(--ai-soft-2); overflow: hidden; }
.nv-bar-track i { display: block; height: 100%; border-radius: 6px; background: var(--ai-grad); }
.nv-bar-value { font-weight: 700; font-variant-numeric: tabular-nums; }
.nv-action { margin-top: 8px; padding: 12px; border: 1px solid var(--ai-accent-line); border-radius: 14px; background: var(--ai-accent-soft); }
.nv-action.done { border-color: rgba(22,163,74,.35); background: rgba(22,163,74,.07); }
.nv-action.declined, .nv-action.failed { border-color: var(--ai-line); background: var(--ai-soft); }
.nv-action strong { display: block; margin-bottom: 8px; font-size: .82rem; }
.nv-action dl { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 0; font-size: .78rem; }
.nv-action dt { color: var(--ai-muted); font-weight: 600; }
.nv-action dd { margin: 0; word-break: break-word; }
.nv-action s { margin-right: 6px; color: var(--ai-muted); }
.nv-action-table { margin-top: 10px; }
.nv-action-table > small { display: block; margin-bottom: 4px; color: var(--ai-muted); font-size: .74rem; font-weight: 600; }
.nv-action-scroll { max-height: 240px; overflow: auto; border: 1px solid var(--ai-line); border-radius: 10px; background: var(--ai-card); }
.nv-action-table table { width: 100%; border-collapse: collapse; font-size: .76rem; }
.nv-action-table th { position: sticky; top: 0; padding: 5px 8px; background: var(--ai-soft); color: var(--ai-muted); font-weight: 600; text-align: left; white-space: nowrap; }
.nv-action-table td { padding: 5px 8px; border-top: 1px solid var(--ai-line); white-space: nowrap; }
.nv-action-total { display: flex; justify-content: space-between; margin: 6px 2px 0; font-size: .8rem; }
.nv-action-total span { color: var(--ai-muted); }
.nv-action-note { display: flex; align-items: center; gap: 6px; margin: 8px 0 0; color: var(--ai-muted); font-size: .76rem; }
.nv-action-buttons { display: flex; gap: 8px; margin-top: 12px; }
.nv-action-buttons button { flex: 1; padding: 7px 10px; border: 1px solid var(--ai-line); border-radius: 10px; background: var(--ai-card); color: var(--ai-ink); font: inherit; font-size: .8rem; font-weight: 700; cursor: pointer; }
.nv-action-buttons button.yes { border: 0; background: var(--ai-grad); color: #fff; }
.nv-action-buttons button:disabled { opacity: .5; cursor: default; }
.nv-action-state { display: block; margin-top: 8px; color: var(--ai-muted); font-size: .74rem; font-style: normal; font-weight: 700; }


.nv-manage { display: flex; flex-direction: column; gap: 4px; }
.nv-tabs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 3px; margin: 2px 0 6px; padding: 3px; border-radius: 12px; background: var(--ai-soft-2); }
.nv-tabs button { display: flex; align-items: center; gap: 6px; min-width: 0; padding: 7px 8px; border: 0; border-radius: 9px; background: transparent; color: var(--ai-muted); font: inherit; font-size: .76rem; font-weight: 700; text-align: left; cursor: pointer; transition: background .15s ease, color .15s ease; }
.nv-tabs button svg { flex: none; }
.nv-tabs button span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-tabs button em { flex: none; min-width: 20px; padding: 1px 6px; border-radius: 999px; background: var(--ai-card); color: var(--ai-faint); font-size: .66rem; font-style: normal; text-align: center; }
.nv-tabs button:hover { background: rgba(255,255,255,.5); color: var(--ai-ink); }
.nv-tabs button.on { background: var(--ai-card); color: var(--ai-accent-ink); box-shadow: 0 1px 3px rgba(15,23,42,.1); }
.nv-tabs button.on em { background: var(--ai-accent-soft); color: var(--ai-accent-ink); }
[data-theme="dark"] .nv-tabs button:hover { background: rgba(255,255,255,.04); }
.nv-add { display: flex; align-items: center; justify-content: center; gap: 5px; padding: 7px 10px; border: 1px dashed var(--ai-accent-line); border-radius: 10px; background: transparent; color: var(--ai-accent-ink); font: inherit; font-size: .78rem; font-weight: 700; cursor: pointer; transition: background .15s ease; }
.nv-add:hover { background: var(--ai-accent-soft); }
.nv-thing .nv-item-text { display: flex; flex-direction: column; gap: 1px; }
.nv-thing .nv-item-text b, .nv-thing .nv-item-text small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-thing .nv-item-text b { font-weight: 600; }
.nv-thing .nv-item-text small { color: var(--ai-faint); font-size: .68rem; }
.nv-thing.off .nv-item-text b { color: var(--ai-muted); }
.nv-switch { position: relative; flex: none; width: 30px; height: 18px; margin: 0 8px 0 4px; cursor: pointer; }
.nv-switch input { position: absolute; inset: 0; margin: 0; opacity: 0; cursor: pointer; }
.nv-switch i { position: absolute; inset: 0; border-radius: 999px; background: var(--ai-soft-2); box-shadow: inset 0 0 0 1px var(--ai-line); transition: background .15s ease; pointer-events: none; }
.nv-switch i::after { position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: #fff; box-shadow: 0 1px 2px rgba(15,23,42,.3); content: ""; transition: transform .15s ease; }
.nv-switch input:checked + i { background: var(--ai-grad); box-shadow: none; }
.nv-switch input:checked + i::after { transform: translateX(12px); }
.nv-switch input:focus-visible + i { outline: 2px solid var(--ai-accent-line); outline-offset: 2px; }
.nv-switch input:disabled + i { opacity: .5; }
.nv-sub-head { margin-top: 6px; }
.nv-builtin { display: flex; align-items: flex-start; gap: 8px; padding: 6px 10px; color: var(--ai-ink); font-size: .76rem; }
.nv-builtin svg { flex: none; margin-top: 3px; color: var(--ai-accent); }
.nv-builtin span { display: flex; flex-direction: column; min-width: 0; }
.nv-builtin b { font-weight: 600; }
.nv-builtin small { overflow: hidden; color: var(--ai-faint); font-size: .68rem; text-overflow: ellipsis; white-space: nowrap; }

/* Floating button */
.nv-fab { position: fixed; right: 22px; bottom: 22px; z-index: 1092; display: flex; align-items: center; gap: 8px; height: 50px; padding: 0 18px 0 6px; border: 0; border-radius: 999px; background: var(--ai-grad); color: #fff; font-size: .86rem; font-weight: 700; box-shadow: 0 14px 30px -10px rgba(var(--ai-glow),.6), 0 0 0 0 rgba(var(--ai-glow),.45); cursor: pointer; transition: transform .2s cubic-bezier(.34,1.56,.64,1), box-shadow .2s ease, filter .2s ease; animation: nv-fab-glow 2.8s ease-in-out infinite; }
.nv-fab:hover { background: var(--ai-grad-hover); transform: translateY(-3px) scale(1.04); box-shadow: 0 20px 40px -12px rgba(var(--ai-glow),.7), 0 0 0 6px rgba(var(--ai-glow),.16); animation: none; }
.nv-fab:active { transform: translateY(0) scale(.96); box-shadow: 0 8px 18px -8px rgba(var(--ai-glow),.6); }
.nv-fab:focus-visible { outline: 3px solid rgba(var(--ai-glow),.45); outline-offset: 3px; }
.nv-fab .nv-face svg { transition: transform .45s cubic-bezier(.34,1.56,.64,1); }
.nv-fab:hover .nv-face svg { transform: rotate(72deg) scale(1.12); }
@keyframes nv-fab-glow { 0%, 100% { box-shadow: 0 14px 30px -10px rgba(var(--ai-glow),.6), 0 0 0 0 rgba(var(--ai-glow),.4); } 50% { box-shadow: 0 14px 30px -10px rgba(var(--ai-glow),.6), 0 0 0 8px rgba(var(--ai-glow),0); } }
@media (prefers-reduced-motion: reduce) { .nv-fab, .nv-fab .nv-face svg { animation: none; transition: none; } .nv-fab:hover { transform: none; } }
.nv-fab:focus-visible { outline: 3px solid var(--ai-accent-line); outline-offset: 3px; }
.nv-fab-enter-from, .nv-fab-leave-to { opacity: 0; transform: scale(.6); }
.nv-fab-enter-active, .nv-fab-leave-active { transition: opacity .2s ease, transform .25s cubic-bezier(.3,1.4,.5,1); }

/* Shell */
.nv { position: fixed; right: 22px; bottom: 22px; z-index: 1095; display: flex; width: 440px; max-width: calc(100vw - 24px); height: min(700px, calc(100vh - 44px)); border: 1px solid var(--ai-line); border-radius: 20px; background: var(--ai-card); color: var(--ai-ink); box-shadow: var(--ai-shadow); overflow: hidden; outline: none; transform-origin: 100% 100%; font-size: 14px; }
.nv-pop-enter-from, .nv-pop-leave-to { opacity: 0; transform: translateY(14px) scale(.96); }
.nv-pop-enter-active { transition: opacity .2s ease, transform .3s cubic-bezier(.3,1.3,.5,1); }
.nv-pop-leave-active { transition: opacity .15s ease, transform .15s ease; }
.nv button { font-family: inherit; }
.nv-main { position: relative; display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; background: var(--ai-card); }
.nv-column { width: 100%; max-width: 780px; margin: 0 auto; }

.nv-face { position: relative; display: block; flex: none; width: 34px; height: 34px; overflow: hidden; border-radius: 50%; background: var(--ai-grad); color: #fff; }
.nv-face img { display: block; width: 100%; height: 100%; max-width: none; object-fit: cover; object-position: 50% 30%; background: var(--ai-card); }
.nv-face svg { position: absolute; inset: 0; width: 56%; height: 56%; margin: auto; }
.nv-face.small { width: 26px; height: 26px; }
.nv-face.big { width: 52px; height: 52px; box-shadow: 0 10px 24px -10px rgba(var(--ai-glow),.6); }
.nv-face.fab { width: 38px; height: 38px; background: rgba(255,255,255,.18); box-shadow: inset 0 0 0 1.5px rgba(255,255,255,.55); }

.nv-ic { display: grid; flex: none; place-items: center; width: 34px; height: 34px; border: 0; border-radius: 10px; background: transparent; color: var(--ai-muted); cursor: pointer; transition: background .15s ease, color .15s ease; }
.nv-ic:hover:not(:disabled) { background: var(--ai-soft); color: var(--ai-ink); }
.nv-ic:disabled { opacity: .35; cursor: default; }

/* Top bar */
.nv-profile { max-width: 128px; height: 30px; padding: 0 22px 0 9px; border: 1px solid var(--ai-line); border-radius: 999px; background-color: var(--ai-card); color: var(--ai-ink); font-size: .76rem; cursor: pointer; text-overflow: ellipsis; }
.nv-profile:hover, .nv-profile:focus-visible { border-color: var(--ai-accent-line); outline: none; }
.nv-head { display: flex; align-items: center; gap: 6px; min-height: 56px; padding: 10px 12px 10px 14px; border-bottom: 1px solid var(--ai-line); }
.nv-who { display: flex; flex: 1; flex-direction: column; min-width: 0; margin-left: 4px; }
.nv-who strong { overflow: hidden; font-size: .95rem; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.nv-who small { display: flex; align-items: center; gap: 6px; overflow: hidden; color: var(--ai-muted); font-size: .72rem; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.nv-dot { width: 7px; height: 7px; flex: none; border-radius: 50%; background: var(--ai-ok); box-shadow: 0 0 0 3px rgba(22,163,74,.16); }
.nv-dot.busy { background: var(--ai-accent); box-shadow: 0 0 0 3px var(--ai-accent-soft); animation: nv-breathe 1.2s infinite ease-in-out; }
@keyframes nv-breathe { 50% { opacity: .4; } }

/* Conversation */
.nv-log { flex: 1; min-height: 0; padding: 20px 16px 8px; overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; }
.nv-welcome { display: flex; flex-direction: column; align-items: center; padding: 0 8px 18px; text-align: center; animation: nv-in .3s ease both; }
.nv-welcome h2 { margin: 14px 0 6px; color: var(--ai-ink); font-size: 1.5rem; font-weight: 700; letter-spacing: -.01em; }
.nv-welcome p { max-width: 420px; margin: 0; color: var(--ai-muted); font-size: .86rem; line-height: 1.5; }
@keyframes nv-in { from { opacity: 0; transform: translateY(6px); } }

.nv-turn { display: flex; min-width: 0; gap: 12px; margin: 0 0 22px; animation: nv-in .25s ease both; }
.nv-turn.user { flex-direction: column; align-items: flex-end; gap: 2px; }
.nv-user { max-width: 78%; padding: 10px 16px; border-radius: 20px; background: var(--ai-soft-2); color: var(--ai-ink); font-size: .9rem; line-height: 1.5; }
.nv-user p { margin: 0; white-space: pre-wrap; word-break: break-word; }
.nv-turn.bot .nv-face { margin-top: 2px; }
.nv-answer { flex: 1; min-width: 0; color: var(--ai-ink); font-size: .9rem; line-height: 1.65; }
.nv-turn.error .nv-text { padding: 10px 14px; border-radius: 12px; background: var(--ai-bad-soft); color: var(--ai-bad); }
.nv-text p { margin: 0 0 10px; }
.nv-text p:last-child { margin-bottom: 0; }
.nv-text h4 { margin: 14px 0 6px; font-size: .95rem; font-weight: 700; }
.nv-text ul, .nv-text ol { margin: 0 0 10px; padding-left: 22px; }
.nv-text li { margin: 0 0 4px; padding-left: 2px; }
.nv-text li::marker { color: var(--ai-muted); }
.nv-text strong { font-weight: 700; }
.nv-text code { padding: 1px 6px; border-radius: 6px; background: var(--ai-soft-2); font-size: .84em; }
.nv-text.typing > :last-child::after { display: inline-block; width: 8px; height: 8px; margin-left: 3px; border-radius: 50%; background: var(--ai-ink); content: ""; vertical-align: middle; animation: nv-breathe .9s infinite; }
.nv-ref { display: inline; padding: 0 5px; border: 0; border-radius: 6px; background: var(--ai-accent-soft); color: var(--ai-accent-ink); font: inherit; font-weight: 600; line-height: 1.4; cursor: pointer; }
.nv-ref:hover { text-decoration: underline; }

.nv-acts { display: flex; align-items: center; gap: 2px; min-height: 30px; margin: 6px 0 0 -6px; opacity: 0; transition: opacity .15s ease; }
.nv-turn.user .nv-acts { margin: 2px -4px 0 0; }
.nv-turn:hover .nv-acts, .nv-acts:focus-within, .nv-acts.last { opacity: 1; }
.nv-acts button { display: grid; place-items: center; width: 30px; height: 30px; border: 0; border-radius: 8px; background: transparent; color: var(--ai-muted); cursor: pointer; }
.nv-acts button:hover:not(:disabled) { background: var(--ai-soft); color: var(--ai-ink); }
.nv-acts button.on { color: var(--ai-accent-ink); background: var(--ai-accent-soft); }
.nv-acts button:disabled { opacity: .4; cursor: default; }
.nv-acts time { margin-left: 6px; color: var(--ai-faint); font-size: .7rem; }
.nv-edit { width: min(100%, 560px); padding: 10px; border: 1px solid var(--ai-line); border-radius: 18px; background: var(--ai-soft); }
.nv-edit textarea { width: 100%; min-height: 64px; padding: 4px 6px; border: 0; background: transparent; color: var(--ai-ink); font: inherit; font-size: .9rem; resize: vertical; outline: none; }
.nv-edit div { display: flex; justify-content: flex-end; gap: 8px; margin-top: 6px; }
.nv-edit button { padding: 7px 14px; border: 1px solid var(--ai-line); border-radius: 999px; background: var(--ai-card); color: var(--ai-ink); font-size: .8rem; font-weight: 600; cursor: pointer; }
.nv-edit button.yes { border: 0; background: var(--ai-ink); color: var(--ai-card); }
.nv-edit button:disabled { opacity: .4; cursor: default; }
.nv-thinking { display: flex; align-items: center; gap: 10px; padding-top: 3px; color: var(--ai-muted); font-size: .86rem; }
.nv-thinking i { width: 10px; height: 10px; border-radius: 50%; background: var(--ai-grad); animation: nv-breathe 1s infinite ease-in-out; }
.nv-thinking span { background: linear-gradient(90deg, var(--ai-muted) 0%, var(--ai-faint) 50%, var(--ai-muted) 100%); background-size: 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: nv-shine 1.6s linear infinite; }
@keyframes nv-shine { to { background-position: -200% 0; } }
.nv-chips { display: flex; flex-wrap: wrap; gap: 8px; margin: -6px 0 10px 38px; }
.nv-chips button { padding: 7px 13px; border: 1px solid var(--ai-line); border-radius: 999px; background: var(--ai-card); color: var(--ai-ink); font-size: .8rem; cursor: pointer; transition: background .15s ease, border-color .15s ease; }
.nv-chips button:hover { border-color: var(--ai-accent-line); background: var(--ai-accent-soft); }
.nv-down { position: absolute; bottom: 132px; left: 50%; z-index: 2; display: grid; place-items: center; width: 34px; height: 34px; border: 1px solid var(--ai-line); border-radius: 50%; background: var(--ai-card); color: var(--ai-ink); box-shadow: 0 4px 14px rgba(15,23,42,.12); transform: translateX(-50%); cursor: pointer; }

/* Composer */
.nv-form { padding: 6px 16px 10px; }
.nv-composer { display: flex; flex-direction: column; padding: 10px 10px 8px 16px; border: 1px solid var(--ai-line); border-radius: 26px; background: var(--ai-card); box-shadow: 0 4px 18px -8px rgba(15,23,42,.14); transition: border-color .15s ease, box-shadow .15s ease; }
.nv-composer.focus { border-color: var(--ai-accent-line); box-shadow: 0 6px 22px -10px rgba(var(--ai-glow),.35), 0 0 0 3px var(--ai-accent-soft); }
.nv-composer textarea { width: 100%; min-height: 26px; max-height: 220px; padding: 4px 0; overflow: hidden auto; scrollbar-width: thin; border: 0; background: transparent; color: var(--ai-ink); font: inherit; font-size: .92rem; line-height: 1.5; resize: none; outline: none; }
.nv-files { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 6px; }
.nv-files > span, .nv-files > a { display: inline-flex; align-items: center; gap: 5px; max-width: 240px; padding: 4px 6px 4px 9px; border: 1px solid var(--ai-line); border-radius: 10px; background: var(--ai-soft); color: var(--ai-ink); font-size: .78rem; text-decoration: none; }
.nv-files > span > span, .nv-files > a > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-files button { display: grid; place-items: center; width: 18px; height: 18px; padding: 0; border: 0; border-radius: 50%; background: transparent; color: var(--ai-muted); cursor: pointer; }
.nv-files button:hover:not(:disabled) { background: var(--ai-soft-2); color: var(--ai-ink); }
.nv-files .busy { color: var(--ai-muted); border-style: dashed; padding-right: 9px; }
.nv-files.sent { justify-content: flex-end; margin: 0 0 4px; }
.nv-files.sent > a { padding-right: 9px; }
.nv-files.sent > a:hover { border-color: var(--ai-accent-line); }
.nv-composer.drop { border-color: var(--ai-accent); border-style: dashed; background: var(--ai-accent-soft); }
.nv-composer-row { display: flex; align-items: center; gap: 6px; margin-top: 6px; }
.nv-grow { flex: 1; }
.nv-lang { display: inline-flex; flex: none; align-items: center; gap: 4px; height: 32px; padding: 0 6px 0 10px; border: 1px solid var(--ai-line); border-radius: 999px; color: var(--ai-muted); cursor: pointer; }
.nv-langsplit { display: flex; align-items: center; gap: 10px; margin: 14px 0 10px; color: var(--ai-muted); font-size: .72rem; font-weight: 600; letter-spacing: .02em; }
.nv-langsplit::before, .nv-langsplit::after { content: ""; flex: 1; height: 1px; background: var(--ai-line); }
.nv-lang.set { border-color: var(--ai-accent-line); color: var(--ai-accent-ink); }
.nv-lang:hover { background: var(--ai-soft); }
.nv-lang:focus-within { border-color: var(--ai-accent-line); box-shadow: 0 0 0 3px var(--ai-accent-soft); }
.nv-lang select { max-width: 96px; height: 30px; padding: 0 2px; border: 0; background: transparent; color: var(--ai-ink); font: inherit; font-size: .78rem; font-weight: 600; outline: none; cursor: pointer; }
.nv-lang select:disabled { opacity: .5; cursor: default; }
.nv-mic, .nv-send { display: grid; flex: none; place-items: center; width: 36px; height: 36px; border: 0; border-radius: 50%; cursor: pointer; transition: background .15s ease, opacity .15s ease, transform .15s ease; }
.nv-mic { background: transparent; color: var(--ai-muted); }
.nv-mic:hover:not(:disabled) { background: var(--ai-soft); color: var(--ai-ink); }
.nv-mic.on { background: var(--ai-bad-soft); color: var(--ai-bad); animation: nv-pulse 1.2s infinite ease-in-out; }
.nv-mic:disabled { opacity: .45; cursor: default; }
@keyframes nv-pulse { 50% { box-shadow: 0 0 0 4px rgba(220,38,38,.15); } }
.nv-send { background: var(--ai-ink); color: var(--ai-card); }
.nv-send:hover:not(:disabled) { transform: scale(1.05); }
.nv-send:disabled { background: var(--ai-soft-2); color: var(--ai-faint); cursor: default; }
.nv-send.stop { background: var(--ai-ink); }
.nv-starters { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 14px; }
.nv-starters button { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border: 1px solid var(--ai-line); border-radius: 999px; background: var(--ai-card); color: var(--ai-ink); font-size: .8rem; cursor: pointer; transition: background .15s ease, border-color .15s ease; }
.nv-starters button svg { color: var(--ai-accent); }
.nv-starters button:hover { border-color: var(--ai-accent-line); background: var(--ai-accent-soft); }
.nv-hint { display: block; margin-top: 8px; color: var(--ai-faint); font-size: .68rem; text-align: center; }

/* Empty chat: greeting and the composer sit together in the middle */
.nv-main.empty { justify-content: center; }
.nv-main.empty .nv-log { flex: none; overflow: visible; padding-top: 0; }
.nv-main.empty .nv-form { padding-bottom: 6vh; }
.nv-main.empty .nv-hint { display: none; }

/* Sidebar */
.nv-side { display: flex; flex: none; flex-direction: column; gap: 6px; width: 268px; padding: 10px 8px; border-right: 1px solid var(--ai-line); background: var(--ai-soft); transition: width .2s ease; }
.nv-side.slim { align-items: center; width: 60px; }
.nv-brand { display: flex; align-items: center; gap: 10px; min-height: 40px; padding: 0 2px 0 6px; }
.nv-brand strong { flex: 1; min-width: 0; overflow: hidden; font-size: .95rem; font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.nv-side.slim .nv-brand { flex-direction: column; gap: 6px; padding: 0; }
.nv-new { display: flex; align-items: center; gap: 10px; min-height: 38px; padding: 0 10px; border: 0; border-radius: 10px; background: transparent; color: var(--ai-ink); font-size: .86rem; font-weight: 600; cursor: pointer; }
.nv-new:hover:not(:disabled) { background: var(--ai-soft-2); }
.nv-new:disabled { opacity: .5; cursor: default; }
.nv-side.slim .nv-new { justify-content: center; width: 38px; padding: 0; }
.nv-rail { width: 38px; height: 38px; }
.nv-search { display: flex; align-items: center; gap: 8px; height: 36px; margin: 0 2px 4px; padding: 0 10px; border-radius: 10px; color: var(--ai-faint); cursor: text; }
.nv-search:hover { background: var(--ai-soft-2); }
.nv-search:focus-within { background: var(--ai-card); box-shadow: 0 0 0 1px var(--ai-accent-line); color: var(--ai-accent); }
.nv-search input { flex: 1; min-width: 0; height: 100%; border: 0; background: transparent; color: var(--ai-ink); font: inherit; font-size: .84rem; outline: none; }
.nv-side-scroll { display: flex; flex: 1; flex-direction: column; min-height: 0; overflow-y: auto; scrollbar-width: thin; }
.nv-when { margin: 14px 10px 4px; color: var(--ai-faint); font-size: .7rem; font-weight: 600; }
.nv-when:first-child { margin-top: 4px; }
.nv-chat { position: relative; display: flex; align-items: center; border-radius: 10px; }
.nv-chat:hover, .nv-chat.menu { background: var(--ai-soft-2); }
.nv-chat.current { background: var(--ai-card); box-shadow: 0 1px 2px rgba(15,23,42,.06); }
.nv-chat-main { display: flex; flex: 1; align-items: center; gap: 6px; min-width: 0; padding: 8px 6px 8px 10px; border: 0; background: transparent; color: var(--ai-ink); font-size: .84rem; text-align: left; cursor: pointer; }
.nv-chat-main span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-chat-main svg { flex: none; color: var(--ai-faint); }
.nv-chat-main:disabled { cursor: default; }
.nv-chat-more { display: grid; flex: none; place-items: center; width: 28px; height: 28px; margin-right: 4px; border: 0; border-radius: 8px; background: transparent; color: var(--ai-muted); cursor: pointer; opacity: 0; }
.nv-chat:hover .nv-chat-more, .nv-chat.menu .nv-chat-more, .nv-chat.current .nv-chat-more, .nv-chat-more:focus-visible { opacity: 1; }
.nv-chat-more:hover { background: var(--ai-soft); color: var(--ai-ink); }
.nv-rename { flex: 1; min-width: 0; margin: 3px; padding: 5px 8px; border: 1px solid var(--ai-accent-line); border-radius: 8px; background: var(--ai-card); color: var(--ai-ink); font: inherit; font-size: .84rem; outline: none; }
.nv-menu { position: absolute; top: calc(100% - 2px); right: 4px; z-index: 5; display: flex; flex-direction: column; min-width: 150px; padding: 5px; border: 1px solid var(--ai-line); border-radius: 12px; background: var(--ai-card); box-shadow: 0 12px 30px -10px rgba(15,23,42,.3); }
.nv-menu button { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border: 0; border-radius: 8px; background: transparent; color: var(--ai-ink); font-size: .82rem; text-align: left; cursor: pointer; }
.nv-menu button:hover { background: var(--ai-soft); }
.nv-menu button.danger { color: var(--ai-bad); }
.nv-none { margin: 6px 10px; color: var(--ai-faint); font-size: .78rem; }
.nv-group-head { display: flex; align-items: center; gap: 6px; width: 100%; padding: 8px 10px 6px; border: 0; border-radius: 8px; background: transparent; color: var(--ai-faint); font-size: .7rem; font-weight: 600; text-align: left; cursor: pointer; }
.nv-group-head:hover { color: var(--ai-muted); }
.nv-group-head em { margin-left: auto; color: var(--ai-faint); font-size: .66rem; font-style: normal; }
.nv-chev { transition: transform .15s ease; }
.nv-chev.turned { transform: rotate(-90deg); }
.nv-manage-group { margin-top: 12px; padding-top: 6px; border-top: 1px solid var(--ai-line); }
.nv-item { position: relative; display: flex; align-items: center; border-radius: 10px; }
.nv-item:hover, .nv-item:focus-within { background: var(--ai-soft-2); }
.nv-item-main { display: flex; flex: 1; align-items: center; gap: 8px; min-width: 0; padding: 7px 8px 7px 10px; border: 0; background: transparent; color: var(--ai-ink); font-size: .8rem; line-height: 1.3; text-align: left; cursor: pointer; }
.nv-item-main svg { flex: none; color: var(--ai-faint); }
.nv-item-text { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-side-foot { display: flex; flex-direction: column; gap: 6px; padding-top: 8px; border-top: 1px solid var(--ai-line); }
.nv-setup-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; }
.nv-tile { display: flex; align-items: center; gap: 7px; min-width: 0; padding: 7px 8px; border-radius: 8px; color: var(--ai-muted); font-size: .76rem; text-decoration: none; }
.nv-tile span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-tile:hover { background: var(--ai-soft-2); color: var(--ai-ink); text-decoration: none; }
.nv-me { display: flex; align-items: center; gap: 10px; padding: 6px 8px; border-radius: 10px; font-size: .84rem; font-weight: 600; }
.nv-me span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-initials { display: grid; flex: none; place-items: center; width: 30px; height: 30px; border-radius: 50%; background: var(--ai-ink); color: var(--ai-card); font-size: .72rem; font-weight: 700; }

/* Full page: edge to edge under the desk's top bar */
.ai-assistant-wrapper .page-head { display: none; }
.ai-assistant-wrapper .page-body, .ai-assistant-wrapper .page-body.container { width: 100%; max-width: none !important; padding: 0 12px; }
.ai-assistant-wrapper .layout-main, .ai-assistant-wrapper .layout-main-section-wrapper { margin: 0; padding: 0; }
.ai-assistant-wrapper .layout-main-section { padding: 0; border: 0; background: transparent; box-shadow: none; }
.nv.nv-page { position: relative; right: auto; bottom: auto; z-index: auto; width: 100%; max-width: none; height: calc(100vh - var(--navbar-height, 60px) - 20px); min-height: 460px; margin: 10px 0; border-radius: 16px; box-shadow: 0 1px 3px rgba(15,23,42,.06); transform: none; }
.nv.nv-page:fullscreen { height: 100vh; margin: 0; border: 0; border-radius: 0; }
.nv.nv-page::backdrop { background: var(--ai-card); }
.nv-page .nv-head { padding: 10px 16px; }
.nv-page .nv-log { padding: 28px 24px 8px; }
.nv-page .nv-form { padding: 6px 24px 12px; }
.nv-page .nv-welcome h2 { font-size: 1.8rem; }
.nv-page .nv-down { bottom: 128px; }

@media (max-width: 900px) { .nv-page .nv-side { display: none; } .nv-page .nv-log, .nv-page .nv-form { padding-left: 12px; padding-right: 12px; } }
@media (max-width: 480px) { .nv:not(.nv-page) { right: 8px; left: 8px; bottom: 8px; width: auto; max-width: none; height: calc(100vh - 16px); } .nv-fab { right: 14px; bottom: 14px; } .nv-user { max-width: 88%; } .nv-lang select { max-width: 66px; } }
@media (prefers-reduced-motion: reduce) { .nv-turn, .nv-welcome, .nv-thinking i, .nv-thinking span, .nv-dot.busy, .nv-text.typing > :last-child::after { animation: none; } }

/* Asking about one record (from a form's Ask AI button) */
.nv-about { display: flex; flex-direction: column; gap: 8px; margin-bottom: 8px; }
.nv-about-chip { display: inline-flex; align-self: flex-start; align-items: center; gap: 6px; max-width: 100%; padding: 4px 6px 4px 10px; border: 1px solid var(--ai-accent-line); border-radius: 999px; background: var(--ai-accent-soft); color: var(--ai-accent-ink); font-size: .76rem; }
.nv-about-chip span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-about-chip b { font-weight: 700; }
.nv-about-chip button { display: grid; flex: none; place-items: center; width: 20px; height: 20px; border: 0; border-radius: 50%; background: transparent; color: inherit; cursor: pointer; }
.nv-about-chip button:hover { background: rgba(var(--ai-glow),.15); }
.nv-about-asks { display: flex; flex-wrap: wrap; gap: 6px; }
.nv-about-asks button { padding: 6px 11px; border: 1px solid var(--ai-line); border-radius: 999px; background: var(--ai-card); color: var(--ai-ink); font-size: .76rem; cursor: pointer; transition: border-color .15s ease, background .15s ease; }
.nv-about-asks button:hover { border-color: var(--ai-accent-line); background: var(--ai-accent-soft); }
.nv-main.empty .nv-about { align-items: center; }
.nv-main.empty .nv-about-chip { align-self: center; }
.nv-main.empty .nv-about-asks { justify-content: center; }

/* Setup and quota problems */
.nv-health { display: flex; flex-direction: column; gap: 6px; padding: 10px 16px 0; }
.nv-page .nv-health { padding: 12px 24px 0; }
.nv-alert { display: flex; align-items: flex-start; gap: 10px; width: 100%; max-width: 780px; margin: 0 auto; padding: 9px 10px 9px 12px; border: 1px solid; border-radius: 12px; font-size: .8rem; line-height: 1.4; }
.nv-alert.warn { border-color: rgba(217,119,6,.35); background: rgba(217,119,6,.08); color: #92400e; }
.nv-alert.error { border-color: rgba(220,38,38,.35); background: var(--ai-bad-soft); color: var(--ai-bad); }
[data-theme="dark"] .nv-alert.warn { color: #fbbf24; }
.nv-alert > svg { flex: none; margin-top: 2px; }
.nv-alert-text { display: flex; flex: 1; flex-direction: column; gap: 2px; min-width: 0; }
.nv-alert-text b { font-weight: 600; }
.nv-alert-text small { opacity: .85; font-size: .74rem; }
.nv-alert-go { flex: none; padding: 4px 10px; border: 1px solid currentColor; border-radius: 999px; background: transparent; color: inherit; font-size: .74rem; font-weight: 600; cursor: pointer; white-space: nowrap; }
.nv-alert-go:hover { background: rgba(255,255,255,.4); }
.nv-alert-x { display: grid; flex: none; place-items: center; width: 22px; height: 22px; border: 0; border-radius: 50%; background: transparent; color: inherit; cursor: pointer; opacity: .7; }
.nv-alert-x:hover { opacity: 1; background: rgba(0,0,0,.06); }
/* Proactive: badge, record peek, For you list, briefing and record hints. */
.nv-badge { position: absolute; top: -5px; right: -4px; display: grid; place-items: center; min-width: 20px; height: 20px; padding: 0 5px; border: 2px solid #fff; border-radius: 999px; background: var(--ai-bad); color: #fff; font-size: .68rem; font-style: normal; font-weight: 800; line-height: 1; animation: nv-badge-in .35s cubic-bezier(.34,1.56,.64,1); }
@keyframes nv-badge-in { from { transform: scale(0); } to { transform: scale(1); } }
.nv-peek { position: fixed; right: 22px; bottom: 84px; z-index: 1092; display: flex; align-items: stretch; max-width: min(340px, calc(100vw - 32px)); border: 1px solid var(--ai-line); border-left: 4px solid var(--ai-accent); border-radius: 14px; background: var(--ai-card); color: var(--ai-ink); box-shadow: 0 14px 34px -14px rgba(15,23,42,.35); overflow: hidden; }
.nv-peek.warning { border-left-color: var(--ai-warn); }
.nv-peek.urgent { border-left-color: var(--ai-bad); }
.nv-peek-main { display: flex; flex: 1; align-items: center; gap: 8px; min-width: 0; padding: 10px 6px 10px 12px; border: 0; background: transparent; color: inherit; font-size: .8rem; font-weight: 600; text-align: left; cursor: pointer; }
.nv-peek-main span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nv-peek-main small { flex: none; color: var(--ai-muted); font-weight: 500; }
.nv-peek.warning .nv-peek-main svg { color: var(--ai-warn); }
.nv-peek.urgent .nv-peek-main svg { color: var(--ai-bad); }
.nv-peek-main:hover { background: var(--ai-soft); }
.nv-peek-x { display: grid; flex: none; place-items: center; width: 30px; border: 0; background: transparent; color: var(--ai-muted); cursor: pointer; }
.nv-peek-x:hover { color: var(--ai-ink); background: var(--ai-soft); }
.nv-page .nv-foryou { width: calc(100% - 48px); max-width: 780px; margin: 12px auto 0; }
.nv-foryou { flex: none; margin: 8px 12px 0; border: 1px solid var(--ai-accent-line); border-radius: 14px; background: var(--ai-accent-soft); overflow: hidden; }
.nv-foryou-head { display: flex; align-items: center; gap: 7px; width: 100%; padding: 9px 12px; border: 0; background: transparent; color: var(--ai-accent-ink); font-size: .82rem; cursor: pointer; }
.nv-foryou-head em { padding: 1px 7px; border-radius: 999px; background: var(--ai-accent); color: #fff; font-size: .7rem; font-style: normal; font-weight: 700; }
.nv-foryou-head .nv-chev { transition: transform .15s ease; }
.nv-foryou-head .nv-chev.turned { transform: rotate(-90deg); }
.nv-foryou-body { max-height: min(32vh, 260px); padding: 0 8px 8px; overflow-y: auto; overscroll-behavior: contain; }
.nv-page .nv-foryou-body { max-height: min(42vh, 360px); }
.nv-foryou.shut .nv-foryou-head { padding-block: 7px; }
.nv-foryou.shut { margin-top: 6px; }
.nv-brief { margin: 0 2px 8px; padding: 9px 10px; border-radius: 10px; background: var(--ai-card); }
.nv-brief p { display: flex; gap: 7px; align-items: flex-start; margin: 0; color: var(--ai-ink); font-size: .8rem; line-height: 1.45; }
.nv-brief p svg { flex: none; margin-top: 2px; color: var(--ai-accent); }
.nv-brief-asks { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 7px; }
.nv-brief-asks button, .nv-hints button { padding: 4px 10px; border: 1px solid var(--ai-accent-line); border-radius: 999px; background: var(--ai-card); color: var(--ai-accent-ink); font-size: .74rem; cursor: pointer; transition: background .15s ease, transform .15s ease; }
.nv-brief-asks button:hover:not(:disabled), .nv-hints button:hover:not(:disabled) { background: var(--ai-accent-soft); transform: translateY(-1px); }
.nv-brief-asks .nv-brief-x { display: grid; place-items: center; width: 24px; height: 24px; margin-left: auto; padding: 0; border: 0; background: transparent; color: var(--ai-muted); }
.nv-ins-group + .nv-ins-group { margin-top: 6px; }
.nv-ins-label { display: flex; align-items: center; gap: 6px; margin: 4px 4px 4px; color: var(--ai-muted); font-size: .7rem; font-weight: 700; letter-spacing: .02em; text-transform: uppercase; }
.nv-ins-label em { color: var(--ai-faint); font-style: normal; }
.nv-ins { display: flex; gap: 9px; margin-bottom: 5px; padding: 9px 10px; border: 1px solid var(--ai-line); border-radius: 10px; background: var(--ai-card); transition: box-shadow .15s ease, transform .15s ease; }
.nv-ins:hover { box-shadow: 0 6px 16px -10px rgba(15,23,42,.35); transform: translateY(-1px); }
.nv-appr-problem { color: var(--ai-bad) !important; }
.nv-ins-dot { flex: none; width: 8px; height: 8px; margin-top: 6px; border-radius: 50%; background: var(--ai-accent); }
.nv-ins.warning .nv-ins-dot { background: var(--ai-warn); }
.nv-ins.urgent .nv-ins-dot { background: var(--ai-bad); box-shadow: 0 0 0 3px rgba(220,38,38,.15); }
.nv-ins.fresh .nv-ins-title { font-weight: 700; }
.nv-ins-text { display: flex; flex: 1; flex-direction: column; gap: 3px; min-width: 0; }
.nv-ins-title { padding: 0; border: 0; background: none; color: var(--ai-ink); font-size: .8rem; font-weight: 600; line-height: 1.4; text-align: left; cursor: pointer; }
button.nv-ins-title:hover { color: var(--ai-accent-ink); text-decoration: underline; }
.nv-ins-text small { color: var(--ai-muted); font-size: .74rem; line-height: 1.4; }
.nv-ins-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-top: 4px; }
.nv-ins-acts button { display: inline-flex; align-items: center; gap: 4px; padding: 3px 9px; border: 1px solid var(--ai-line); border-radius: 999px; background: transparent; color: var(--ai-muted); font-size: .72rem; cursor: pointer; transition: background .15s ease, color .15s ease; }
.nv-ins-acts button:hover:not(:disabled) { background: var(--ai-soft); color: var(--ai-ink); }
.nv-ins-acts button.go { border: 0; background: var(--ai-grad); color: #fff; font-weight: 600; }
.nv-ins-acts button.go:hover:not(:disabled) { background: var(--ai-grad-hover, var(--ai-grad)); color: #fff; }
.nv-ins-acts button.x { margin-left: auto; padding: 3px 6px; border: 0; }
.nv-ins-acts button:disabled { opacity: .55; cursor: default; }
.nv-ins-more { display: block; width: 100%; margin-top: 2px; padding: 5px; border: 0; border-radius: 8px; background: transparent; color: var(--ai-accent-ink); font-size: .74rem; font-weight: 600; cursor: pointer; }
.nv-ins-more:hover { background: var(--ai-card); }
.nv-hints { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 2px; }
.nv-scn { margin-top: 10px; padding: 12px; border: 1px solid var(--ai-accent-line); border-radius: 12px; background: var(--ai-card); font-size: .8rem; }
.nv-scn-head { display: flex; align-items: center; gap: 6px; margin-bottom: 8px; color: var(--ai-accent-ink); }
.nv-scn-head small { margin-left: auto; color: var(--ai-muted); font-size: .74rem; text-align: right; }
.nv-scn-knobs { display: grid; gap: 6px; margin-bottom: 10px; }
.nv-scn-knobs label { display: grid; grid-template-columns: 104px minmax(0, 1fr) 56px; align-items: center; gap: 8px; color: var(--ai-muted); }
.nv-scn-knobs input { width: 100%; accent-color: var(--ai-accent); }
.nv-scn-knobs output { color: var(--ai-ink); font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; }
.nv-scn-scroll { overflow-x: auto; }
.nv-scn table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.nv-scn th, .nv-scn td { padding: 5px 8px; border-bottom: 1px solid var(--ai-line); text-align: right; white-space: nowrap; }
.nv-scn th:first-child { text-align: left; font-weight: 600; max-width: 180px; overflow: hidden; text-overflow: ellipsis; }
.nv-scn thead th { color: var(--ai-muted); font-weight: 500; font-size: .72rem; }
.nv-scn td.up { color: var(--ai-ok); } .nv-scn td.down { color: var(--ai-bad); }
.nv-scn-even { margin: 8px 0 0; color: var(--ai-ink); }
.nv-scn-more { margin-top: 8px; color: var(--ai-muted); }
.nv-scn-more summary { cursor: pointer; font-weight: 600; }
.nv-scn-more ul { margin: 6px 0 0; padding-left: 18px; }
.nv-evidence { margin-top: 8px; border: 1px solid var(--ai-line); border-radius: 10px; background: var(--ai-soft); font-size: .78rem; }
.nv-evidence > summary { display: flex; align-items: center; gap: 6px; padding: 6px 10px; color: var(--ai-muted); font-weight: 600; cursor: pointer; list-style: none; }
.nv-evidence > summary::-webkit-details-marker { display: none; }
.nv-evidence > summary em { color: var(--ai-faint); font-style: normal; font-weight: 500; }
.nv-evidence > summary:hover { color: var(--ai-ink); }
.nv-evidence > summary:focus-visible { outline: 2px solid var(--ai-accent-line); outline-offset: 2px; border-radius: 10px; }
.nv-evidence[open] > summary { border-bottom: 1px solid var(--ai-line); }
.nv-evidence ul { display: flex; flex-direction: column; gap: 8px; margin: 0; padding: 8px 10px; list-style: none; }
.nv-evidence li { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.nv-evidence li + li { padding-top: 8px; border-top: 1px dashed var(--ai-line); }
.nv-ev-head { display: flex; align-items: baseline; gap: 8px; }
.nv-ev-head b { color: var(--ai-ink); font-weight: 600; }
.nv-ev-head time { margin-left: auto; color: var(--ai-faint); font-variant-numeric: tabular-nums; }
.nv-ev-method { margin: 0; color: var(--ai-muted); overflow-wrap: anywhere; }
.nv-ev-records { display: flex; flex-wrap: wrap; gap: 4px 8px; }
.nv-ev-records small { color: var(--ai-faint); }
.nv-ev-note { display: flex; align-items: flex-start; gap: 5px; margin: 0; color: var(--ai-warn); }
.nv-ev-note svg { flex: none; margin-top: 2px; }
.nv-hints button { display: inline-flex; align-items: center; gap: 5px; }
.nv-hints button.warning { border-color: rgba(217,119,6,.4); color: var(--ai-warn); }
.nv-hints button.urgent { border-color: rgba(220,38,38,.4); color: var(--ai-bad); }
.nv-hints button:disabled { cursor: default; opacity: .9; transform: none; }
@media (prefers-reduced-motion: reduce) { .nv-badge, .nv-ins, .nv-brief-asks button, .nv-hints button { animation: none; transition: none; } }

/* Chats shared with you */
.nv-readonly { padding: 10px 16px 14px; border-top: 1px solid var(--ai-line); }
.nv-page .nv-readonly { padding: 12px 24px 16px; }
.nv-readonly .nv-column { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.nv-readonly p { display: flex; align-items: center; gap: 8px; margin: 0; color: var(--ai-muted); font-size: .82rem; }
.nv-readonly button { padding: 8px 14px; border: 0; border-radius: 999px; background: var(--ai-ink); color: var(--ai-card); font-size: .8rem; font-weight: 600; cursor: pointer; }
.nv-menu-note { margin: 2px 10px 4px; color: var(--ai-faint); font-size: .72rem; }
</style>
