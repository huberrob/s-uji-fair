"""Real example files that are not kept in the repository.

Set S_UJI_EXTRACT_SAMPLES to a folder with the sub folders sdn/, nasa_ames/, badc/, sinex/, office/ and esri/ (file
names as in the tests). A test whose file is missing is skipped, so the suite also runs without the folder.
"""

import os
from pathlib import Path

import pytest

ENV = "S_UJI_EXTRACT_SAMPLES"

# Files the tests use. Sources: SeaDataNet format examples; BADC NASA Ames examples by A. De Rudder (RAL, 2002,
# renamed from FFI-*.prn to FFI-*.na); CEDA/BADC MIDAS Open and MetDB Land SYNOP (BADC-CSV); Swarm normal equations
# of TU Graz and ASU; GFZ MGEX Bias-SINEX (ftp://ftp.gfz-potsdam.de/pub/GNSS/products/mgex/); office/: test files of
# pandas 2.2.3 (BSD-3-Clause), https://github.com/pandas-dev/pandas/tree/v2.2.3/pandas/tests/io/ (data/excel,
# data/stata, data/spss, sas/data); esri/: ArcGIS sample project, map package and toolboxes (Esri samples, provided by
# R. Huber).
FILES = {
    "sdn": [
        "Medatlas_timeseries_tidegauge.txt",
        "Medatlas_timeseries_tidegauge_with_instrument.txt",
        "Medatlas_trajectory_tsg_with_instrument.txt",
        "Medatlas_vertical_profiles_ctd.txt",
        "Medatlas_vertical_profiles_ctd_with_instruments.txt",
        "Medatlas_vertical_profiles_xbt_with_fall_rate_and_instruments.txt",
        "ODV_timeseries_chemical_data.txt",
        "ODV_timeseries_contaminant_in_biota.txt",
        "ODV_timeseries_contaminant_in_sediment.txt",
        "ODV_timeseries_tidegauge.txt",
        "ODV_timeseries_tidegauge_with_instrument.txt",
        "ODV_trajectory_tsg_with_instrument.txt",
        "ODV_vertical_profiles_contaminant_in_sediment.txt",
        "ODV_vertical_profiles_ctd.txt",
        "ODV_vertical_profiles_ctd_with_instruments.txt",
        "ODV_vertical_profiles_xbt_with_fall_rate_and_instruments.txt",
    ],
    "nasa_ames": [
        "FFI-1001-a.na",
        "FFI-1001-b.na",
        "FFI-1010.na",
        "FFI-1020-a.na",
        "FFI-1020-b.na",
        "FFI-2010-a.na",
        "FFI-2010-b.na",
        "FFI-2010-c.na",
        "FFI-2110.na",
        "FFI-2160.na",
        "FFI-3010.na",
        "FFI-4010.na",
    ],
    "badc": [
        "midas-open_uk-hourly-rain-obs_dv-202007_dumfriesshire_01023_eskdalemuir_qcv-1_2018.csv",
        "ukmo-metdb_lndsyn_20240202.csv",
        "ukmo-metdb_lndsyn_20240202_1.csv",
    ],
    "sinex": [
        "GBM0MGXRAP_20263340000_01D_01D_OSB.BIA",
        "GSWARM_NE_SABC_ASU_2014-08_01_IFG.snx",
        "normals_swarm1_2013-11.snx",
    ],
    "office": [
        "DEMO_G.xpt",
        "airline.sas7bdat",
        "labelled-num.sav",
        "paxraw_d_short.xpt",
        "stata-dta-partially-labeled.dta",
        "stata1_114.dta",
        "stata4_113.dta",
        "stata5_117.dta",
        "stata7_111.dta",
        "test1.sas7bdat",
        "test1.xls",
        "test1.xlsm",
        "test1.xlsx",
        "test_multisheet.xls",
        "umlauts.sav",
    ],
    "esri": [
        "Adjust_Sample_Data_Dates_Tools_pro.tbx",
        "Incident_Analysis_Tools_pro.tbx",
        "KestrelHabitatSuitability.aprx",
        "Sample_Tools.tbx",
        "water-distribution-network.mpk",
    ],
}


def sample(subdir: str, name: str) -> Path:
    """Path of an external example file, or skip the test."""
    root = os.environ.get(ENV)
    if not root:
        pytest.skip(f"{ENV} not set (folder with real example files)")
    path = Path(root) / subdir / name
    if not path.is_file():
        pytest.skip(f"example file missing: {path}")
    return path


if __name__ == "__main__":  # python tests/external_samples.py: which example files are present
    root = Path(os.environ.get(ENV, "."))
    for subdir, names in FILES.items():
        for name in names:
            print("ok     " if (root / subdir / name).is_file() else "MISSING", f"{subdir}/{name}")
