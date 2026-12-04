// Copyright (c) 2026, Auriga IT and contributors
// For license information, please see license.txt

frappe.pages["gate-pass-dashboard"].on_page_load = (wrapper) => {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Gate Pass Dashboard"),
		single_column: true,
	});
	$(wrapper).addClass("gate-dash-page");
	wrapper.dashboard = new GatePassDashboard(page);
};

frappe.pages["gate-pass-dashboard"].on_page_show = (wrapper) => {
	wrapper.dashboard && wrapper.dashboard.refresh();
};

const GD_METHOD = "gate_pass_management.gate_pass_management.page.gate_pass_dashboard.gate_pass_dashboard";
const GD_STATUS = {
	"At Gate": "var(--gd-violet)",
	Inside: "var(--gd-blue)",
	"Partially Processed": "var(--gd-amber)",
	Completed: "var(--gd-green)",
	"Pending Return": "var(--gd-aqua)",
	"Partially Returned": "var(--gd-orange)",
	Returned: "var(--gd-teal)",
	"Overdue Return": "var(--gd-red)",
	Closed: "var(--gd-grey)",
};
// the same bands as the Pending Gate Passes and Pending Returnable reports
const GD_WAITING = [
	["0-1", 1],
	["2-3", 3],
	["4-7", 7],
	["7+", Infinity],
];
const GD_LATE = [
	["Not Due", 0],
	["1-7", 7],
	["8-30", 30],
	["31-90", 90],
	["90+", Infinity],
];

class GatePassDashboard {
	constructor(page) {
		this.page = page;
		this.$root = $('<div class="gate-dash"></div>').appendTo(page.body);
		this.make_filters();
		page.set_primary_action(__("Refresh"), () => this.refresh(), "refresh");
		this.$root.on("click", "[data-drill]", (e) => {
			e.preventDefault();
			this.open_drill(this.drills[$(e.currentTarget).attr("data-drill")]);
		});
		this.$root.on("click", "[data-export]", (e) => {
			this.export(this.drills[$(e.currentTarget).attr("data-export")]);
		});
		this.$root.on("click", ".gd-drawer-mask, [data-close]", () => this.close_drill());
		$(document).on("keydown.gate_pass_dashboard", (e) => e.key === "Escape" && this.close_drill());
		this.refresh();
	}

	make_filters() {
		const change = () => this.ready && this.refresh();
		const add = (df) => this.page.add_field({ ...df, change });
		const link = (fieldname, options, label) =>
			add({ fieldname, fieldtype: "Link", options, label });
		this.fields = {
			company: link("company", "Company", __("Company")),
			location: link("location", "Gate Pass Location", __("Location")),
			gate: link("gate", "Gate", __("Gate")),
			direction: add({
				fieldname: "direction",
				fieldtype: "Select",
				label: __("Direction"),
				options: ["", "In", "Out"],
			}),
			purpose: link("purpose", "Gate Pass Purpose", __("Purpose")),
			from_date: add({ fieldname: "from_date", fieldtype: "Date", label: __("Posting From") }),
			to_date: add({ fieldname: "to_date", fieldtype: "Date", label: __("Posting To") }),
		};
		const today = frappe.datetime.get_today();
		this.fields.from_date.set_input(frappe.datetime.add_days(today, -29));
		this.fields.to_date.set_input(today);
		this.ready = true;
	}

	refresh() {
		const filters = {};
		Object.entries(this.fields).forEach(([key, field]) => {
			const value = field.get_value();
			if (value) filters[key] = value;
		});
		const ticket = (this.ticket = (this.ticket || 0) + 1);
		frappe.call({ method: `${GD_METHOD}.get_data`, args: { filters } }).then(({ message }) => {
			// a newer filter change wins over a slower earlier response
			if (ticket !== this.ticket || !message) return;
			this.data = message;
			this.render();
		});
	}

