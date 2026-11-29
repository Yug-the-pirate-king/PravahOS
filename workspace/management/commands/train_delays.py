import csv
import io
import random
from datetime import timedelta, date
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from workspace.prediction import import_history, train, FIELDS
from workspace.models import DelayTrainingRow


def demo_csv():
    rng = random.Random(42)
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    existing = DelayTrainingRow.objects.filter(external_id="synthetic-demo-0", is_demo=True).first()
    start = existing.booked_on if existing else date(2024, 1, 1)
    for i in range(200):
        booked = start + timedelta(days=i * 2)
        mode = ["road", "air", "sea"][i % 3]
        duration = {"road": 3, "air": 2, "sea": 12}[mode]
        late = rng.random() < {"road": .25, "air": .1, "sea": .65}[mode]
        promised = booked + timedelta(days=duration)
        delivered = promised + timedelta(days=rng.randint(1, 5) if late else -rng.randint(0, 1))
        writer.writerow([f"synthetic-demo-{i}", booked, promised, delivered, mode, "Mumbai, IN", "Chennai, IN", rng.randint(10, 1000)])
    return stream.getvalue()


class Command(BaseCommand):
    help = "Import a CSV of actual delivery outcomes and train an evaluated delay model, or run a clearly labeled synthetic demo."

    def add_arguments(self, parser):
        parser.add_argument("--csv", type=Path)
        parser.add_argument("--demo", action="store_true")

    def handle(self, *args, **options):
        try:
            if options["demo"] and options["csv"]:
                raise ValueError("Use --csv for real data or --demo for synthetic data, not both.")
            if options["demo"]:
                import_history(demo_csv(), demo=True)
            elif options["csv"]:
                import_history(options["csv"].read_text(encoding="utf-8-sig"))
            model = train(demo=options["demo"])
            self.stdout.write(self.style.SUCCESS(f"Trained {'SYNTHETIC DEMO' if model.is_demo else 'HISTORICAL'} model {model.version}: {model.evaluation}"))
        except (ValueError, OSError) as error:
            raise CommandError(str(error))
