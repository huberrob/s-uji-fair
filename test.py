import time

from mime import mime_magic
from file import file_magic
from helper.magic_import_helper import magic_import
import tika
from tika import detector
import tracemalloc

import io
import os
import pathlib
import json
digital_corpora_dir = 'C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body'
#digital_corpora_dir = 'C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files'
digital_corpora_dir = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\shared-mime-info-master\\tests\\mime-detection"



test_file = 'C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\conc_sic87_naics97'
test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\887\\887926.ppt"
test_file = 'C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\s01_r02_FUNC.nii'
test_file = 'C:\\Users\\Robert\\Downloads\\ili2014TwitterArchive.xls'
test_file = "C:\\Users\\Robert\\Documents\\MARMIC.zip"
test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\ne_10m_reefs.shp"
#test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\sxd_empty_run.raw"
#test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\NCI60.rds"
test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\shared-mime-info-master\\tests\\mime-detection\\json_object.json"
test_file = "C:\\Users\\Robert\\Documents\\dartest.1.dar"
#test_file ="C:\\Users\\Robert\\Documents\\ARC-SAMPLE-20060928223931-00000-gojoblack.arc\\ARC-SAMPLE-20060928223931-00000-gojoblack.arc"
test_file = "C:\\Users\\Robert\\Documents\\test.arc"
test_file = "C:\\Users\\Robert\\Documents\Jupyter\\file_magic\\shared-mime-info-master\\tests\\mime-detection\\libldap-2.4.so.2"

test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\ColorByStrandDemo.bed"
test_file ="C:\\Users\\Robert\\Downloads\\yf17.cgns\\yf17final.cgns"
test_file="C:\\Users\\Robert\\Downloads\\example.dib"
test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\science_files\\ne_10m_reefs.shp"
test_file="C:\\Users\\Robert\\Downloads\\albers27.tif"
test_file="C:\\Users\\Robert\\Downloads\\SriCampus000.x3d"
test_file="C:\\Users\\Robert\\Downloads\\pcb-fabrication-data-test-file-1_en.zip"
test_file="C:\\Users\Robert\\Downloads\\NX_TurboCharger.zip"
test_file ="C:\\Users\\Robert\\Downloads\\sample_960x400_ocean_with_audio.vob"
test_file ="C:\\Users\\Robert\\Downloads\\StateCommitteeTestimonyMini.cdf"
#test_file = "C:\\Users\\Robert\Downloads\\wolfr.cdf"
test_file="C:\\Users\Robert\\Downloads\\dose-PDD-Dose.root"
test_file ="C:\\Users\\Robert\\Downloads\\mRhino.u3d"
test_file ="C:\\Users\\Robert\\Downloads\\mRhino.fbx"
test_file ="C:\\Users\\Robert\\Downloads\\Rock_Medium_SPR.fbx"
test_file ="C:\\Users\\Robert\\Downloads\\saline day 1 SE-CSC-RAW-Ch1_.nex"
test_file ="C:\\Users\\Robert\\Downloads\\BrussBench_without_photovoltaics.dsb"
test_file ="C:\\Users\\Robert\\Downloads\\Annotations.json"
test_file = "C:\\Users\\Robert\\Downloads\\Jaffa_2_Bibliography.ris"
#test_file= "C:\\Users\\Robert\\Downloads\\Kappelmann-etal_2024.iso19139.xml"
#test_file ="C:\\Users\\Robert\\Downloads\\MessageDefinition-BARS-MessageDefinition-ServiceRequest-Request-Referral.xml"
test_file = "C:\\Users\\Robert\\Downloads\\sample.pst"
#"C:\Users\Robert\Documents\Jupyter\file_magic\digital_corpora_body\989\989699.ps"
test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\989\\989699.psss"
test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\308\\308180.doc"
#test_file = "C:\\Users\\Robert\\Documents\\test.zip"
test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\061\\061561.jpg"
test_file ="C:\\Users\\Robert\\Downloads\\1718864776_P000439.kdc"
#test_file ="C:\\Users\\Robert\\Downloads\\1718864783_RAW_KODAK_DC120.KDC"
#test_file ="C:\\Users\\Robert\\Downloads\\Base.prt"
#test_file ="C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\549\\549375.gif"
test_file = "C:\\Users\\Robert\\Downloads\\latest-datasets.rss"
test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\149\\149391.xls"
test_file = "C:\\Users\\Robert\\Documents\\Jupyter\\file_magic\\digital_corpora_body\\808\\808956.xml"

importer = magic_import()
importer.save()
fh = mime_magic(strict=True)

ext_dict = fh.magic_mime_dict
with open('C:\\Users\\Robert\\Documents\\Jupyter\\magic_mime_dict.json','w+', encoding='utf-8') as mf:
    json.dump(ext_dict, mf)
#print(ext_dict)
n = 0
for path, subdirs, files in os.walk(digital_corpora_dir):
    for name in files:
        n+=1
        #tracemalloc.start()
        test_file = os.path.join(path, name)
        #print('TEST FILE: ', test_file)
        mime = fh.guess_mime(test_file)
        tika_mime = detector.from_file(test_file)
        if tika_mime not in mime:
            print('FILE:  ', test_file)
            print('Huh ... conflict')
            print('TIKA guess:', tika_mime)
            print('MIME: ', name, mime, n)




#fh = mime_magic(test_file, strict=True)
#print('MIME 2: ',test_file, fh.mimes(),'###',fh.is_text,'###', fh.found_mimes())
#print(fh.get_mime_by_content())
#ft = file_magic(test_file)
mime = fh.guess_mime(test_file)
print('TEST: ', mime, test_file )
for fmime in mime:
    print(' MIME INFO: ', fh.magic_mime_info.get(fmime ))
#tika_start_time = time.time()
#print('TIKA guess:',detector.from_file(test_file))
#print('TIKA time: ',time.time()-tika_start_time)
#print(fh.magic_mime_dict)
#print(fh.looks_like_text_file())