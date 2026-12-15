"""SeaDataNet ODV and MEDATLAS: real example files ($S_UJI_EXTRACT_SAMPLES/sdn, see external_samples.py)."""

import pytest
from external_samples import sample

from s_uji import FileMatcher
from s_uji.extract import extract_content

SUBDIR = "sdn"  # in the folder of $S_UJI_EXTRACT_SAMPLES (see external_samples.py)
ODV_META_COLUMNS = ["Cruise", "Station", "Type", "YYYY-MM-DDThh:mm:ss.sss", "Longitude", "Latitude", "LOCAL_CDI_ID",
                    "EDMO_code", "Bot. Depth"]  # fmt: skip


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name):
    data = sample(SUBDIR, name).read_bytes()
    return extract_content(fm.identify(data, name), data)


def mapped(report):
    """{name: (unit, P01 term)} of the variables with a P01 term."""
    return {v.name: (v.unit, v.standard_name) for v in report.variables if v.standard_name}


# --- ODV -------------------------------------------------------------------------------------------------------------
ODV_CASES = {
    "ODV_timeseries_chemical_data.txt": (23, {"NH4": ("umol/l", "SDN:P01::AMONZZXX"),
                                              "Temp_insitu-thermistor": ("degC", "SDN:P01::TEMPTC01")}),
    "ODV_timeseries_contaminant_in_biota.txt": (45, {"DryWt_Hg_Mytilus_edulis": ("mg/kg", "SDN:P01::D2930515")}),
    "ODV_timeseries_contaminant_in_sediment.txt": (55, {
        "Concentration_of_tributyltin__expressed_as_tin___TBTasSn__per_unit_dry_weight_of_sediment":
            ("ug/kg", "SDN:P01::TBTSNSD1")}),
    "ODV_timeseries_tidegauge.txt": (15, {"SLEV": ("meter", "SDN:P01::ASLVZZ01")}),
    "ODV_timeseries_tidegauge_with_instrument.txt": (15, {"SLEV": ("meter", "SDN:P01::ASLVZZ01")}),
    "ODV_trajectory_tsg_with_instrument.txt": (15, {"PSAL": ("P.S.U.", "SDN:P01::PSLTZZ01")}),
    "ODV_vertical_profiles_contaminant_in_sediment.txt": (15, {"Titanium Ti": ("g/kg", "SDN:P01::RWSSED04")}),
    "ODV_vertical_profiles_ctd.txt": (15, {"DOX2": ("micromole/kg", "SDN:P01::DOXMZZXX")}),
    "ODV_vertical_profiles_ctd_with_instruments.txt": (15, {"TEMP": ("Celsius degree", "SDN:P01::TEMPPR01")}),
    "ODV_vertical_profiles_xbt_with_fall_rate_and_instruments.txt": (13, {"TEMPET01": ("Celsius degree",
                                                                                      "SDN:P01::TEMPET01")}),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(ODV_CASES))
def test_odv(fm, name):
    count, some = ODV_CASES[name]
    report = run(fm, name)
    assert report.method == "odv" and report.complete is True and report.warnings == []
    assert len(report.variables) == count
    assert report.variable_names()[:9] == ODV_META_COLUMNS
    assert "QV:SEADATANET" in report.variable_names()  # quality flag columns, once
    for v, expected in some.items():
        assert mapped(report)[v] == expected
    assert report.metadata == {}
    assert report.metadata_raw["sdn_reference isDescribedBy"].startswith("http://seadatanet.maris2.nl/v_cdi_v3/")


def test_odv_mapping_with_instrument(fm):
    raw = run(fm, "ODV_vertical_profiles_ctd_with_instruments.txt").metadata_raw
    assert (
        raw["SDN_parameter_mapping TEMP"] == "object=SDN:P01::TEMPPR01 units=SDN:P06::UPAA instrument=SDN:L22::TOOL0409"
    )
    assert raw["sdn_reference isObservedBy"].splitlines()[1] == "http://vocab.nerc.ac.uk/collection/C17/current/06M2"


