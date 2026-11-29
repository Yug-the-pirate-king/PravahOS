"""Train logistic regression on booking-time features; persist safe JSON weights."""
import csv
import io
import math
from datetime import date
from django.db import transaction
from django.utils import timezone
from .models import DelayTrainingRow, DelayModel

FIELDS = ["external_id", "booked_on", "promised_on", "delivered_on", "mode", "origin", "destination", "weight"]


def validate_rows(text, *, demo=False):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or set(FIELDS) - set(reader.fieldnames):
        raise ValueError("CSV needs columns: " + ", ".join(FIELDS))
    rows, ids = [], set()
    for index, row in enumerate(reader, 2):
        if index > 50001: raise ValueError("Import supports at most 50,000 rows.")
        try:
            booked, promised, delivered = (date.fromisoformat(row[field]) for field in FIELDS[1:4])
            weight = float(row["weight"])
            external_id = row["external_id"].strip()
            if not external_id or len(external_id) > 100 or external_id in ids:
                raise ValueError("Row IDs must be unique and at most 100 characters.")
            if not booked <= promised or not booked <= delivered or delivered > timezone.localdate():
                raise ValueError("Dates must follow booking; deliveries cannot be in the future.")
            if row["mode"] not in {"air", "sea", "road"} or not math.isfinite(weight) or weight <= 0 or weight > 1e9:
                raise ValueError("Invalid mode or weight.")
            if any(not row[field].strip() or len(row[field]) > 120 for field in ("origin", "destination")):
                raise ValueError("Origin and destination are required, at most 120 characters.")
            rows.append(dict(external_id=external_id, booked_on=booked, promised_on=promised, delivered_on=delivered,
                mode=row["mode"], origin=row["origin"].strip().lower(), destination=row["destination"].strip().lower(), weight=weight, is_demo=demo))
            ids.add(external_id)
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"CSV row {index}: {error}")
    if not rows: raise ValueError("CSV is empty.")
    return rows


@transaction.atomic
def import_history(text, *, demo=False):
    rows = validate_rows(text, demo=demo)
    # Do not silently modify history already used by a trained model.
    for row in rows:
        existing = DelayTrainingRow.objects.filter(external_id=row["external_id"]).first()
        if existing and any(getattr(existing, k) != v for k, v in row.items()):
            raise ValueError(f"Historical row {row['external_id']} already exists with different data.")
    created = 0
    for row in rows:
        _, new = DelayTrainingRow.objects.get_or_create(external_id=row["external_id"], defaults=row)
        created += int(new)
    return created


def features(row):
    return {"mode=" + row.mode: 1., "origin=" + row.origin.strip().lower(): 1., "destination=" + row.destination.strip().lower(): 1.,
            "planned_days": float((row.promised_on - row.booked_on).days), "log_weight": math.log1p(float(row.weight)), "weekday": float(row.booked_on.weekday())}


def train(*, demo=False):
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, roc_auc_score, accuracy_score
    rows = list(DelayTrainingRow.objects.filter(is_demo=demo).order_by("booked_on", "pk"))
    if len(rows) < 40:
        raise ValueError("Training needs at least 40 completed historical shipments.")
    split = int(len(rows) * .8)
    training, holdout = rows[:split], rows[split:]
    # Ensure no outcomes from the future leak into the chronological holdout.
    cutoff = holdout[0].booked_on
    training = [r for r in training if r.delivered_on < cutoff and r.booked_on < cutoff]
    y_train = [int(r.delivered_on > r.promised_on) for r in training]
    y_test = [int(r.delivered_on > r.promised_on) for r in holdout]
    if len(training) < 25 or min(y_train.count(0), y_train.count(1)) < 5 or len(set(y_test)) != 2:
        raise ValueError("Need chronological training/holdout data with both on-time and late deliveries; at least 5 of each in training.")
    vectorizer = DictVectorizer(sparse=False)
    x_train = vectorizer.fit_transform([features(r) for r in training])
    scaler = StandardScaler()
    x_train = scaler.fit_transform(x_train)
    classifier = LogisticRegression(max_iter=1000, random_state=42)
    classifier.fit(x_train, y_train)
    x_test = scaler.transform(vectorizer.transform([features(r) for r in holdout]))
    probabilities = classifier.predict_proba(x_test)[:, 1]
    baseline = sum(y_train) / len(y_train)
    evaluation = {"holdout_rows": len(holdout), "train_rows": len(training), "split_date": str(cutoff),
        "brier": float(brier_score_loss(y_test, probabilities)), "baseline_brier": float(brier_score_loss(y_test, [baseline] * len(y_test))),
        "auc": float(roc_auc_score(y_test, probabilities)), "accuracy": float(accuracy_score(y_test, probabilities >= .5)),
        "late_rate": baseline, "method": "chronological holdout; training outcomes before cutoff"}
    return DelayModel.objects.create(artifact={"features": list(vectorizer.get_feature_names_out()), "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(), "coef": classifier.coef_[0].tolist(), "intercept": float(classifier.intercept_[0])},
        evaluation=evaluation, trained_rows=len(training), is_demo=demo)


def predict(shipment, *, include_demo=False):
    qs = DelayModel.objects.all()
    model = qs.filter(is_demo=include_demo).first()
    if not model:
        return {"available": False, "reason": "Train a model on completed historical shipments first."}
    if shipment.status in {"delivered", "cancelled"}:
        return {"available": False, "reason": "This shipment is already complete."}
    row = type("BookingFeatures", (), {"mode": shipment.mode, "origin": shipment.origin, "destination": shipment.destination,
        "weight": shipment.weight, "booked_on": timezone.localdate(shipment.created_at), "promised_on": shipment.eta})()
    values = features(row)
    artifact = model.artifact
    contributions = [(name, ((values.get(name, 0) - mean) / scale) * coefficient) for name, mean, scale, coefficient in
        zip(artifact["features"], artifact["mean"], artifact["scale"], artifact["coef"])]
    score = max(-50., min(50., artifact["intercept"] + sum(v for _, v in contributions)))
    probability = 1 / (1 + math.exp(-score))
    return {"available": True, "probability": round(probability * 100, 1), "level": "High" if probability >= .7 else "Moderate" if probability >= .4 else "Low",
        "model": model, "drivers": sorted(contributions, key=lambda v: abs(v[1]), reverse=True)[:3],
        "unknown_route": any(key not in artifact["features"] for key in ("origin=" + shipment.origin.lower(), "destination=" + shipment.destination.lower())),
        "warning": "Model did not improve on the holdout baseline." if model.evaluation["brier"] >= model.evaluation["baseline_brier"] else ""}
