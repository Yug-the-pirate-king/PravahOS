"""Django signals keeping logistics.Waybill and courier.Parcel synchronized automatically."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from logistics.models import Waybill as ErpWaybill


@receiver(post_save, sender=ErpWaybill)
def sync_erp_waybill_to_courier(sender, instance, created, **kwargs):
    try:
        from courier.bridge import ensure_parcel_for_waybill
        parcel = ensure_parcel_for_waybill(instance)
        status_map = {
            ErpWaybill.Statuses.Created: "BOOKED",
            ErpWaybill.Statuses.Loaded: "BOOKED",
            ErpWaybill.Statuses.Departed: "HUB_OUT",
            ErpWaybill.Statuses.GoodsYardArrived: "HUB_IN",
            ErpWaybill.Statuses.GoodsYardLoaded: "HUB_IN",
            ErpWaybill.Statuses.GoodsYardDeparted: "HUB_OUT",
            ErpWaybill.Statuses.Arrived: "HUB_IN",
            ErpWaybill.Statuses.SignedFor: "DELIVERED",
            ErpWaybill.Statuses.Returned: "RTO_INITIATED",
            ErpWaybill.Statuses.Dropped: "FAILED_DELIVERY",
        }
        mapped = status_map.get(instance.status)
        if mapped and parcel.current_status != mapped:
            parcel.current_status = mapped
            if instance.sign_for_time:
                parcel.delivered_at = instance.sign_for_time
            parcel.save(update_fields=["current_status", "delivered_at", "updated_at"])
    except Exception:
        # Never break core ERP saves if courier tables are not migrated yet
        pass
