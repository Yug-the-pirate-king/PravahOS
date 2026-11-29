window.SWIFTSCAN_I18N = {
  en: {
    track_title: "Live Parcel Tracking",
    confirm_received: "Confirm Received (OTP)",
    show_my_qr: "Show My QR",
    download_pod: "Download Tamper-Evident POD",
    report_problem: "Report a Problem",
    offline_queued: "Queued offline — will sync automatically",
    book_shipment: "Book Shipment",
    driver_tasks: "Driver Tasks",
    hub_ops: "Hub Operations",
    bulk_scan: "Bulk Scan Mode"
  },
  hi: {
    track_title: "लाइव पार्सल ट्रैकिंग",
    confirm_received: "प्राप्ति की पुष्टि करें (OTP)",
    show_my_qr: "मेरा QR दिखाएं",
    download_pod: "POD डाउनलोड करें",
    report_problem: "समस्या रिपोर्ट करें",
    offline_queued: "ऑफ़लाइन कतारबद्ध — नेटवर्क आने पर सिंक होगा",
    book_shipment: "शिपमेंट बुक करें",
    driver_tasks: "ड्राइवर कार्य",
    hub_ops: "हब संचालन",
    bulk_scan: "बल्क स्कैन मोड"
  }
};

window.applyI18n = function(lang) {
  const dict = window.SWIFTSCAN_I18N[lang] || window.SWIFTSCAN_I18N.en;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (dict[key]) el.textContent = dict[key];
  });
};
