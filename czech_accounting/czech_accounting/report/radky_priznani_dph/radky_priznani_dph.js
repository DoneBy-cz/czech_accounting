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
		const download = (method, module = "vat.filing") => {
			const { company, period } = report.get_values() || {};
			if (!company || !period) return;
			open_url_post(`/api/method/czech_accounting.${module}.${method}`, { company, period });
		};
		report.page.add_inner_button(__("Download VAT return XML"), () => download("download_vat_return"));
		report.page.add_inner_button(__("Download control statement XML"), () => download("download_control_statement"));
		// The issued invoices of the same period for an accountant who keeps the books in Pohoda.
		report.page.add_inner_button(__("Download issued invoices for Pohoda"), () => download("download", "pohoda.export"));
	},
};