	// ------------------------------------------------------------------ helpers
	esc(value) {
		return frappe.utils.escape_html(String(value ?? ""));
	}
	num(value) {
		const rounded = Math.round((value || 0) * 100) / 100;
		return format_number(rounded, null, Number.isInteger(rounded) ? 0 : 2);
	}
	money(value) {
		return format_currency(value || 0, this.data.currency, 0);
	}
	date(value) {
		return value ? frappe.datetime.str_to_user(value) : "";
	}
	doc_link(doctype, name) {
		return doctype && name
			? `<a href="${frappe.utils.get_form_link(doctype, name)}">${this.esc(name)}</a>`
			: "";
	}
	party(row) {
		return row.party_name || row.party || __("Unassigned");
	}
	badge(label) {
		return `<span class="gd-badge"><span class="gd-dot" style="background:${
			GD_STATUS[label] || "var(--gd-grey)"
		}"></span>${this.esc(__(label))}</span>`;
	}
	group_by(rows, key) {
		const out = new Map();
		rows.forEach((row) => {
			const k = key(row);
			if (!out.has(k)) out.set(k, []);
			out.get(k).push(row);
		});
		return out;
	}
	sum(rows, field) {
		return rows.reduce((total, row) => total + (row[field] || 0), 0);
	}
	drill(title, kind, rows) {
		const id = `d${Object.keys(this.drills).length}`;
		this.drills[id] = { title, kind, rows };
		return id;
	}
	figure(title, kind, rows, text) {
		return `<button class="gd-link" data-drill="${this.drill(title, kind, rows)}">${
			text ?? this.num(rows.length)
		}</button>`;
	}
	band(bands, value) {
		return bands.find(([, upto]) => value <= upto)[0];
	}

	// ------------------------------------------------------------------ columns
	// a column marked with a feature is left out while that feature is off
	columns(kind) {
		return this.all_columns(kind).filter((c) => !c.feature || this.data.features[c.feature]);
	}

	all_columns(kind) {
		const text = (label, value) => ({ label, html: (r) => this.esc(value(r)), value });
		const date = (label, field) => ({
			label,
			html: (r) => this.date(r[field]),
			value: (r) => r[field] || "",
		});
		const link = (label, doctype, field) => ({
			label,
			html: (r) => this.doc_link(typeof doctype === "function" ? doctype(r) : doctype, r[field]),
			value: (r) => r[field] || "",
		});
		const number = (label, field, format = "num", total = true) => ({
			label,
			num: true,
			total,
			format,
			html: (r) => this[format](r[field]),
			value: (r) => r[field] || 0,
		});

		if (kind === "locations" || kind === "parties") return this.summary_columns(kind);

		if (kind === "lines") {
			return [
				link(__("Gate Pass"), "Gate Pass", "parent"),
				date(__("Posting Date"), "posting_date"),
				text(__("Direction"), (r) => __(r.direction || "")),
				text(__("Party"), (r) => this.party(r)),
				text(__("Location"), (r) => r.location || __("Unassigned")),
				link(__("Item"), "Item", "item_code"),
				text(__("Reason"), (r) => r.discrepancy_reason || __("Unassigned")),
				text(__("UOM"), (r) => r.uom || ""),
				number(__("Passed"), "qty"),
				number(__("Short"), "shortage_qty"),
				number(__("Damaged"), "damaged_qty"),
				number(__("Rejected"), "rejected_qty"),
				number(__("Affected"), "affected_qty"),
				{ ...number(__("Value"), "affected_value", "money"), feature: "valuation" },
			];
		}

		const base = [
			link(__("Gate Pass"), "Gate Pass", "name"),
			date(__("Posting Date"), "posting_date"),
			text(__("Direction"), (r) => __(r.direction || "")),
			text(__("Party"), (r) => this.party(r)),
			text(__("Location"), (r) => r.location || __("Unassigned")),
			{
				label: __("Source"),
				html: (r) =>
					r.is_multi_source
						? this.esc(__("Several documents"))
						: this.doc_link(r.source_doctype, r.source_document),
				value: (r) => (r.is_multi_source ? __("Several documents") : r.source_document || ""),
			},
		];
		const status = {
			label: __("Status"),
			html: (r) => this.badge(r.status),
			value: (r) => r.status,
		};
		if (kind === "awaiting") {
			return [
				...base,
				number(__("Age (Days)"), "age_days", "num", false),
				number(__("Qty"), "total_qty"),
				number(__("Still Pending"), "pending_qty"),
				{ ...number(__("Value"), "total_amount", "money"), feature: "valuation" },
				status,
			];
		}
		if (kind === "returns") {
			return [
				...base,
				date(__("Due Back"), "expected_return_date"),
				number(__("Days Overdue"), "overdue_days", "num", false),
				number(__("Sent"), "total_qty"),
				number(__("Still Out"), "outstanding_qty"),
				{ ...number(__("Value"), "total_amount", "money"), feature: "valuation" },
				status,
			];
		}
		return [
			...base,
			text(__("Purpose"), (r) => r.purpose || __("Unassigned")),
			text(__("Vehicle"), (r) => r.vehicle_number || ""),
			number(__("Qty"), "total_qty"),
			{ ...number(__("Value"), "total_amount", "money"), feature: "valuation" },
			status,
		];
	}

