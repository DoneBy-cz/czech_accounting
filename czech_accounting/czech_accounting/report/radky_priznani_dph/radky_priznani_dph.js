// Copyright (c) 2026, DoneBy s.r.o. and contributors
// For license information, see license.txt

frappe.query_reports["Radky priznani DPH"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "period",
			label: __("VAT Period (YYYY-MM)"),
			fieldtype: "Data",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1).slice(0, 7),
			reqd: 1,
		},
		{
			fieldname: "details",
			label: __("Show documents"),
			fieldtype: "Check",
		},
	],
	onload(report) {
		// EPO XML of the period for upload to the tax portal; the server builds it from the same invoices as this report.
		const download = (method) => {
			const { company, period } = report.get_values() || {};
			if (!company || !period) return;
			open_url_post(`/api/method/czech_accounting.vat.filing.${method}`, { company, period });
		};
		report.page.add_inner_button(__("Download VAT return XML"), () => download("download_vat_return"));
		report.page.add_inner_button(__("Download control statement XML"), () => download("download_control_statement"));
		// The issued invoices of the same period for an accountant who keeps the books in Pohoda.
		report.page.add_inner_button(__("Download issued invoices for Pohoda"), () => {
			const { company, period } = report.get_values() || {};
			if (company && period) download_for_pohoda(company, period);
		});
	},
};

// Downloads the file at once, or first shows which invoices will be missing and which were cancelled.
async function download_for_pohoda(company, period) {
	const method = "czech_accounting.pohoda.export";
	const { message } = await frappe.call({ method: `${method}.check`, args: { company, period }, freeze: true });
	const { count, skipped, cancelled } = message;
	const numbers = (rows) => JSON.stringify(rows.map((row) => row.invoice));
	const args = { company, period, confirmed: numbers(skipped), cancelled: numbers(cancelled) };
	const download = async () => {
		// An invoice may have changed since the list was made. A refused call shows the reason and keeps the report open.
		await frappe.call({ method: `${method}.verify`, args, freeze: true });
		open_url_post(`/api/method/${method}.download`, args);
	};
	if (!skipped.length && !cancelled.length) return download();

	const list = (rows) => `<ul>${rows.map((row) => `<li>${frappe.utils.escape_html(row)}</li>`).join("")}</ul>`;
	let html = "";
	if (skipped.length) {
		html += `<p>${__("These invoices will not be in the file, enter them in Pohoda by hand if they belong there:")}</p>`;
		html += list(skipped.map((row) => `${row.invoice}: ${row.reason}`));
	}
	if (cancelled.length) {
		html += `<p>${__("These invoices were cancelled. If Pohoda already has them from an earlier import, correct them there by hand, otherwise they will be booked twice:")}</p>`;
		html += list(cancelled.map((row) => (row.replaced_by ? __("{0}, replaced by {1}", [row.invoice, row.replaced_by]) : row.invoice)));
	}
	const title = __("Pohoda export");
	if (!count) return frappe.msgprint({ title, message: html + `<p>${__("There is no issued invoice to export in this period.")}</p>` });
	frappe.warn(title, html, download, __("Download the other invoices ({0})", [count]));
}
