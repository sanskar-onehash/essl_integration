app_name = "essl_integration"
app_title = "eSSL Integration"
app_publisher = "OneHash"
app_description = "Synchronize eSSL punches to Employee Checkin"
app_license = "MIT"
required_apps = ["hrms"]

scheduler_events = {
    "cron": {"* * * * *": ["essl_integration.sync.schedule_devices"]},
}

before_install = "essl_integration.setup.roles"
doctype_list_js = {
    name: "public/js/masters.js" for name in ("ESSL Device", "ESSL User Mapping")
}
scheduler_events["cron"]["*/5 * * * *"] = ["essl_integration.sync.monitor"]