	summary_columns(kind) {
		const first = kind === "locations" ? __("Location") : __("Party");
		const figure = (label, field, rows_kind) => ({
			label,
			num: true,
			total: true,
			html: (r) => this.figure(`${r.label}: ${label}`, rows_kind, r[field]),
			value: (r) => r[field].length,
			all: (rows) =>
				this.figure(
					`${__("Total")}: ${label}`,
					rows_kind,
					rows.flatMap((r) => r[field])
				),
		});
		return [
			{ label: first, html: (r) => this.esc(r.label), value: (r) => r.label },
			figure(__("Awaiting Receipt"), "awaiting", "awaiting"),
			figure(__("Inside Or At Gate"), "inside", "passes"),
			{ ...figure(__("Returnables Out"), "returnable_out", "returns"), feature: "returnable" },
			{ ...figure(__("Overdue Returns"), "overdue", "returns"), feature: "returnable" },
			figure(__("Passes In"), "in", "passes"),
			figure(__("Passes Out"), "out", "passes"),
			{ ...figure(__("With Discrepancy"), "discrepancy", "passes"), feature: "discrepancy" },
			{
				label: __("Value Moved"),
				feature: "valuation",
				num: true,
				total: true,
				format: "money",
				html: (r) => this.money(r.value),
				value: (r) => r.value,
			},
		];
	}

	summarise(passes, key) {
		return [...this.group_by(passes, key)]
			.map(([label, rows]) => {
				const where = (test) => rows.filter(test);
				const moved = where((p) => p.moved);
				return {
					label,
					awaiting: where((p) => p.awaiting),
					inside: where((p) => p.inside),
					returnable_out: where((p) => p.returnable_out),
					overdue: where((p) => p.overdue),
					in: moved.filter((p) => p.direction === "In"),
					out: moved.filter((p) => p.direction === "Out"),
					discrepancy: where((p) => p.discrepancy),
					value: this.sum(moved, "total_amount"),
				};
			})
			.filter((g) =>
				// a group with nothing in any column on show would be a row of zeros
				["awaiting", "inside", "in", "out"]
					.concat(this.data.features.returnable ? ["returnable_out"] : [])
					.some((f) => g[f].length)
			)
			.sort((a, b) => b.in.length + b.out.length - (a.in.length + a.out.length));
	}

	table(kind, rows) {
		if (!rows.length)
			return `<div class="gd-empty">${__("Nothing to show for these filters.")}</div>`;
		const columns = this.columns(kind);
		const head = columns
			.map((c) => `<th class="${c.num ? "gd-num" : ""}">${c.label}</th>`)
			.join("");
		const body = rows
			.map(
				(r) =>
					`<tr>${columns
						.map((c) => `<td class="${c.num ? "gd-num" : ""}">${c.html(r)}</td>`)
						.join("")}</tr>`
			)
			.join("");
		const foot = columns
			.map((c, i) => {
				if (i === 0) return `<td>${__("Total")} (${this.num(rows.length)})</td>`;
				if (!c.total) return "<td></td>";
				const value = c.all
					? c.all(rows)
					: this[c.format || "num"](rows.reduce((t, r) => t + c.value(r), 0));
				return `<td class="gd-num">${value}</td>`;
			})
			.join("");
		return `<div class="gd-scroll"><table class="gd-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody><tfoot><tr>${foot}</tr></tfoot></table></div>`;
	}

	exporter(title, kind, rows) {
		if (!this.data.can_export || !rows.length) return "";
		return `<button class="btn btn-xs btn-default" data-export="${this.drill(
			title,
			kind,
			rows
		)}">${__("Export Excel")}</button>`;
	}

