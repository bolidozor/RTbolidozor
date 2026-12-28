"""Volna metadata (JSON) u udalosti, multibolidu, stanic, observatori a snimku.

Sloupec je NULL, dokud metadata nikdo nezapise, takze prazdna metadata nezabiraji misto.
Hromadne ulohy je pres defer('metadata') ani nenacitaji, ani neprepisuji.
"""
import json

from django.core.exceptions import ValidationError
from django.forms import JSONField
from django.forms.fields import InvalidJSONInput

MAX_BYTES = 16 * 1024


class MetadataFormField(JSONField):
    """JSON odsazeny a s diakritikou, ne s \\u kody."""
    def prepare_value(self, value):
        if isinstance(value, InvalidJSONInput):
            return value
        return json.dumps(value, ensure_ascii=False, indent=2)


def validate_metadata(value):
    if not isinstance(value, dict):
        raise ValidationError('Metadata must be a JSON object, for example {"note": "text"}.')
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        size = len(text.encode())
    except ValueError:
        raise ValidationError('Metadata must not contain NaN, Infinity or broken characters.')
    # PostgreSQL znak NUL v jsonb neumi
    if '\\u0000' in text.replace('\\\\', ''):
        raise ValidationError('Metadata must not contain the NUL character.')
    if size > MAX_BYTES:
        raise ValidationError(f'Metadata has {size} bytes, at most {MAX_BYTES} are allowed. Link larger data instead.')


def patch(current, changes):
    """JSON Merge Patch (RFC 7396): null klic smaze, vnorene objekty se slouci."""
    result = dict(current or {})
    for key, value in changes.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict):
            old = result.get(key)
            result[key] = patch(old if isinstance(old, dict) else {}, value)
        else:
            result[key] = value
    return result


def combine(kept, other):
    """Doplni do metadat kept klice z other; pri rozporu plati kept."""
    result = dict(other or {})
    for key, value in (kept or {}).items():
        old = result.get(key)
        result[key] = combine(value, old) if isinstance(value, dict) and isinstance(old, dict) else value
    return result
