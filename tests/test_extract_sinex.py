"""SINEX: Swarm normal equation files and a Bias-SINEX file ($S_UJI_EXTRACT_SAMPLES/sinex)."""

import pytest
from external_samples import sample

from s_uji import FileMatcher
from s_uji.extract import extract_content

SUBDIR = "sinex"  # in the folder of $S_UJI_EXTRACT_SAMPLES (see external_samples.py)
CASES = {
    "normals_swarm1_2013-11.snx": {
        "creator": ["TUG"],
        "created_date": "2018-01-10T09:09:18",
        "coverage_temporal": "2013-11-25T00:00:00/2013-12-01T00:00:00",
        "creator_affiliation": "Institute of Geodesy",
        "software": "GROOPS",
        "contact": "Steyrergasse 30/III, 8010 Graz, Austria, zehentner@tugraz.at",
    },
    "GSWARM_NE_SABC_ASU_2014-08_01_IFG.snx": {
        "creator": ["ASU"],
        "created_date": "2018-03-15T23:15:04",
        "coverage_temporal": "2014-08-01T00:00:00/2014-09-01T00:00:00",
        "creator_affiliation": "Swarm monthly gravity field",  # DESCRIPTION is the organisation in SINEX 2.02
        "software": "ASU Decorrelated Acceleration Approach (gpest_10)",
        "contact": "ales.bezdek@asu.cas.cz",
    },
}


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name):
    data = sample(SUBDIR, name).read_bytes()
    return extract_content(fm.identify(data, name), data)


@pytest.mark.parametrize("name", sorted(CASES))
def test_swarm_normal_equations(fm, name):
    report = run(fm, name)
    assert report.method == "sinex" and report.warnings == []
    assert [(v.name, v.long_name, v.unit) for v in report.variables] == [
        ("CN", "spherical harmonic cosine coefficient", None),  # unit '----' is a placeholder
        ("SN", "spherical harmonic sine coefficient", None),
    ]
    assert report.metadata == CASES[name]
    raw = report.metadata_raw
    assert raw["INPUT"] == "Swarm kinematic orbits" and raw["NUMBER OF UNKNOWNS"] == "437"


def test_file_comment(fm):
    raw = run(fm, "GSWARM_NE_SABC_ASU_2014-08_01_IFG.snx").metadata_raw
    assert raw["FILE/COMMENT"].splitlines()[0] == "modelname              ASU-Swarm-2014-08-nmax20-orbits-IFG"
    assert raw["WEIGHTED SQUARE SUM OF O-C"] == "29635203.5899576"
    assert "FILE/COMMENT" not in run(fm, "normals_swarm1_2013-11.snx").metadata_raw


BIA = "GBM0MGXRAP_20263340000_01D_01D_OSB.BIA"


def test_bias_sinex(fm):
    report = run(fm, BIA)
    assert report.method == "sinex" and report.complete is True and report.warnings == []
    codes = ["C1X", "C5X", "L1X", "L5X", "C1C", "C5Q", "L1C", "L5Q", "C1W", "C2W", "L1W", "L2W"]
    assert report.variable_names() == [f"OSB {c}" for c in codes]
    assert {(v.long_name, v.unit) for v in report.variables[:1]} == {("observable-specific signal bias C1X", "ns")}
    assert report.metadata == {
        "creator": ["GFZ"],
        "created_date": "2026-12-01T16:05:37",
        "summary": "GFZ solution in Bias-SINEX format",
        "coverage_temporal": "2026-11-30T00:00:00/2026-12-01T01:00:00",
        "creator_affiliation": "GeoForschungsZentrum Potsdam",
        "software": "EPOS-8",
        "contact": "Zhiguo Deng, deng@gfz.de",
    }
    raw = report.metadata_raw
    assert raw["data_agency"] == "MGX" and raw["BIAS_MODE"] == "ABSOLUTE"
    assert raw["SATELLITE_CLOCK_REFERENCE_OBSERVABLES"].splitlines()[:2] == ["G  C1W  C2W", "E  C1C  C5Q"]
    assert raw["INPUT/ACKNOWLEDGMENTS"].splitlines()[1] == "IGS International GNSS Service"