	panel(title, subtitle, body, { wide, kind, rows } = {}) {
		return `<section class="gd-panel ${wide ? "gd-wide" : ""}">
			<div class="gd-panel-head"><div><h3 class="gd-title">${title}</h3><div class="gd-sub">${subtitle}</div></div>${
				rows ? this.exporter(title, kind, rows) : ""
			}</div>
			${body}
		</section>`;
	}

	// ------------------------------------------------------------------ render
	render() {
		const { passes, lines } = this.data;
		this.drills = {};
		const where = (flag) => passes.filter((p) => p[flag]);
		const awaiting = where("awaiting").sort((a, b) => b.age_days - a.age_days);
		const inside = where("inside");
		const returnable = where("returnable_out").sort((a, b) => b.overdue_days - a.overdue_days);
		const overdue = returnable.filter((p) => p.overdue);
		const drafts = where("draft");
		const moved = where("moved");
		const inward = moved.filter((p) => p.direction === "In");
		const outward = moved.filter((p) => p.direction === "Out");
		const discrepancy = where("discrepancy");
		const exceptions = where("compliance_exception");
		const cancelled = where("cancelled");

		const kpi = (label, value, sub, accent, ink, kind, rows) =>
			`<button class="gd-kpi" style="--accent:${accent};--accent-ink:${ink}" data-drill="${this.drill(
				label,
				kind,
				rows
			)}">
				<div class="gd-kpi-label">${label}</div><div class="gd-kpi-value">${value}</div><div class="gd-kpi-sub">${sub}</div>
			</button>`;

		const { returnable: returns_on, discrepancy: discrepancy_on } = this.data.features;
		const { compliance, valuation } = this.data.features;

		const now = [
			kpi(
				__("Awaiting Receipt"),
				this.num(awaiting.length),
				__("{0} older than 3 days", [this.num(awaiting.filter((p) => p.age_days > 3).length)]),
				"var(--gd-orange)",
				"#a8461f",
				"awaiting",
				awaiting
			),
			kpi(
				__("Inside Or At Gate"),
				this.num(inside.length),
				__("{0} in, {1} out", [
					this.num(inside.filter((p) => p.direction === "In").length),
					this.num(inside.filter((p) => p.direction === "Out").length),
				]),
				"var(--gd-blue)",
				"#1d5ba6",
				"passes",
				inside
			),
			returns_on &&
				kpi(
					__("Returnables Out"),
					this.num(returnable.length),
					__("{0} qty not back yet", [this.num(this.sum(returnable, "outstanding_qty"))]),
					"var(--gd-aqua)",
					"#0f7752",
					"returns",
					returnable
				),
			returns_on &&
				kpi(
					__("Overdue Returns"),
					this.num(overdue.length),
					overdue.length
						? __("oldest {0} days late", [this.num(overdue[0].overdue_days)])
						: __("nothing past its due date"),
					"var(--gd-red)",
					"#a92a2a",
					"returns",
					overdue
				),
			kpi(
				__("Open Drafts"),
				this.num(drafts.length),
				compliance
					? __("{0} waiting on compliance", [
							this.num(drafts.filter((p) => p.compliance_status === "Pending").length),
					  ])
					: __("not submitted yet"),
				"var(--gd-violet)",
				"#4a3aa7",
				"passes",
				drafts
			),
		].filter(Boolean);

		const movement = (label, rows, accent, ink) => {
			const qty = this.num(this.sum(rows, "total_qty"));
			const sub = valuation
				? __("{0} qty, {1}", [qty, this.money(this.sum(rows, "total_amount"))])
				: __("{0} qty", [qty]);
			return kpi(label, this.num(rows.length), sub, accent, ink, "passes", rows);
		};

		const period = [
			movement(__("Passes In"), inward, "var(--gd-green)", "#087a08"),
			movement(__("Passes Out"), outward, "var(--gd-blue)", "#1d5ba6"),
			discrepancy_on &&
				kpi(
					__("With Discrepancy"),
					this.num(discrepancy.length),
					valuation
						? __("{0} short, damaged or rejected", [
								this.money(this.sum(lines, "affected_value")),
						  ])
						: __("{0} qty short, damaged or rejected", [
								this.num(this.sum(lines, "affected_qty")),
						  ]),
					"var(--gd-red)",
					"#a92a2a",
					"passes",
					discrepancy
				),
			compliance &&
				kpi(
					__("Compliance Exceptions"),
					this.num(exceptions.length),
					__("{0} released by override", [
						this.num(exceptions.filter((p) => p.compliance_override_by).length),
					]),
					"var(--gd-amber)",
					"#8f6200",
					"passes",
					exceptions
				),
			kpi(
				__("Cancelled"),
				this.num(cancelled.length),
				__("of {0} passes raised", [this.num(passes.filter((p) => p.in_period).length)]),
				"var(--gd-grey)",
				"#52514e",
				"passes",
				cancelled
			),
		].filter(Boolean);

		const locations = this.summarise(passes, (p) => p.location || __("Unassigned"));
		const parties = this.summarise(passes, (p) => this.party(p));
		const range = `${this.date(this.data.from_date)} – ${this.date(this.data.to_date)}`;
		const note = [
			__("As of {0}.", [this.date(this.data.as_of)]),
			valuation
				? __("Values are quantity × the rate on the pass, with no currency conversion.")
				: "",
			__("Click any figure to see the records behind it."),
		]
			.filter(Boolean)
			.join(" ");
		const summary_note = __("The first {0} figures are right now, the rest are the period", [
			returns_on ? 4 : 2,
		]);
		const row = (cards) =>
			`<div class="gd-kpis" style="--gd-count:${cards.length}">${cards.join("")}</div>`;

		this.$root.html(`
			<div class="gd-note">${note}</div>
			<h2 class="gd-section">${__("Right Now")}</h2>
			<div class="gd-sub">${__("Open passes of any date. The date filters do not apply here.")}</div>
			${row(now)}
			<h2 class="gd-section">${__("Selected Period")}</h2>
			<div class="gd-sub">${__("By Posting Date, {0}", [range])}</div>
			${row(period)}
			<div class="gd-grid">
				${this.panel(
					__("Movement Trend"),
					__("Submitted passes in the period, in and out"),
					this.trend_chart(moved),
					{ wide: true, kind: "passes", rows: moved }
				)}
				${this.panel(
					__("Passes By Status"),
					__("Where the period's submitted passes stand today"),
					this.donut(moved),
					{ kind: "passes", rows: moved }
				)}
				${this.panel(
					__("Passes By Purpose"),
					__("Submitted passes in the period"),
					this.purpose_chart(moved),
					{ kind: "passes", rows: moved }
				)}
				${this.panel(
					__("Receipt Waiting Time"),
					__("Right now: days since the posting date, passes with no receipt yet"),
					this.band_chart(awaiting, GD_WAITING, "age_days", "awaiting", "var(--gd-orange)"),
					{ wide: !returns_on, kind: "awaiting", rows: awaiting }
				)}
				${
					returns_on
						? this.panel(
								__("Return Delay"),
								__("Right now: days past the due date, returnables still out"),
								this.band_chart(returnable, GD_LATE, "overdue_days", "returns", "var(--gd-aqua)"),
								{ kind: "returns", rows: returnable }
						  )
						: ""
				}
				${
					discrepancy_on
						? this.panel(
								__("Discrepancy By Reason"),
								valuation
									? __("Value short, damaged or rejected on the period's passes")
									: __("Quantity short, damaged or rejected on the period's passes"),
								this.reason_chart(lines),
								{ wide: true, kind: "lines", rows: lines }
						  )
						: ""
				}
				${this.panel(__("Location Summary"), summary_note, this.table("locations", locations), {
					wide: true,
					kind: "locations",
					rows: locations,
				})}
				${this.panel(__("Party Summary"), summary_note, this.table("parties", parties), {
					wide: true,
					kind: "parties",
					rows: parties,
				})}
				${this.panel(
					__("Awaiting Receipt"),
					__("Right now, oldest first"),
					this.table("awaiting", awaiting),
					{ wide: true, kind: "awaiting", rows: awaiting }
				)}
				${
					returns_on
						? this.panel(
								__("Returnables Still Out"),
								__("Right now, most overdue first"),
								this.table("returns", returnable),
								{ wide: true, kind: "returns", rows: returnable }
						  )
						: ""
				}
			</div>
		`);
	}

