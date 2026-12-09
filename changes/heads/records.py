"""records.py -- the head-related tables as one JSON file, and adding such a
file back without touching anything already there.

Export: Head, HeadReading, and the head-related tables of the events app
that exist on this branch (ChannelMap, HeadLevel; on main also HeadSweep and
HeadChatter).  Rows carry no database ids; a reading names its head by the
number on the head, so a file from one Sandbells can be added to another.

Add from a file (merge): a row whose natural key is already in the database
is left alone (never overwritten, never deleted); only missing rows are
added.  All or nothing: a bad file adds nothing.
"""

import json
import socket
from datetime import date, datetime

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from . import constants as C

# (app, model, natural key fields); parents before children.
TABLES = (
    ("heads", "Head", ("label",)),
    ("heads", "HeadReading", ("head", "taken_at")),
    ("events", "ChannelMap", ("src", "ch", "valid_from")),
    ("events", "HeadLevel", ("at", "uid", "ch")),
    ("events", "HeadSweep", ("at", "ch", "label")),           # main only
    ("events", "HeadChatter", ("at", "ch", "label", "drv")),   # main only
)
HEAD_FK = "head"


class RecordsError(ValueError):
    """The file is not a head records file this Sandbells can read."""


def table_name(app, model):
    return "%s.%s" % (app, model)


def present_tables():
    """[(name, model class, key)] for the tables this branch has."""
    out = []
    for app, model, key in TABLES:
        try:
            out.append((table_name(app, model), apps.get_model(app, model), key))
        except LookupError:
            continue
    return out


def _fields(model):
    return [f for f in model._meta.concrete_fields if not f.primary_key]


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def row_dict(obj):
    d = {}
    for f in _fields(type(obj)):
        if f.is_relation:
            d[f.name] = getattr(obj, f.name).label
        else:
            d[f.name] = _plain(f.value_from_object(obj))
    return d


def export_data():
    tables = {}
    for name, model, _key in present_tables():
        tables[name] = [row_dict(o) for o in model.objects.order_by("pk")]
    return {
        "schema": C.RECORDS_SCHEMA,
        "made": timezone.now().isoformat(),
        "host": socket.gethostname().split(".")[0][:C.HOST_MAX_LEN],
        "tables": tables,
    }


def export_json():
    return json.dumps(export_data(), indent=1, sort_keys=True)


def _values(model, row):
    """A file row -> field values for model, or raise RecordsError."""
    Head = apps.get_model("heads", "Head")
    vals = {}
    for f in _fields(model):
        if f.name not in row:
            continue
        v = row[f.name]
        if f.is_relation:
            head = Head.objects.filter(label=v).first()
            if head is None:
                raise RecordsError("a reading names head %r, which is not in the file "
                                   "or on this Sandbells" % (v,))
            vals[f.name] = head
            continue
        try:
            vals[f.name] = f.to_python(v) if v is not None else None
        except Exception as e:
            raise RecordsError("%s %s: %r is not readable (%s)" % (
                model.__name__, f.name, v, e))
    return vals


def add_from_data(data):
    """Merge a parsed file.  Returns {"tables": {name: {"added", "already"}},
    "left_out": [names this Sandbells has no table for]}."""
    if not isinstance(data, dict) or data.get("schema") != C.RECORDS_SCHEMA:
        raise RecordsError("not a Sandbells head records file (%s)" % C.RECORDS_SCHEMA)
    tables = data.get("tables")
    if not isinstance(tables, dict):
        raise RecordsError("the file has no tables")
    present = present_tables()
    known = {name for name, _m, _k in present}
    report = {"tables": {}, "left_out": sorted(n for n in tables if n not in known)}
    with transaction.atomic():
        for name, model, key in present:
            rows = tables.get(name) or []
            if not isinstance(rows, list):
                raise RecordsError("%s is not a list of rows" % name)
            added = already = 0
            for row in rows:
                if not isinstance(row, dict):
                    raise RecordsError("%s has a row that is not a record" % name)
                vals = _values(model, row)
                missing = [k for k in key if k not in vals]
                if missing:
                    raise RecordsError("%s row without %s" % (name, ", ".join(missing)))
                if model.objects.filter(**{k: vals[k] for k in key}).exists():
                    already += 1
                    continue
                obj = model(**vals)
                try:
                    # clean_fields, not full_clean: HeadChatter has a field
                    # called "clean", which hides Model.clean()
                    obj.clean_fields()
                except ValidationError as e:
                    raise RecordsError("%s row %r: %s" % (name, row, "; ".join(e.messages)))
                obj.save()
                added += 1
            report["tables"][name] = {"added": added, "already": already}
    return report


def add_from_bytes(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RecordsError("the file is not JSON")
    return add_from_data(data)
