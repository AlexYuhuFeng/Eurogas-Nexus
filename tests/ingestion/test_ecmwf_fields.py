"""Closed ECMWF field registry: wind and wave fields beside the default ``2t``.

Offline only: fake HTTP transport and a fake ecCodes binding.  The index rows are
shaped like ECMWF's real open-data rows, which carry ``param`` but no ``paramId``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime

import httpx
import pytest

from eurogas_nexus.ingestion.ecmwf_grib import (
    EcmwfGribDecoder,
    EcmwfGribParamMismatchError,
    EcmwfGribUnitMismatchError,
    EcmwfGribValidationError,
    EcmwfGribValueRangeError,
)
from eurogas_nexus.ingestion.ecmwf_open_data import (
    FIELD_SPECS,
    EcmwfAssetNotFoundError,
    EcmwfAvailabilityBasis,
    EcmwfField,
    EcmwfFieldReference,
    EcmwfIndex,
    EcmwfIndexError,
    EcmwfIndexMismatchError,
    EcmwfInvalidRequestError,
    EcmwfListingPage,
    EcmwfLocation,
    EcmwfOpenDataClient,
    EcmwfOpenDataRequest,
    EcmwfRun,
    EcmwfSource,
    parse_grib_index,
)

RUN_DATE = date(2023, 1, 18)
RECEIPT = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)

EXPECTED = {
    # short name: (paramId, stream, GRIB units)
    "2t": (167, "oper", "K"),
    "10u": (165, "oper", "m s**-1"),
    "10v": (166, "oper", "m s**-1"),
    "swh": (140229, "wave", "m"),
    "mwd": (140230, "wave", "Degree true"),
    "mwp": (140232, "wave", "s"),
}


def make_grib() -> bytes:
    data = bytearray(96)
    data[0:4] = b"GRIB"
    data[7] = 2
    data[8:16] = (96).to_bytes(8, "big")
    data[-4:] = b"7777"
    return bytes(data)


def make_request(parameter: str, *, step: int = 0) -> EcmwfOpenDataRequest:
    return EcmwfOpenDataRequest(
        run_date=RUN_DATE,
        cycle_hour=0,
        step_hours=step,
        locations=(
            EcmwfLocation("north_sea", 56.0, 3.0),
            EcmwfLocation("berlin", 52.52, 13.405),
        ),
        parameter=parameter,
    )


def row(parameter: str, offset: int, length: int, **overrides: object) -> str:
    stream = EXPECTED[parameter][1]
    data: dict[str, object] = {
        "date": "20230118",
        "time": "0000",
        "expver": "0001",
        "class": "od",
        "type": "fc",
        "stream": stream,
        "step": "0",
        "levtype": "sfc",
        "domain": "g",
        "param": parameter,
        "_offset": offset,
        "_length": length,
    }
    data.update(overrides)
    return json.dumps(data)


def all_rows(*, length: int = 96) -> bytes:
    # One decoy row of every other registry field plus unrelated ones.
    lines = [row(name, i * length, length) for i, name in enumerate(EXPECTED)]
    lines.append(row("2t", 99, length, param="cp", stream="oper"))
    return ("\n".join(lines) + "\n").encode()


def test_registry_is_closed_and_matches_reviewed_ids() -> None:
    assert set(FIELD_SPECS) == set(EXPECTED)
    for name, (param_id, stream, units) in EXPECTED.items():
        spec = FIELD_SPECS[name]
        assert (spec.param_id, spec.stream, spec.grib_units) == (param_id, stream, units)
        assert spec.min_value <= spec.max_value
    with pytest.raises(TypeError):
        FIELD_SPECS["100u"] = FIELD_SPECS["10u"]  # type: ignore[index]


def test_default_request_is_unchanged_2t() -> None:
    request = EcmwfOpenDataRequest(
        run_date=RUN_DATE,
        cycle_hour=0,
        step_hours=24,
        locations=(EcmwfLocation("london", 51.5, -0.1),),
    )
    assert request.parameter == "2t"
    assert request.asset_filename == "20230118000000-24h-oper-fc.grib2"
    assert request.s3_prefix == "20230118/00z/ifs/0p25/oper/"
    explicit = EcmwfOpenDataRequest(
        run_date=RUN_DATE,
        cycle_hour=0,
        step_hours=24,
        locations=request.locations,
        parameter="2t",
    )
    assert explicit.fingerprint() == request.fingerprint()


@pytest.mark.parametrize("bad", ["100u", "tp", "SWH", "", "2T", None, 167])
def test_unknown_field_is_refused(bad: object) -> None:
    with pytest.raises(EcmwfInvalidRequestError):
        EcmwfOpenDataRequest(
            run_date=RUN_DATE,
            cycle_hour=0,
            step_hours=0,
            locations=(EcmwfLocation("a", 1.0, 1.0),),
            parameter=bad,  # type: ignore[arg-type]
        )


def test_wave_stream_filenames_and_fingerprints() -> None:
    wave = make_request("swh", step=24)
    assert wave.asset_filename == "20230118000000-24h-wave-fc.grib2"
    assert wave.index_filename == "20230118000000-24h-wave-fc.index"
    assert wave.s3_prefix == "20230118/00z/ifs/0p25/wave/"
    wind = make_request("10u", step=24)
    assert wind.asset_filename == "20230118000000-24h-oper-fc.grib2"
    assert wind.s3_prefix == "20230118/00z/ifs/0p25/oper/"
    prints = {make_request(name).fingerprint() for name in EXPECTED}
    assert len(prints) == len(EXPECTED)


@pytest.mark.parametrize("parameter", list(EXPECTED))
def test_each_field_selects_its_own_message_from_the_index(parameter: str) -> None:
    index = parse_grib_index(all_rows(), make_request(parameter))
    selected = index.selected
    assert selected.short_name == parameter
    assert selected.param_id == EXPECTED[parameter][0]
    assert selected.byte_offset == list(EXPECTED).index(parameter) * 96


def test_requested_field_absent_from_index_is_not_found() -> None:
    only_wind = (row("10u", 0, 96) + "\n").encode()
    with pytest.raises(EcmwfAssetNotFoundError):
        parse_grib_index(only_wind, make_request("swh"))


def test_wave_row_in_wrong_stream_or_with_wrong_id_is_refused() -> None:
    with pytest.raises(EcmwfIndexMismatchError):
        parse_grib_index((row("swh", 0, 96, stream="oper") + "\n").encode(), make_request("swh"))
    with pytest.raises(EcmwfIndexError):
        parse_grib_index((row("swh", 0, 96, paramId=140230) + "\n").encode(), make_request("swh"))
    with pytest.raises(EcmwfIndexError):
        parse_grib_index((row("mwd", 0, 96, paramId=165) + "\n").encode(), make_request("mwd"))
    with pytest.raises(EcmwfIndexMismatchError):
        parse_grib_index((row("swh", 0, 96, units="K") + "\n").encode(), make_request("swh"))


def test_wave_field_is_fetched_from_the_wave_directory_by_byte_range() -> None:
    grib = make_grib()
    index = (row("mwp", 0, len(grib)) + "\n").encode()
    base = "/forecasts/20230118/"
    wave_dir = f"{base}00z/ifs/0p25/wave/"
    asset = "20230118000000-0h-wave-fc.grib2"
    index_name = "20230118000000-0h-wave-fc.index"
    pages = {
        "/forecasts/": f'<a href="{base}">r</a>',
        base: f'<a href="{base}00z/">c</a>',
        f"{base}00z/": f'<a href="{base}00z/ifs/">m</a>',
        f"{base}00z/ifs/": f'<a href="{base}00z/ifs/0p25/">g</a>',
        f"{base}00z/ifs/0p25/": f'<a href="{wave_dir}">w</a>',
        wave_dir: f'<a href="{asset}">a</a><a href="{index_name}">i</a>',
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith(".index"):
            return httpx.Response(200, content=index)
        if path.endswith(".grib2"):
            return httpx.Response(
                206,
                content=grib,
                headers={
                    "Content-Length": str(len(grib)),
                    "Content-Range": f"bytes 0-{len(grib) - 1}/{len(grib)}",
                },
            )
        if path in pages:
            return httpx.Response(200, text=pages[path])
        return httpx.Response(404)

    with EcmwfOpenDataClient(
        source="ecmwf", transport=httpx.MockTransport(handler), clock=lambda: RECEIPT
    ) as client:
        field = client.retrieve(make_request("mwp"))

    assert field.reference.asset_url == f"https://data.ecmwf.int{wave_dir}{asset}"
    assert field.index.selected.short_name == "mwp"
    assert field.grib_sha256 == hashlib.sha256(grib).hexdigest()
    ranged = [r for r in seen if r.url.path.endswith(".grib2")]
    assert [r.headers["range"] for r in ranged] == [f"bytes=0-{len(grib) - 1}"]


def test_aws_wave_prefix_uses_the_wave_stream() -> None:
    grib = make_grib()
    prefix = "20230118/00z/ifs/0p25/wave/"
    names = ("20230118000000-0h-wave-fc.grib2", "20230118000000-0h-wave-fc.index")
    xml = (
        '<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        f"<Name>ecmwf-forecasts</Name><Prefix>{prefix}</Prefix><IsTruncated>false</IsTruncated>"
        + "".join(f"<Contents><Key>{prefix}{n}</Key></Contents>" for n in names)
        + "</ListBucketResult>"
    ).encode()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith(".index"):
            return httpx.Response(200, content=(row("swh", 0, len(grib)) + "\n").encode())
        if request.url.path.endswith(".grib2"):
            return httpx.Response(
                206,
                content=grib,
                headers={
                    "Content-Length": str(len(grib)),
                    "Content-Range": f"bytes 0-{len(grib) - 1}/{len(grib)}",
                },
            )
        return httpx.Response(200, content=xml)

    with EcmwfOpenDataClient(
        source="aws", transport=httpx.MockTransport(handler), clock=lambda: RECEIPT
    ) as client:
        field = client.retrieve(make_request("swh"))
    assert seen[0].url.params["prefix"] == prefix
    assert field.reference.asset_url.endswith(f"/{prefix}{names[0]}")


class FakeCodes:
    __version__ = "2.50.0"

    def __init__(self, parameter: str, values: list[object], **metadata: object) -> None:
        param_id, _stream, units = EXPECTED[parameter]
        self.metadata: dict[str, object] = {
            "paramId": param_id,
            "units": units,
            "stepType": "instant",
            "dataDate": 20230118,
            "dataTime": 0,
            "validityDate": 20230118,
            "validityTime": 0,
            "step": 0,
            "gridType": "regular_ll",
            "Ni": 1440,
            "Nj": 721,
            "missingValue": 9999.0,
        }
        self.metadata.update(metadata)
        self.values = list(values)

    def codes_new_from_message(self, data: bytes) -> object:
        return object()

    def codes_get(self, handle: object, key: str) -> object:
        return self.metadata[key]

    def codes_grib_find_nearest(
        self, handle: object, lat: float, lon: float, *, npoints: int = 1
    ) -> list[dict[str, object]]:
        return [{"lat": lat, "lon": lon, "distance": 5.0, "value": self.values.pop(0)}]

    def codes_release(self, handle: object) -> None:
        return None


def make_field(parameter: str) -> EcmwfField:
    request = make_request(parameter)
    grib = make_grib()
    sha = hashlib.sha256(grib).hexdigest()
    selected = parse_grib_index((row(parameter, 0, len(grib)) + "\n").encode(), request).selected
    index = EcmwfIndex(raw_sha256="b" * 64, raw_size_bytes=1, row_count=1, selected=selected)
    reference = EcmwfFieldReference(
        source=EcmwfSource.ECMWF,
        origin="ECMWF official open data",
        asset_url="https://data.ecmwf.int/forecasts/x.grib2",
        request_sha256=request.fingerprint(),
        grib_sha256=sha,
        index_sha256=index.raw_sha256,
        index_row_offset=0,
        run_date=request.run_date,
        cycle_hour=0,
        step_hours=0,
        valid_at_utc=request.valid_at_utc,
    )
    run = EcmwfRun(
        request=request,
        request_sha256=request.fingerprint(),
        source=EcmwfSource.ECMWF,
        origin="ECMWF official open data",
        directory_url="https://data.ecmwf.int/forecasts/",
        asset_url=reference.asset_url,
        index_url="https://data.ecmwf.int/forecasts/x.index",
        listing_pages=(EcmwfListingPage(url="https://data.ecmwf.int/forecasts/", sha256="c" * 64),),
        issued_at_utc=request.issued_at_utc,
        valid_at_utc=request.valid_at_utc,
        request_started_at_utc=RECEIPT,
        receipt_completed_at_utc=RECEIPT,
        provider_last_modified_utc=None,
        availability_basis=EcmwfAvailabilityBasis.LOCAL_RECEIPT_ONLY,
    )
    return EcmwfField(
        run=run,
        index=index,
        reference=reference,
        grib_bytes=grib,
        grib_sha256=sha,
        content_range=f"bytes 0-{len(grib) - 1}/{len(grib)}",
        asset_total_bytes=len(grib),
    )


def test_wave_value_over_land_is_none_never_zero() -> None:
    # ecCodes returns its missingValue for bitmap-masked (land) cells; NaN/None too.
    for land in (9999.0, float("nan"), None):
        binding = FakeCodes("swh", [2.5, land])
        decoded = EcmwfGribDecoder(binding=binding).decode_scalar(make_field("swh"))
        sea, berlin = decoded.points
        assert sea.value == 2.5
        assert berlin.value is None
        assert decoded.parameter == "swh"
        assert decoded.units == "m"
        assert decoded.metadata.param_id == 140229


def test_wave_zero_is_a_real_calm_value_not_missing() -> None:
    binding = FakeCodes("swh", [0.0, 0.0])
    decoded = EcmwfGribDecoder(binding=binding).decode_scalar(make_field("swh"))
    assert [p.value for p in decoded.points] == [0.0, 0.0]


@pytest.mark.parametrize(
    ("parameter", "values"),
    [("10u", [-7.5, 3.0]), ("10v", [12.25, -0.5]), ("mwd", [270.0, 0.0]), ("mwp", [8.5, 5.0])],
)
def test_other_fields_decode_in_native_units(parameter: str, values: list[object]) -> None:
    binding = FakeCodes(parameter, list(values))
    decoded = EcmwfGribDecoder(binding=binding).decode_scalar(make_field(parameter))
    assert [p.value for p in decoded.points] == values
    assert decoded.units == EXPECTED[parameter][2]


def test_2t_through_decode_scalar_matches_native_kelvin() -> None:
    binding = FakeCodes("2t", [280.15, 275.0])
    decoded = EcmwfGribDecoder(binding=binding).decode_scalar(make_field("2t"))
    assert [p.value for p in decoded.points] == [280.15, 275.0]


def test_out_of_range_value_is_a_fault_not_missing() -> None:
    with pytest.raises(EcmwfGribValueRangeError):
        EcmwfGribDecoder(binding=FakeCodes("swh", [55.0, 1.0])).decode_scalar(make_field("swh"))
    with pytest.raises(EcmwfGribValueRangeError):
        EcmwfGribDecoder(binding=FakeCodes("swh", [-0.5, 1.0])).decode_scalar(make_field("swh"))


def test_decoder_proves_param_and_units_of_the_requested_field() -> None:
    wrong_param = FakeCodes("swh", [1.0, 1.0], paramId=140230)
    with pytest.raises(EcmwfGribParamMismatchError):
        EcmwfGribDecoder(binding=wrong_param).decode_scalar(make_field("swh"))
    wrong_units = FakeCodes("swh", [1.0, 1.0], units="K")
    with pytest.raises(EcmwfGribUnitMismatchError):
        EcmwfGribDecoder(binding=wrong_units).decode_scalar(make_field("swh"))


def test_temperature_decode_refuses_non_2t_fields() -> None:
    with pytest.raises(EcmwfGribValidationError):
        EcmwfGribDecoder(binding=FakeCodes("swh", [1.0, 1.0])).decode(make_field("swh"))