	total_line(title, kind, rows) {
		return `<div class="gd-total-line">${__("Total")}: ${this.figure(title, kind, rows)}</div>`;
	}

	nothing() {
		return `<div class="gd-empty">${__("Nothing to show for these filters.")}</div>`;
	}

	// one column per day for a short range, per month for a long one, empty periods included
	periods() {
		const start = moment(this.data.from_date);
		const end = moment(this.data.to_date);
		const unit = end.diff(start, "days") < 45 ? "day" : "month";
		const key = unit === "day" ? "YYYY-MM-DD" : "YYYY-MM";
		const label = unit === "day" ? "D MMM" : "MMM YY";
		const out = [];
		for (let at = start.clone().startOf(unit); !at.isAfter(end); at.add(1, unit)) {
			out.push({ key: at.format(key), label: at.format(label) });
		}
		return { key, out };
	}

	trend_chart(moved) {
		if (!moved.length) return this.nothing();
		const { key, out } = this.periods();
		const grouped = this.group_by(moved, (p) => moment(p.posting_date).format(key));
		const max = Math.max(...[...grouped.values()].map((rows) => rows.length));
		const series = [
			["In", "var(--gd-green)"],
			["Out", "var(--gd-blue)"],
		];
		const columns = out
			.map(({ key: k, label }) => {
				const rows = grouped.get(k) || [];
				const segments = series
					.map(([name, color]) => {
						const part = rows.filter((p) => p.direction === name);
						if (!part.length) return "";
						const title = `${label}: ${__(name)}`;
						return `<button class="gd-seg" style="height:${
							(part.length / max) * 120
						}px;background:${color}" title="${this.esc(title)} (${
							part.length
						})" aria-label="${this.esc(title)} ${part.length}" data-drill="${this.drill(
							title,
							"passes",
							part
						)}"></button>`;
					})
					.join("");
				const value = rows.length ? this.figure(label, "passes", rows) : "0";
				return `<div class="gd-col"><div class="gd-col-value">${value}</div><div class="gd-col-stack">${segments}</div><div class="gd-col-label">${label}</div></div>`;
			})
			.join("");
		const legend = series
			.map(
				([name, color]) =>
					`<span class="gd-badge"><span class="gd-dot" style="background:${color}"></span>${__(
						name
					)} ${this.figure(
						__(name),
						"passes",
						moved.filter((p) => p.direction === name)
					)}</span>`
			)
			.join("");
		return `<div class="gd-columns">${columns}</div><div class="gd-legend">${legend}</div>${this.total_line(
			__("All passes in the period"),
			"passes",
			moved
		)}`;
	}

