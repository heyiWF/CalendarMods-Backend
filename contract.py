"""Validation shared by the CLI and import jobs."""
import re

PRODUCT = "calendarmods"
REQUIRED = {"id", "version", "title", "author", "renderer", "schemaVersion"}


def require(test, field):
    if not test:
        raise ValueError(f"invalid {field}")


def label(value):
    require(isinstance(value, str) and value.strip() and len(value.encode("utf-16-le")) <= 160
            and not re.search(r"[\x00-\x1f\x7f-\x9f]", value), "label")


def integer(value, low, high, field):
    require(type(value) is int and low <= value <= high, field)


def common(m, optional, schema, scopes):
    require(isinstance(m, dict) and REQUIRED <= m.keys() <= REQUIRED | optional, "manifest keys")
    integer(m["schemaVersion"], 1, schema, "schemaVersion")
    integer(m["version"], 1, 2147483647, "version")
    key = m["id"]
    require(isinstance(key, str) and len(key) <= 120 and key.startswith(scopes)
            and re.fullmatch(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)+", key), "id")
    label(m["title"])
    label(m["author"])
    require(isinstance(m["renderer"], str), "renderer")


def color(value, opaque=False):
    pattern = r"#[fF]{2}[a-fA-F0-9]{6}" if opaque else r"#[a-fA-F0-9]{8}"
    require(isinstance(value, str) and re.fullmatch(pattern, value), "color")


IMAGES = {"photo.v1", "illustration.v1"}
ALMANAC = {"traditional.v1", "canton.v1", "auspicious.v1", "peitaiyi.v1"}
RENDERERS = IMAGES | ALMANAC | {"golden.v1", "good-day.v1", "verse.v1", "almanac.v1", "hanging.v1"}


def validate(m):
    common(m, {"surfaces", "defaults", "imageAsset", "fonts"}, 3, "remote.calendar.")
    schema = m["schemaVersion"]
    renderer = m["renderer"]
    require(renderer in RENDERERS, "renderer")
    surfaces, defaults = m.get("surfaces", {}), m.get("defaults", {})
    require(isinstance(surfaces, dict) and isinstance(defaults, dict), "style")
    for key, value in surfaces.items():
        if key == "darkSystemBarIcons":
            require(type(value) is bool, key)
        else:
            require(key in {"backdrop", "paper", "chrome"}, key)
            color(value)
    slots = {}
    image = m.get("imageAsset", False)
    require(type(image) is bool and (not image or renderer in IMAGES), "imageAsset")
    if image:
        slots["image"] = 8 * 1024 * 1024
    fonts = m.get("fonts", [])
    require(schema >= 2 or "fonts" not in m, "font schema")
    require(isinstance(fonts, list) and len(fonts) <= 8, "fonts")
    for font in fonts:
        require(isinstance(font, dict) and set(font) == {"id", "title"}, "font")
        key = font["id"]
        require(isinstance(key, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,39}", key)
                and key not in {"template", "default"} and "font." + key not in slots, "font ID")
        label(font["title"])
        slots["font." + key] = 16 * 1024 * 1024
    for key, value in defaults.items():
        if key == "fill" and renderer in IMAGES:
            require(value in ("crop", "fit", "stretch"), key)
        elif key == "font" and schema >= 2:
            require(isinstance(value, str) and (value == "template" or "font." + value in slots), key)
        elif schema >= 3 and (key in {"interactive", "page_animation"} or
                              (key == "festive" and renderer in ALMANAC)):
            require(type(value) is bool, key)
        else:
            raise ValueError(f"unsupported option {key}")
    return slots
