function esslUpload(list) {
  if (
    !["System Manager", "ESSL Manager"].some((r) =>
      frappe.user_roles.includes(r)
    )
  )
    return;
  list.page.add_inner_button(__("Upload eSSL Export"), () => {
    const master = list.doctype;
    const dialog = new frappe.ui.Dialog({
      title: __("Upload eSSL Export"),
      fields: [
        {
          fieldname: "connection",
          label: __("Connection"),
          fieldtype: "Link",
          options: "ESSL Connection",
          reqd: 1,
        },
        { fieldname: "file", fieldtype: "HTML" },
      ],
      primary_action_label: __("Match Fields"),
      async primary_action({ connection }) {
        const file = input.files[0];
        if (!file || file.size > 6000000)
          return frappe.msgprint(__("Select a file under 6 MB."));
        const url = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        const args = { master, connection, payload: url.split(",")[1] };
        const call = async (extra) =>
          (
            await frappe.call({
              method: "essl_integration.masters.upload",
              args: { ...args, ...extra },
              freeze: true,
            })
          ).message;
        const info = await call({});
        dialog.hide();
        const match = new frappe.ui.Dialog({
          title: __("Match Fields"),
          fields: ["code", "label"].map((k) => ({
            fieldname: k,
            label: k === "code" ? __("Source code") : __("Display name"),
            fieldtype: "Select",
            options: ["", ...info.headers],
            default: info.headers.includes(info.preset[k])
              ? info.preset[k]
              : "",
            reqd: k === "code",
            description: frappe.utils.escape_html(
              info.sample[info.preset[k]] || ""
            ),
          })),
          primary_action_label: __("Preview"),
          async primary_action(mapping) {
            const rows = await call({ mapping });
            match.hide();
            const preview = new frappe.ui.Dialog({
              title: __("Review master import"),
              description:
                master === "ESSL User Mapping"
                  ? __(
                      "Manually resolving a missing match sets the selected Employee’s Attendance Device ID to the eSSL person code."
                    )
                  : "",
              size: "extra-large",
              fields: [
                {
                  fieldtype: "Table",
                  fieldname: "rows",
                  cannot_add_rows: true,
                  cannot_delete_rows: true,
                  data: rows.map((r) => ({
                    ...r,
                    include: r.reason === "Ready",
                  })),
                  fields: [
                    {
                      fieldname: "include",
                      label: __("Import"),
                      fieldtype: "Check",
                      in_list_view: 1,
                    },
                    ...["code", "label", "reason"].map((k) => ({
                      fieldname: k,
                      label: __(frappe.unscrub(k)),
                      fieldtype: "Data",
                      read_only: 1,
                      in_list_view: 1,
                    })),
                    {
                      fieldname: "employee",
                      label: __("Employee"),
                      fieldtype: "Link",
                      options: "Employee",
                      get_query: () => ({
                        query: "essl_integration.masters.candidates",
                        filters: { connection },
                      }),
                      in_list_view: master === "ESSL User Mapping",
                    },
                  ],
                },
              ],
              primary_action_label: __("Import selected"),
              async primary_action() {
                const data = preview.fields_dict.rows.df.data;
                const result = await call({
                  mapping,
                  selected: data.filter((r) => r.include).map((r) => r.index),
                  overrides: Object.fromEntries(
                    data
                      .filter((r) => r.employee)
                      .map((r) => [r.index, r.employee])
                  ),
                });
                const counts = {};
                for (const r of result)
                  counts[r.reason] = (counts[r.reason] || 0) + 1;
                frappe.msgprint(
                  Object.entries(counts)
                    .map(([k, v]) => k + " " + v)
                    .join("<br>")
                );
                preview.hide();
                list.refresh();
              },
            });
            preview.show();
          },
        });
        match.show();
      },
    });
    dialog.show();
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".xls,.xlsx,.csv,.tsv";
    dialog.fields_dict.file.$wrapper.append(input);
  });
  list.page.add_inner_button(__("Download template"), () => {
    const device = list.doctype === "ESSL Device";
    const a = document.createElement("a");
    a.download = device ? "devices.csv" : "employees.csv";
    a.href =
      "data:text/csv;charset=utf-8," +
      encodeURIComponent(
        device
          ? "SerialNumber,DeviceSName\n"
          : "DeviceCode,EmployeeCode,EmployeeName\n"
      );
    a.click();
  });
}
for (const doctype of ["ESSL Device", "ESSL User Mapping"]) {
  frappe.listview_settings[doctype] = { onload: esslUpload };
}