	donut(moved) {
		if (!moved.length) return this.nothing();
		const parts = [...this.group_by(moved, (p) => p.status)].sort((a, b) => b[1].length - a[1].length);
		let angle = -Math.PI / 2;
		const point = (r, a) => `${80 + r * Math.cos(a)} ${80 + r * Math.sin(a)}`;
		const arcs = parts
			.map(([name, rows]) => {
				// a single full ring cannot be drawn as one arc
				const sweep = Math.min((rows.length / moved.length) * Math.PI * 2, Math.PI * 2 - 0.001);
				const start = angle;
				const end = (angle += sweep);
				const large = sweep > Math.PI ? 1 : 0;
				const d = `M ${point(72, start)} A 72 72 0 ${large} 1 ${point(72, end)} L ${point(
					48,
					end
				)} A 48 48 0 ${large} 0 ${point(48, start)} Z`;
				return `<path d="${d}" fill="${
					GD_STATUS[name] || "var(--gd-grey)"
				}" stroke="#fff" stroke-width="2" data-drill="${this.drill(
					__(name),
					"passes",
					rows
				)}"><title>${this.esc(__(name))}: ${rows.length}</title></path>`;
			})
			.join("");
		const legend = parts
			.map(
				([name, rows]) =>
					`<div><span>${this.badge(name)}</span>${this.figure(__(name), "passes", rows)}</div>`
			)
			.join("");
		return `<div class="gd-donut">
			<svg width="160" height="160" viewBox="0 0 160 160" role="img" aria-label="${__("Passes by status")}">${arcs}
				<text x="80" y="82" text-anchor="middle" font-size="26" font-weight="700" fill="var(--gd-ink)">${
					moved.length
				}</text>
				<text x="80" y="99" text-anchor="middle" font-size="11" fill="var(--gd-muted)">${__("passes")}</text>
			</svg>
			<div class="gd-donut-legend">${legend}<div class="gd-total"><span>${__("Total")}</span>${this.figure(
				__("All passes in the period"),
				"passes",
				moved
			)}</div></div>
		</div>`;
	}

