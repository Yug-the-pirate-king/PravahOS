from django.urls import path
from courier import views_api, views_pages


urlpatterns = [
    # PWA & Mobile Screens
    path("mobile-login", views_pages.mobile_login_page, name="mobile_login"),
    path("book", views_pages.book_page, name="mobile_book"),
    path("driver", views_pages.driver_page, name="mobile_driver"),
    path("hub", views_pages.hub_page, name="mobile_hub"),
    path("exceptions", views_pages.exceptions_page, name="mobile_exceptions"),
    path("finance", views_pages.finance_page, name="mobile_finance"),
    path("dashboard", views_pages.dashboard_page, name="mobile_dashboard"),
    path("demo", views_pages.demo_console_page, name="demo_console"),
    path("s/<str:opaque_token>", views_pages.role_aware_scan_landing, name="scan_landing"),
    path("handshake/<str:handshake_token>", views_pages.receiver_handshake_page, name="handshake_page"),
    path("sw.js", views_pages.service_worker, name="service_worker"),
    path("manifest.webmanifest", views_pages.webmanifest, name="webmanifest"),

    # REST API v1
    path("api/v1/healthz", views_api.healthz),
    path("api/v1/openapi.json", views_api.openapi_spec),
    path("api/v1/docs", views_pages.api_docs_page),

    path("api/v1/auth/login", views_api.auth_login),
    path("api/v1/auth/demo-switch", views_api.auth_demo_switch),
    path("api/v1/auth/logout", views_api.auth_logout),
    path("api/v1/auth/me", views_api.auth_me),
    path("api/v1/auth/language", views_api.auth_language),

    path("api/v1/shipments/hubs", views_api.list_hubs),
    path("api/v1/shipments/quote", views_api.quote_shipment),
    path("api/v1/shipments/manifest/<str:manifest_code>/labels.pdf", views_api.bulk_manifest_labels),
    path("api/v1/shipments", views_api.shipments_collection),
    path("api/v1/shipments/<str:key>/qr.svg", views_api.shipment_qr_svg),
    path("api/v1/shipments/<str:key>/barcode.svg", views_api.shipment_barcode_svg),
    path("api/v1/shipments/<str:key>/label", views_api.shipment_label),
    path("api/v1/shipments/<str:key>/receipt", views_api.shipment_receipt),

    path("api/v1/scans/context/<str:token>", views_api.scan_context),
    path("api/v1/scans/record", views_api.record_scan),
    path("api/v1/scans/bulk", views_api.bulk_scan),

    path("api/v1/delivery/otp/status/<str:key>", views_api.otp_delivery_status),
    path("api/v1/delivery/otp/request", views_api.request_otp),
    path("api/v1/delivery/driver/confirm-otp", views_api.driver_confirm_otp),
    path("api/v1/delivery/receiver/<str:opaque_token>/confirm-otp", views_api.receiver_confirm_otp),
    path("api/v1/delivery/handshake/issue/<str:key>", views_api.issue_handshake_qr),
    path("api/v1/delivery/handshake/<str:handshake_token>/qr.svg", views_api.handshake_qr_svg),
    path("api/v1/delivery/handshake/<str:handshake_token>/confirm", views_api.confirm_handshake),
    path("api/v1/delivery/driver/fallback-epod", views_api.driver_fallback_epod),
    path("api/v1/delivery/driver/failed", views_api.driver_failed_delivery),
    path("api/v1/delivery/<str:key>/pod.pdf", views_api.download_pod_pdf),

    path("api/v1/tracking/<str:opaque_token>/stream", views_api.tracking_sse),
    path("api/v1/tracking/<str:key>/report-problem", views_api.report_problem),
    path("api/v1/tracking/<str:key>", views_api.public_tracking_json),

    path("api/v1/hub/manifests", views_api.manifests_collection),
    path("api/v1/hub/manifests/<str:manifest_code>/reconcile-arrival", views_api.reconcile_manifest_arrival),
    path("api/v1/hub/alerts/scan-gaps", views_api.scan_gap_alerts),

    path("api/v1/exceptions", views_api.exceptions_collection),
    path("api/v1/exceptions/claims", views_api.create_claim),
    path("api/v1/exceptions/<str:ticket_code>", views_api.exception_update),

    path("api/v1/finance/pnl", views_api.finance_pnl),
    path("api/v1/finance/manifests/allocate-cost", views_api.allocate_manifest_cost),
    path("api/v1/finance/cod", views_api.finance_cod),
    path("api/v1/finance/cod/reconcile", views_api.reconcile_cod),
    path("api/v1/finance/export", views_api.finance_export),

    path("api/v1/kpis/summary", views_api.kpi_summary),
    path("api/v1/kpis/demo-route-plan", views_api.demo_route_plan),

    path("api/v1/media/<path:file_key>", views_api.signed_media),
    path("api/v1/demo/inbox", views_api.demo_inbox),
    path("api/v1/demo/live-events", views_api.demo_live_events),
    path("api/v1/demo/events/stream", views_api.demo_events_stream),
    path("api/v1/demo/reset", views_api.demo_reset),
    path("api/v1/demo/checklist", views_api.demo_checklist),
]
