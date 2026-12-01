"""Notebook collections: schema loading from config/notebooks/<collection>.json and strict validation of a payload.

A collection file declares its fields (name, type, required, options, searchable, limits). The service refuses to start on a
bad file. A payload is accepted only if every field is known, correctly typed and within its limits, and the whole record fits
in 16 KB. Errors name the field and a code ("required", "too_long", ...), never the value: nothing a client sent is echoed back.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import re
from typing import Any, Dict, List, Optional

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TYPES = ("text", "number", "date", "select", "bool", "multiline", "list")
SCALARS = ("text", "number", "date", "select", "bool", "multiline")
MAX_RECORD_BYTES = 16384
DEFAULT_MAX = {"text": 200, "multiline": 4000}
HARD_MAX = {"text": 1000, "multiline": 8000}
MAX_OPTIONS = 100
MAX_LIST_ITEMS = 50
# NUL cannot be stored in jsonb; other control characters never belong in a note. Newline and tab are allowed in multiline.
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CTRL_LINE = re.compile(r"[\x00-\x1f\x7f]")


class SchemaError(Exception):
    """A collection file is not valid. The message names the file and field, never a secret."""


class ValidationError(Exception):
    """A payload is not valid. `errors` is a list of {"field": ..., "code": ...}."""

    def __init__(self, errors: List[Dict[str, str]]):
        super().__init__("validation failed")
        self.errors = errors


class Field:
    def __init__(self, raw: Dict[str, Any], where: str, nested: bool = False):
        def bad(msg: str) -> SchemaError:
            return SchemaError("%s: %s" % (where, msg))

        if not isinstance(raw, dict):
            raise bad("a field must be an object")
        known = {"name", "type", "label", "required", "options", "searchable", "max_length", "min", "max", "integer", "pattern",
                 "placeholder", "help", "max_items", "item_fields", "format"}
        extra = sorted(set(raw) - known)
        if extra:
            raise bad("unknown key(s) %s" % ", ".join(extra))
        self.name = raw.get("name")
        if not isinstance(self.name, str) or not NAME_RE.match(self.name):
            raise bad("field name must be lower snake case")
        where = "%s.%s" % (where, self.name)
        self.type = raw.get("type")
        if self.type not in TYPES or (nested and self.type == "list"):
            raise bad("type must be one of %s%s" % (", ".join(SCALARS if nested else TYPES), " (a list cannot hold a list)" if nested else ""))
        self.label = str(raw.get("label") or self.name.replace("_", " ").capitalize())[:80]
        self.required = raw.get("required", False)
        self.searchable = raw.get("searchable", False)
        for flag in ("required", "searchable"):
            if not isinstance(getattr(self, flag), bool):
                raise SchemaError("%s: %s must be true or false" % (where, flag))
        if self.searchable and self.type not in ("text", "multiline", "select", "list"):
            raise SchemaError("%s: only text, multiline, select and list fields can be searchable" % where)
        self.placeholder = str(raw.get("placeholder", ""))[:80]
        self.help = str(raw.get("help", ""))[:200]
        self.options: Optional[List[str]] = None
        self.max_length = None
        self.min = self.max = None
        self.integer = False
        self.pattern = None
        self.format = None
        self.max_items = None
        self.item_fields: List["Field"] = []
        if self.type == "select":
            opts = raw.get("options")
            if (not isinstance(opts, list) or not opts or len(opts) > MAX_OPTIONS
                    or not all(isinstance(o, str) and o.strip() and len(o) <= 60 and not _CTRL_LINE.search(o) for o in opts)
                    or len(set(opts)) != len(opts)):
                raise SchemaError("%s: select needs 1 to %d distinct, short, non-empty text options" % (where, MAX_OPTIONS))
            self.options = list(opts)
        elif "options" in raw:
            raise SchemaError("%s: options only apply to select" % where)
        if self.type in ("text", "multiline"):
            ml = raw.get("max_length", DEFAULT_MAX[self.type])
            if not isinstance(ml, int) or isinstance(ml, bool) or not 1 <= ml <= HARD_MAX[self.type]:
                raise SchemaError("%s: max_length must be 1 to %d" % (where, HARD_MAX[self.type]))
            self.max_length = ml
            if "pattern" in raw:
                if self.type != "text" or ml > 500:
                    raise SchemaError("%s: pattern is for text fields up to 500 characters" % where)
                try:
                    self.pattern = re.compile(str(raw["pattern"]))
                except re.error:
                    raise SchemaError("%s: pattern is not a valid regular expression" % where)
            if "format" in raw:
                if self.type != "text" or raw["format"] != "time24":
                    raise SchemaError("%s: format is only 'time24', on a text field" % where)
                self.format = "time24"
        elif "max_length" in raw or "pattern" in raw or "format" in raw:
            raise SchemaError("%s: max_length and pattern only apply to text and multiline" % where)
        if self.type == "number":
            for k in ("min", "max"):
                v = raw.get(k)
                if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)):
                    raise SchemaError("%s: %s must be a number" % (where, k))
            self.min, self.max = raw.get("min"), raw.get("max")
            if self.min is not None and self.max is not None and self.min > self.max:
                raise SchemaError("%s: min is above max" % where)
            self.integer = raw.get("integer", False)
            if not isinstance(self.integer, bool):
                raise SchemaError("%s: integer must be true or false" % where)
        elif any(k in raw for k in ("min", "max", "integer")):
            raise SchemaError("%s: min, max and integer only apply to number" % where)
        if self.type == "list":
            mi = raw.get("max_items", 20)
            if not isinstance(mi, int) or isinstance(mi, bool) or not 1 <= mi <= MAX_LIST_ITEMS:
                raise SchemaError("%s: max_items must be 1 to %d" % (where, MAX_LIST_ITEMS))
            self.max_items = mi
            items = raw.get("item_fields")
            if not isinstance(items, list) or not items or len(items) > 8:
                raise SchemaError("%s: a list needs 1 to 8 item_fields" % where)
            self.item_fields = [Field(i, where, nested=True) for i in items]
            if len({i.name for i in self.item_fields}) != len(self.item_fields):
                raise SchemaError("%s: duplicate item field name" % where)
        elif "max_items" in raw or "item_fields" in raw:
            raise SchemaError("%s: max_items and item_fields only apply to list" % where)

    def public(self) -> Dict[str, Any]:
        """What the browser needs to draw the form. No server-side detail beyond the limits it should respect."""
        d: Dict[str, Any] = {"name": self.name, "type": self.type, "label": self.label, "required": self.required,
                             "searchable": self.searchable}
        if self.placeholder:
            d["placeholder"] = self.placeholder
        if self.help:
            d["help"] = self.help
        if self.options is not None:
            d["options"] = list(self.options)
        if self.max_length is not None:
            d["max_length"] = self.max_length
        if self.pattern is not None:
            d["pattern"] = self.pattern.pattern
        if self.format is not None:
            d["format"] = self.format
        if self.type == "number":
            d["integer"] = self.integer
            if self.min is not None:
                d["min"] = self.min
            if self.max is not None:
                d["max"] = self.max
        if self.type == "list":
            d["max_items"] = self.max_items
            d["item_fields"] = [i.public() for i in self.item_fields]
        return d


class Collection:
    def __init__(self, raw: Dict[str, Any], source: str):
        if not isinstance(raw, dict):
            raise SchemaError("%s: must be a JSON object" % source)
        extra = sorted(set(raw) - {"collection", "title", "description", "building", "sort", "fields"})
        if extra:
            raise SchemaError("%s: unknown key(s) %s" % (source, ", ".join(extra)))
        self.name = raw.get("collection")
        if not isinstance(self.name, str) or not NAME_RE.match(self.name):
            raise SchemaError("%s: collection must be lower snake case, at most 32 characters" % source)
        self.title = str(raw.get("title") or self.name)[:80]
        self.description = str(raw.get("description", ""))[:300]
        self.building = str(raw.get("building", ""))[:40]
        fields = raw.get("fields")
        if not isinstance(fields, list) or not fields or len(fields) > 40:
            raise SchemaError("%s: fields must be a list of 1 to 40 fields" % source)
        self.fields = [Field(f, "%s" % self.name) for f in fields]
        self.by_name = {f.name: f for f in self.fields}
        if len(self.by_name) != len(self.fields):
            raise SchemaError("%s: duplicate field name" % source)
        self.sort = raw.get("sort")
        if self.sort is not None and (self.sort not in self.by_name or self.by_name[self.sort].type not in ("date", "text", "number")):
            raise SchemaError("%s: sort must name a date, text or number field" % source)

    def public(self) -> Dict[str, Any]:
        return {"collection": self.name, "title": self.title, "description": self.description, "building": self.building,
                "sort": self.sort, "fields": [f.public() for f in self.fields], "max_record_bytes": MAX_RECORD_BYTES}

    # ---- validation ----------------------------------------------------------------------------------------------
    def validate(self, payload: Any) -> Dict[str, Any]:
        """Return the cleaned record, or raise ValidationError. Strict: unknown fields, wrong types and over-long values fail."""
        if not isinstance(payload, dict):
            raise ValidationError([{"field": "_", "code": "not_an_object"}])
        errors: List[Dict[str, str]] = []
        clean = _validate_fields(self.fields, payload, "", errors)
        if not errors and len(json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_RECORD_BYTES:
            errors.append({"field": "_", "code": "too_large"})
        if errors:
            raise ValidationError(errors)
        return clean

    def search_text(self, data: Dict[str, Any]) -> str:
        """The text the search index is built from: the searchable fields only, joined by spaces."""
        parts: List[str] = []
        for f in self.fields:
            if f.name not in data:
                continue
            v = data[f.name]
            if f.type == "list":            # a list is searched through its searchable item fields
                for item in v:
                    for g in f.item_fields:
                        if g.searchable and isinstance(item.get(g.name), str):
                            parts.append(item[g.name])
            elif f.searchable and isinstance(v, str):
                parts.append(v)
        return " ".join(parts)


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == []


def _validate_fields(fields: List[Field], payload: Dict[str, Any], prefix: str, errors: List[Dict[str, str]]) -> Dict[str, Any]:
    known = {f.name for f in fields}
    for k in payload:
        if k not in known:
            errors.append({"field": prefix + (k if isinstance(k, str) and NAME_RE.match(k) else "?"), "code": "unknown_field"})
    clean: Dict[str, Any] = {}
    for f in fields:
        path = prefix + f.name
        if f.name not in payload or _empty(payload[f.name]):
            if f.required:
                errors.append({"field": path, "code": "required"})
            continue
        v = payload[f.name]
        try:
            clean[f.name] = _check(f, v, path, errors)
        except _Bad as e:
            errors.append({"field": path, "code": str(e)})
    return clean


class _Bad(Exception):
    pass


def _check(f: Field, v: Any, path: str, errors: List[Dict[str, str]]) -> Any:
    t = f.type
    if t == "bool":
        if not isinstance(v, bool):
            raise _Bad("not_a_bool")
        return v
    if t == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise _Bad("not_a_number")
        if f.integer and v != int(v):
            raise _Bad("not_an_integer")
        if f.min is not None and v < f.min:
            raise _Bad("too_small")
        if f.max is not None and v > f.max:
            raise _Bad("too_large")
        return int(v) if f.integer else v
    if t in ("text", "multiline", "select", "date"):
        if not isinstance(v, str):
            raise _Bad("not_a_string")
        if t == "multiline":
            v = v.replace("\r\n", "\n").replace("\r", "\n")
            if _CTRL.search(v):
                raise _Bad("bad_characters")
        elif _CTRL_LINE.search(v):
            raise _Bad("bad_characters")
        v = v.strip()
        if v == "":
            raise _Bad("required")
        if t == "select":
            if v not in (f.options or []):
                raise _Bad("not_an_option")
            return v
        if t == "date":
            if not DATE_RE.match(v):
                raise _Bad("not_a_date")
            try:
                datetime.date(int(v[:4]), int(v[5:7]), int(v[8:10]))
            except ValueError:
                raise _Bad("not_a_date")
            if int(v[:4]) < 1900:
                raise _Bad("not_a_date")
            return v
        if len(v) > (f.max_length or 0):
            raise _Bad("too_long")
        if f.pattern is not None and not f.pattern.fullmatch(v):
            raise _Bad("bad_format")
        return v
    if t == "list":
        if not isinstance(v, list):
            raise _Bad("not_a_list")
        if len(v) > (f.max_items or 0):
            raise _Bad("too_many")
        out = []
        for i, item in enumerate(v):
            if not isinstance(item, dict):
                raise _Bad("bad_item")
            sub = _validate_fields(f.item_fields, item, "%s[%d]." % (path, i), errors)
            if sub:
                out.append(sub)
        return out
    raise _Bad("unsupported")


def load_collections(directory: str) -> Dict[str, Collection]:
    """Load every config/notebooks/*.json. A bad file raises SchemaError so the service never starts half-configured."""
    out: Dict[str, Collection] = {}
    if not os.path.isdir(directory):
        raise SchemaError("collections directory not found")
    for fn in sorted(os.listdir(directory)):
        if not fn.endswith(".json") or fn.startswith("."):
            continue
        path = os.path.join(directory, fn)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raise SchemaError("%s: not readable JSON" % fn)
        col = Collection(raw, fn)
        if fn != col.name + ".json":
            raise SchemaError("%s: file name must be %s.json" % (fn, col.name))
        if col.name in out:
            raise SchemaError("%s: duplicate collection" % fn)
        out[col.name] = col
    return out
