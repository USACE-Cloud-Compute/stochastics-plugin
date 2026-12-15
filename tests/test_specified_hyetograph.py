"""export-event ``hms-specified-hyetograph``: a Mode 2 event's gages with the meteorologic model written for them.

The format is the ``hms-gage-dss`` delivery (the gage DSS, the ``.gage`` file, the rewritten control and
``delivery.json``) with its meteorologic model written from the recipe instead of supplied:
``stochastics_plugin.actions._rainfall_export.specified_hyetograph_met`` binds every recipe sub-basin to the gage
``rainfall_gages`` gives its unit, with depth overrides off, as ``<hms_met_name>.met``.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from stochastics_plugin.errors import ConfigurationError
from tests.conftest import MODE2_OUTPUT
from tests.test_mode2 import _run
from tests.test_rainfall_export import setup

pytestmark = pytest.mark.engine


def _specified(document: dict, **attributes: str) -> dict:
    """The gage document as hms-specified-hyetograph: no meteorologic_model input, the met's name given."""
    action = document["actions"][0]
    action["attributes"].update({"export_formats": json.dumps(["hms-specified-hyetograph"]), "hms_met_name": "Mode2",
                                 "hms_basin_models": json.dumps(["Basin"]), **attributes})
    action["inputs"] = [i for i in action["inputs"] if i["name"] != "meteorologic_model"]
    return document


def _records(path: Path) -> dict[str, tuple]:
    """Each DSS record's dates and values (a DSS file's bytes are not deterministic)."""
    from hecdss import HecDss

    with HecDss(str(path)) as dss:
        return {str(name): (tuple(dss.get(str(name)).get_dates()), tuple(dss.get(str(name)).get_values()))
                for name in dss.get_catalog()}


def test_the_met_is_written_for_the_gages_and_delivered_with_them(tmp_path: Path) -> None:
    from stochastics_plugin.actions._rainfall_export import specified_hyetograph_met

    # Arrange: the same event through the gage route, once with its model supplied, once with it written.
    root, store, recipe, document = setup(tmp_path)
    gages = json.loads(document["actions"][0]["attributes"]["rainfall_gages"])
    expected = specified_hyetograph_met(recipe, gages, name="Mode2", modified=datetime(2000, 1, 1),
                                        basin_models=["Basin"])

    # Act
    (outcome,) = _run(_specified(document), root, tmp_path / "export")

    # Assert: the written model is the helper's, and the gage files equal the supplied-model route's.
    target = store / MODE2_OUTPUT / "rainfall" / "hms-specified-hyetograph"
    assert (target / "Mode2.met").read_bytes() == expected.encode("utf-8")
    root2, store2, _, gage_document = setup(tmp_path / "supplied")
    next(store2.rglob("Rain.met")).write_bytes(expected.encode("utf-8"))
    _run(gage_document, root2, tmp_path / "supplied-export")
    supplied = store2 / MODE2_OUTPUT / "rainfall" / "hms-gage-dss"
    for name in ("event.gage", "Run.control"):
        assert (target / name).read_bytes() == (supplied / name).read_bytes(), name
    assert _records(target / "event-event-0.dss") == _records(supplied / "event-event-0.dss")  # DSS bytes vary
    assert outcome.summary["formats"] == ["hms-specified-hyetograph"]
    assert outcome.summary["qualification"] == "provisional-hms-contract"
    assert json.loads((target / "delivery.json").read_bytes())["qualification"] == "provisional-hms-contract"


@pytest.mark.parametrize(("change", "match"), [
    ({"hms_met_name": None}, "hms_met_name"),
    ({"export_formats": json.dumps(["hms-specified-hyetograph", "hms-gage-dss"])}, "alone"),
    ({"hms_met_name": "two\nlines"}, "hms_met_name"),
])
def test_refusals(tmp_path: Path, change: dict, match: str) -> None:
    root, _, _, document = setup(tmp_path)
    supplied = next(i for i in document["actions"][0]["inputs"] if i["name"] == "meteorologic_model")
    document = _specified(document)
    if "hms-gage-dss" in change.get("export_formats", ""):
        document["actions"][0]["inputs"].append(supplied)  # the gage format's own input, so the request reads alone
    attributes = document["actions"][0]["attributes"]
    for key, value in change.items():
        if value is None:
            attributes.pop(key)
        else:
            attributes[key] = value
    with pytest.raises(ConfigurationError, match=match):
        _run(document, root, tmp_path / "export")


def test_a_supplied_meteorologic_model_is_refused(tmp_path: Path) -> None:
    root, _, _, document = setup(tmp_path)
    supplied = next(i for i in document["actions"][0]["inputs"] if i["name"] == "meteorologic_model")
    document = _specified(document)
    document["actions"][0]["inputs"].append(supplied)
    with pytest.raises(ConfigurationError, match="meteorologic_model"):
        _run(document, root, tmp_path / "export")
