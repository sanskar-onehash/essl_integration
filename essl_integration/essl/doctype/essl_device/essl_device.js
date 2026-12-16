frappe.ui.form.on("ESSL Device", {
  refresh(frm) {
    if (frm.is_new()) return;
    for (const mode of ["Test", "Preview", "Backfill"])
      frm.add_custom_button(__(mode), () => {
        const date = frappe.datetime.get_today();
        frappe.prompt(
          ["start", "end"].map((k) => ({
            fieldname: k,
            fieldtype: "Datetime",
            label: __(frappe.unscrub(k)),
            reqd: 1,
            description:
              k === "end" && mode === "Preview"
                ? __("Preview up to 48 hours in the device timezone.")
                : undefined,
            default:
              k === "start"
                ? date + " 00:00:00"
                : frappe.datetime.now_datetime(),
          })),
          async (values) => {
            const { message } = await frappe.call({
              method: "essl_integration.sync.action",
              args: { device: frm.doc.name, mode, ...values },
              freeze: true,
            });
            frappe.msgprint({
              title: __(mode),
              message:
                "<pre>" +
                frappe.utils.escape_html(JSON.stringify(message, null, 2)) +
                "</pre>",
            });
            frm.reload_doc();
          },
          __(mode)
        );
      });
  },
});
