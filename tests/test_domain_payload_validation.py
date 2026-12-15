"""Malformed SLAM payloads must fail before a selected domain is published."""

import copy
import json

import pytest

from stochastics_plugin.actions._domain_selection import select_domain
from stochastics_plugin.errors import InputError


def document():
    return {"type": "FeatureCollection", "format": "stochastics.domain.transposition-domain",
            "format_version": "1.0", "metadata": {"composite": "mean"}, "features": [
                {"type": "Feature", "properties": {"mode": "SIM", "area_mult": 2},
                 "geometry": {"type": "Polygon", "coordinates": [
                     [[-97, 32], [-96, 32], [-96, 33], [-97, 33], [-97, 32]]]}}]}


@pytest.mark.parametrize("mutation", [
    {"crs": {"type": "name", "properties": {"name": "EPSG:3857"}}},
    {"features": None}, {"features": [None]}, {"features": [3]},
    {"metadata": "mean"}, {"metadata": {"composite": "../../elsewhere"}},
])
def test_invalid_container_or_crs_is_input_error_before_output(tmp_path, mutation):
    source = tmp_path / "source.geojson"
    source.write_text(json.dumps(document() | mutation), encoding="utf-8")
    with pytest.raises(InputError) as error:
        select_domain(source, "similarity:2", tmp_path / "selected")
    assert error.value.exit_code == 3
    assert not (tmp_path / "selected").exists()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_domain_values_are_input_errors(tmp_path, value):
    payload = document()
    second = copy.deepcopy(payload["features"][0])
    second["properties"]["area_mult"] = value
    payload["features"].append(second)
    source = tmp_path / "source.geojson"
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InputError) as error:
        select_domain(source, "similarity:2", tmp_path / "selected")
    assert error.value.exit_code == 3
    assert not (tmp_path / "selected").exists()


@pytest.mark.parametrize("geometry", [None, {"type": "Point", "coordinates": [-97, 32]},
    {"type": "Polygon", "coordinates": 42}, {"type": "Polygon", "coordinates": [42]},
    {"type": "Polygon", "coordinates": [[[None, 32], [-96, 32], [-96, 33], [None, 32]]]},
    {"type": "Polygon", "coordinates": [[[1000, 32], [1001, 32], [1001, 33], [1000, 32]]]}])
def test_selected_domain_must_be_a_geographic_polygon(tmp_path, geometry):
    payload = document()
    payload["features"][0]["geometry"] = geometry
    source = tmp_path / "source.geojson"
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InputError):
        select_domain(source, "similarity:2", tmp_path / "selected")
    assert not (tmp_path / "selected").exists()


def test_valid_domain_preserves_coordinates_and_source_identity(tmp_path):
    import hashlib

    payload = document()
    source = tmp_path / "source.geojson"
    source.write_text(json.dumps(payload), encoding="utf-8")
    selected, record = select_domain(source, "similarity:2", tmp_path / "selected")
    assert json.loads(selected.read_text())["features"] == payload["features"]
    assert record["source_file_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert record["identity"] == "similarity:mean:2"