# --- MEDATLAS --------------------------------------------------------------------------------------------------------
MEDATLAS_CASES = {
    "Medatlas_timeseries_tidegauge.txt": (
        ["YEAR", "MNTH", "DAYX", "TIME", "SLEV", "TEMP", "PRES"],
        {"creator": ["FICHEZ Renaud"], "coverage_spatial": ["Southwest Pacific Ocean (140W)"],
         "coverage_temporal": "1998-07-20/1998-07-31",
         "creator_affiliation": "ORSTOM NOUMEA, University of the South Pacific (USP)", "source": "Alis"}),
    "Medatlas_timeseries_tidegauge_with_instrument.txt": (
        ["YEAR", "MNTH", "DAYX", "TIME", "SLEV", "TEMP", "PRES"],
        {"creator": ["FICHEZ Renaud"], "coverage_spatial": ["Southwest Pacific Ocean (140W)"],
         "coverage_temporal": "1998-07-20/1998-07-31",
         "creator_affiliation": "ORSTOM NOUMEA, University of the South Pacific (USP)", "source": "Alis"}),
    "Medatlas_trajectory_tsg_with_instrument.txt": (
        ["YEAR", "MNTH", "DAYX", "TIME", "LATX", "LONX", "BATH", "TEMP", "PSAL", "CNDC", "SVEL"],
        {"creator": ["COMPAGNOT Norbert"], "coverage_spatial": ["Mediterranean Sea, Western Basin"],
         "coverage_temporal": "2000-08-02/2000-08-23", "creator_affiliation": "IFREMER Toulon",
         "source": "L'Atalante"}),
    "Medatlas_vertical_profiles_ctd.txt": (
        ["PRES", "TEMP", "PSAL", "DOX2"],
        {"creator": ["LHERMINIER Pascale"], "coverage_spatial": ["North Atlantic Ocean"],
         "coverage_temporal": "2006-05-21/2006-06-28", "project": "Project acronym", "source": "Maria S. Merian"}),
    "Medatlas_vertical_profiles_ctd_with_instruments.txt": (
        ["PRES", "TEMP", "PSAL", "DOX2"],
        {"creator": ["LHERMINIER Pascale"], "coverage_spatial": ["North Atlantic Ocean"],
         "coverage_temporal": "2006-05-21/2006-06-28", "project": "Project acronym", "source": "Maria S. Merian"}),
    "Medatlas_vertical_profiles_xbt_with_fall_rate_and_instruments.txt": (
        ["DEPH", "TEMP", "SVEL"],
        {"creator": ["VIOLLETTE Pascal"], "coverage_spatial": ["Southwest Pacific Ocean (140W)"],
         "coverage_temporal": "2015-01-01/2015-01-20",
         "creator_affiliation": "IFREMER / GENAVIR BREST - IFREMER / GENAVIR BREST", "source": "L'Atalante"}),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(MEDATLAS_CASES))
def test_medatlas(fm, name):
    names, meta = MEDATLAS_CASES[name]
    report = run(fm, name)
    assert report.method == "medatlas" and report.warnings == []
    assert report.variable_names() == names
    assert all(v.standard_name and v.standard_name.startswith("SDN:P01::") for v in report.variables)
    for key, value in meta.items():
        assert report.metadata[key] == value
    assert report.metadata_raw["EDMO_CODE"] == "486"


def test_medatlas_details(fm):
    report = run(fm, "Medatlas_vertical_profiles_ctd.txt")
    by = {v.name: v for v in report.variables}
    assert by["PRES"].long_name == "SEA PRESSURE sea surface=0" and by["PRES"].unit == "decibar=10000 pascals"
    assert by["DOX2"].standard_name == "SDN:P01::DOXMZZXX" and by["DOX2"].unit == "micromole/kg"
    assert report.metadata["creator_affiliation"].startswith("Ifremer, CNRS, Université de Bretagne Occidentale")
    raw = report.metadata_raw
    assert (raw["cruise_id"], raw["cruise_name"], raw["platform_code"]) == ("FI35200653001", "CRUISE NAME", "06M2")
    assert raw["data_types"].splitlines() == ["Data Type=H10 n=10   QC=N", "Data Type=H21 n=10   QC=N"]
    assert raw["LOCAL_CDI_ID"].splitlines()[0] == "FI35200653001_00001_H10"  # one per station in the head


def test_xbt_mapping_extra_tags(fm):
    raw = run(fm, "Medatlas_vertical_profiles_xbt_with_fall_rate_and_instruments.txt").metadata_raw
    assert raw["SDN_parameter_mapping DEPH"] == (
        "object=SDN:P01::ADEPZZ01 units=SDN:P06::ULAA instrument=SDN:L22::TOOL0263 fall_rate=SDN:L33::041"
    )
