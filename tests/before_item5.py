"""The library with the molinetes as they were before SOLVER 20.11 item 5.

The tests of 20.11's items 1 to 7 try openings on that content and hold numbers measured on
it; item 5 then opened the molinetes themselves, so those tests keep their own copy.
"""

import dataclasses
from pathlib import Path

import yaml

from tango_sergeant.choreo import load_library

_DATA = Path(__file__).parent / "data" / "molinetes_before_2011_5.yaml"


def library():
    lib = load_library()
    figures = dict(lib.figures)
    for name, data in yaml.safe_load(_DATA.read_text(encoding="utf-8"))["figures"].items():
        figure = type(figures[name]).model_validate(data)
        figures[name] = figure.model_copy(update={"id": name})
    return dataclasses.replace(lib, figures=figures)
