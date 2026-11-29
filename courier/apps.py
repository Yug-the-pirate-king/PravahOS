from django.apps import AppConfig


class CourierConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "courier"
    verbose_name = "Mobile Courier & Scan Operations"

    def ready(self):
        import courier.signals  # noqa: F401