	// horizontal bars; `groups` is [label, rows], `series` is [name, colour, test]
	bars(groups, series, kind, measure = (rows) => rows.length, show = (v) => this.num(v)) {
		const max = Math.max(...groups.map(([, rows]) => measure(rows))) || 1;
		return `<div class="gd-bars">${groups
			.map(([label, rows]) => {
				const segments = series
					.map(([name, color, test]) => {
						const part = rows.filter(test);
						if (!part.length || !measure(part)) return "";
						const title = name ? `${label}: ${__(name)}` : label;
						return `<button class="gd-seg" style="width:${
							(measure(part) / max) * 100
						}%;background:${color}" title="${this.esc(title)}" aria-label="${this.esc(
							title
						)}" data-drill="${this.drill(title, kind, part)}"></button>`;
					})
					.join("");
				const total = rows.length
					? this.figure(label, kind, rows, show(measure(rows)))
					: show(0);
				return `<div class="gd-bar-row"><div class="gd-bar-label" title="${this.esc(
					label
				)}">${this.esc(label)}</div><div class="gd-bar">${segments}</div><div class="gd-bar-total">${total}</div></div>`;
			})
			.join("")}</div>`;
	}

	purpose_chart(moved) {
		if (!moved.length) return this.nothing();
		const groups = [...this.group_by(moved, (p) => p.purpose || __("Unassigned"))].sort(
			(a, b) => b[1].length - a[1].length
		);
		return (
			this.bars(
				groups,
				[
					["In", "var(--gd-green)", (p) => p.direction === "In"],
					["Out", "var(--gd-blue)", (p) => p.direction === "Out"],
				],
				"passes"
			) + this.total_line(__("All passes in the period"), "passes", moved)
		);
	}

	band_chart(rows, bands, field, kind, color) {
		if (!rows.length) return this.nothing();
		const groups = bands.map(([name]) => [
			__(name),
			rows.filter((p) => this.band(bands, p[field]) === name),
		]);
		return (
			this.bars(groups, [["", color, () => true]], kind) +
			this.total_line(__("All of them"), kind, rows)
		);
	}

	reason_chart(lines) {
		if (!lines.length) return this.nothing();
		const { valuation } = this.data.features;
		const value = (rows) => this.sum(rows, valuation ? "affected_value" : "affected_qty");
		const show = (v) => (valuation ? this.money(v) : this.num(v));
		const groups = [...this.group_by(lines, (l) => l.discrepancy_reason || __("Unassigned"))].sort(
			(a, b) => value(b[1]) - value(a[1])
		);
		return (
			this.bars(groups, [["", "var(--gd-red)", () => true]], "lines", value, show) +
			`<div class="gd-total-line">${__("Total")}: ${this.figure(
				__("All discrepancy lines"),
				"lines",
				lines,
				show(value(lines))
			)}</div>`
		);
	}

	// ------------------------------------------------------------------ drill and export
	open_drill(drill) {
		if (!drill) return;
		this.close_drill();
		this.$root.append(`
			<div class="gd-drawer-mask"></div>
			<aside class="gd-drawer" role="dialog" aria-label="${this.esc(drill.title)}">
				<div class="gd-panel-head">
					<h3 class="gd-title">${this.esc(drill.title)}</h3>
					<div class="gd-drawer-actions">
						${this.exporter(drill.title, drill.kind, drill.rows)}
						<button class="btn btn-xs btn-default" data-close>${__("Close")}</button>
					</div>
				</div>
				<div class="gd-sub">${__("{0} records", [this.num(drill.rows.length)])}</div>
				${this.table(drill.kind, drill.rows)}
			</aside>`);
	}

	close_drill() {
		this.$root.find(".gd-drawer, .gd-drawer-mask").remove();
	}

	export(drill) {
		if (!drill) return;
		const columns = this.columns(drill.kind);
		open_url_post(`/api/method/${GD_METHOD}.export`, {
			title: drill.title,
			columns: JSON.stringify(columns.map((c) => c.label)),
			rows: JSON.stringify(drill.rows.map((r) => columns.map((c) => c.value(r)))),
		});
	}
}
