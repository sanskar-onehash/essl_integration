frappe.ui.form.on("ESSL Punch Receipt", {
  refresh(frm) {
    if (["Pending", "Needs Review"].includes(frm.doc.state))
      frm.add_custom_button(__("Retry"), async () => {
        await frappe.call({
          method: "essl_integration.sync.retry",
          args: { receipt: frm.doc.name },
        });
        frm.reload_doc();
      });
  },
});
frappe.ui.form.on("ESSL Punch Receipt", {
  refresh(frm) {
    if (
      frm.doc.state !== "Needs Review" ||
      frm.doc.employee ||
      !["ESSL Manager", "System Manager"].some((r) =>
        frappe.user_roles.includes(r)
      )
    )
      return;
    frm.add_custom_button(__("Match Employee"), async () => {
      const { message } = await frappe.db.get_value(
        "ESSL Device",
        frm.doc.device,
        "connection"
      );
      frappe.prompt(
        [
          {
            fieldname: "employee_name",
            label: __("Employee"),
            fieldtype: "Link",
            options: "Employee",
            reqd: 1,
            description: __(
              "The selected Employee’s Attendance Device ID will be set to {0}.",
              [frappe.utils.escape_html(frm.doc.source_code)]
            ),
            get_query: () => ({
              query: "essl_integration.masters.candidates",
              filters: { connection: message.connection },
            }),
          },
        ],
        async (values) => {
          await frappe.call({
            method: "essl_integration.masters.match_receipt",
            args: { receipt: frm.doc.name, ...values },
          });
          frappe.show_alert(
            __("Employee mapped. Retry the punch to process it.")
          );
          frm.reload_doc();
        },
        __("Match Employee"),
        __("Confirm match")
      );
    });
  },
});
