import struct
import sys
import time
import zipfile
import gzip
import json

import numpy as np
from lxml import etree
import os
from urllib.parse import urlparse
import regex as re
import io
import tarfile
import bz2
import olefile
from oletools import oleobj
import helper.byte_helper as bh
import helper.extraction_helper as eh

class mime_magic:
    
    # magic number for NETDF CDF\001
        
    def _get_magic_match_info(self, magics, mimetype, priority=50, name=None, ispack = False):
        magic_list=[]
        for mtm in magics:
            if mtm.get('value'):
                matchtype ='string'
                if mtm.get('type'):
                     matchtype =mtm.get('type')
                magic_list.append({
                                'offset':mtm.get('offset'),
                                'type': matchtype,
                                'name': name,
                                'value':mtm.get('value'),
                                'mask':mtm.get('mask'),
                                'mime':mimetype,
                                'priority':priority,
                                'is_package':ispack,
                                'submagic': self._get_magic_match_info(mtm.findall('{*}match'), mimetype)}
                            )
        return magic_list
        
    def __init__(self,strict=False,magic_file_path = None):
        self.bytelen = 5000000
        self.test_file = {} # dict (key=filename) of dicts {'name':'','ext':'','bytes':''}
        self.magic_ext_dict = {}
        self.magic_mime_list=[]
        self.magic_mime_dict={}
        self.magic_mime_index = {}
        self.magic_mime_info = {} # merged dict values taken from magic_mime_dict
        self.strict = strict
        self.mime_group = None
        self.found_mime = []
        self.ignore_mime_prefix = ['x-content', 'inode']
        base_path = os.path.abspath(os.path.dirname(__file__))
        if not magic_file_path:
            magic_file_path = os.path.join(base_path, 'magic','magic_mime_info.json')
        try:
            with open(magic_file_path) as mf:
                self.magic_mime_info = json.load(mf)
        except Exception as e:
            print('Magic Loading Error: ', e)
        if self.magic_mime_info:
            container_mimes = ['application/x-ole-storage', 'application/x-tar', 'application/x-bzip2',
                               'application/zip', 'application/gzip']
            prio_mime_list = []
            normal_mime_list = []
            for mime_key, mime_info in self.magic_mime_info.items():
                for ext, prio in mime_info.get('ext').items():
                    ext_entry = {
                        'mime': mime_key,
                        'alias': mime_info.get('alias'),
                        'priority': int(prio),
                        'parent': mime_info.get('parent')
                    }
                    if ext not in self.magic_ext_dict:
                        self.magic_ext_dict = [ext_entry]
                    else:
                        self.magic_ext_dict.append(ext_entry)
                for magic_info in mime_info.get('magic').values():
                    for magic_entry in magic_info:
                        magic_info_dict_entry = {
                            'offset': magic_entry.get('offset'),
                            'type': magic_entry.get('type'),
                            'value': magic_entry.get('value'),
                            'mask': magic_entry.get('mask'),
                            'mime': mime_key,
                            'parents': mime_info.get('parent'),
                            'priority': magic_entry.get('priority'),
                            'submagic': magic_entry.get('submagic')}
                        if mime_key in container_mimes:
                            prio_mime_list.append(magic_info_dict_entry)
                        else:
                            normal_mime_list.append(magic_info_dict_entry)
            self.magic_mime_list = prio_mime_list+normal_mime_list

        print('No of mimes loaded: ', len(self.magic_mime_info))

        try:
            container_json_path = os.path.join(base_path, 'magic', 'container_mime.json')
            with open(container_json_path) as cof:
                self.container_info = json.load(cof)
        except Exception as e:
            self.container_info ={}
            print(e)

    def _parent_path_generator(self, child_mime):
        if self.magic_mime_info.get(child_mime):
            if self.magic_mime_info[child_mime].get('parent'):
                yield self.magic_mime_info[child_mime].get('parent')[0]
                yield from self._parent_path_generator(self.magic_mime_info[child_mime].get('parent')[0])
            else:
                return






    def _get_container_mime(self, file_list):
        detected_mime = None
        #file list can also be a byte blocks
        #generic
        if not detected_mime:
            #flatten container list
            flat_list = []
            for le in file_list:
                if isinstance(le, list):
                    if len(le) ==1:
                        flat_list.append(le[0])
                else:
                    flat_list.append(le)
            file_list = flat_list

            for mime, file_name_list in self.container_info.items():
                for file_name in file_name_list:
                    if isinstance(file_name, str):
                        file_names =[file_name]
                    else:
                        file_names = file_name
                    if all(n in file_list for n in file_names):
                        detected_mime = mime
                        break
                if detected_mime:
                    break
        return detected_mime

    def _get_unique_container_files(self, container_files=[]):
        unique_files = {}
        #one file per extension
        for cf in container_files:
            cfp = cf.split('.',1)
            if len(cfp) == 2:
                unique_files[cfp[1]]= cfp[0]+'.'+cfp[1]
            else:
                unique_files['none'] = cfp[0]
        return list(unique_files.values())

    def _handle_container(self, file_obj, mime):
        #consider https://wummel.github.io/patool/
        container_mime = None
        file_obj.seek(0)
        container_files = []
        if  mime in ['application/x-ole-storage']:
            try:
                ole = olefile.OleFileIO(file_obj, raise_defects=100)
                container_files = ole.listdir()
                container_mime = self._get_container_mime(container_files)
            except Exception as e:
                print('Corrupt OLE File', e)
                pass
        elif mime in ['application/x-tar','application/x-bzip2']:
            #if '@PaxHeader' in str(file_obj.read(20)):
            file_obj.seek(0)
            with tarfile.open(fileobj=file_obj, ignore_zeros=True) as tf:
                tf.errorlevel = 0
                try:
                    container_files = tf.getmembers()
                except tarfile.ReadError as e:
                    print('READ ERROR', e)
                except Exception as e:
                    print('TAR Extraction ERROR (1): ', e)
                if container_files:
                    while True:
                        try:
                            n = tf.next()
                            if n.isreg():
                                comp_bytes = tf.extractfile(n)
                                self._file_open(io.BytesIO(comp_bytes.read()), parent_mime=mime)
                        except tarfile.ReadError as e:
                            print('TARFILE READ ERROR', e)
                            if n.name:
                                self._file_open(io.BytesIO(), parent_mime=mime)
                            break
                        except Exception as e:
                            print('TAR Extraction ERROR (2): ', e)
                            break
                elif mime == 'application/x-bzip2':
                    try:
                        comp_bytes =bz2.decompress(file_obj.getbuffer())
                        self._file_open(io.BytesIO(comp_bytes), parent_mime=mime)
                    except Exception as e:
                        print('BZIP2 ERROR: ', e)
        elif mime in ['application/zip']:
            #https://ejrh.wordpress.com/2012/05/15/fixing-a-zip-file/
            try:
                with zipfile.ZipFile(file_obj) as zipf:
                    container_files = zipf.namelist()
                    container_mime = self._get_container_mime(container_files)
                    if not container_mime:
                        for zfname in self._get_unique_container_files(container_files):
                            try:
                                comp_bytes = zipf.read(zfname)
                                self._file_open(io.BytesIO(comp_bytes), parent_mime=mime)
                            except Exception as e:
                                print('ERROR: ',e)
                                break
            except Exception as e:
                print('Zip file error: ', e)
                self._handle_corrupt_zipfile(file_obj)
        elif mime in ['application/gzip']:
            try:
                with gzip.GzipFile(fileobj = file_obj) as gzipf:
                    comp_bytes = gzipf.peek(100)
                    container_mime = self._get_container_mime(comp_bytes)
                    self._file_open(io.BytesIO(comp_bytes), parent_mime=mime)
            except Exception as e:
                print('GZIP Problem: ', e)
        return container_mime
    def _handle_corrupt_zipfile(self, file_obj):
        flen = file_obj.getbuffer().nbytes
        file_obj.seek(0)
        lp = 0
        fzip = zipfile.ZipFile(io.BytesIO(),mode='w')
        while True:
            lp += 1
            try:
                # Read and parse a file header (copied from zipfile)
                fheader = file_obj.read(zipfile.sizeFileHeader)
                #print(zipfile.sizeFileHeader,zipfile.structFileHeader,fheader)
                if len(fheader) >= 30:
                    fheader = struct.unpack(zipfile.structFileHeader, fheader)
                    file_name = file_obj.read(fheader[zipfile._FH_FILENAME_LENGTH])
                    if fheader[zipfile._FH_EXTRA_FIELD_LENGTH]:
                        file_obj.read(fheader[zipfile._FH_EXTRA_FIELD_LENGTH])
                    zi = zipfile.ZipInfo()
                    zi.filename = file_name
                    zi.compress_size = fheader[zipfile._FH_COMPRESSED_SIZE]
                    if zi.compress_size > flen - file_obj.tell():
                        zi.compress_size = flen - file_obj.tell() - len(file_name)
                    zi.compress_type = fheader[zipfile._FH_COMPRESSION_METHOD]
                    zi.flag_bits = fheader[zipfile._FH_GENERAL_PURPOSE_FLAG_BITS]
                    zi.file_size = fheader[zipfile._FH_UNCOMPRESSED_SIZE]
                    if flen < zi.compress_size:
                        zi.compress_size = flen
                    zef = zipfile.ZipExtFile(fileobj=file_obj, mode='rb', zipinfo=zi)
                    if zi.file_size > 0:
                        file_content = zef.read()
                        zip_object = io.BytesIO(file_content)
                        zip_object.seek(0)
                        self._file_open(zip_object, parent_mime='application/gzip')
                else:
                    break
            except Exception as e:
                exc_type, exc_obj, exc_tb = sys.exc_info()
                print('Fix Zip error: ', e, exc_type, exc_tb.tb_lineno)
                break
    def _file_open(self, test_file, parent_mime = None):
        boost_children = 0
        try:
            read_allowed = True
            '''if parent_mime:
                boost_children = 20
                if ('zip' in parent_mime or 'tar' in parent_mime) and not 'gzip' in parent_mime:
                    read_allowed = False'''
            test_file_path = None
            test_file_name=''
            test_file_extension = None
            test_file_byte_list = None
            if isinstance(test_file, str):
                test_file_path = test_file
                upf = urlparse(test_file)
                test_file_name = os.path.basename(upf.path)
                if '.' in test_file_name:
                    test_file_extension = test_file_name.rsplit('.', 1)[1]
                    test_file_extension = test_file_extension.replace('x-','')
                    if test_file_extension in ['ppt','doc','xls']:
                        #ole container have directory info at the end or so..
                        self.bytelen = -1
                if (not test_file_extension or test_file_extension in ['zip','tar','gzip','gtar','bzip2'] or self.strict) and test_file_path and read_allowed:
                    with open(test_file_path, 'rb') as mf:
                        test_file_content = mf.read(self.bytelen)
                        test_file_byte_list = list(test_file_content)
                        mf.close()
            elif isinstance(test_file, io.BytesIO) and read_allowed:
                test_file_content = test_file.read(self.bytelen)
                test_file_byte_list = list(test_file_content)
                test_file_name = hash(test_file_content)
            file_info = {
                'path': test_file_path,
                'name': test_file_name,
                'ext': test_file_extension,
                'bytes': test_file_byte_list,
                'mime': None
            }
            self.test_file[test_file_name]=file_info

            found_mime = self._detect_mime(file_info)

            #TODO: check mime types first then uncompress
            #container_mime = None
            if test_file_byte_list:
                container_mime = self._handle_container(io.BytesIO(bytearray(test_file_byte_list)), found_mime)
                if container_mime:
                    if self.test_file.get(test_file_name):
                        self.test_file[test_file_name]['mime'] = container_mime

        except Exception as e:
            print('OPen Error',e)
            exc_type, exc_obj, exc_tb = sys.exc_info()
            print('Fix Zip error: ', e, exc_type, exc_tb.tb_lineno)


    def guess_mime(self, file = None):
        self.found_mime = []
        if file:
            self.test_file={}
            self._file_open(file)
        if not self.found_mime:
            self.found_mime = self._get_mimes()
        return self.found_mime

    def _looks_like_text_file(self, test_file):
        if test_file.get('bytes'):
            bytes_to_test = test_file.get('bytes')[:512]
            if len(bytes_to_test)>=2 and (bytes_to_test[0:2] == [254,255] or bytes_to_test[0:2] ==[255,254]):
                return True
            elif len(bytes_to_test)>=2 and  bytes_to_test[0:3] == [239,187,191]:
                return True
            elif all((bt > 8 for bt in bytes_to_test)) and all((bt < 14 or bt > 26 for bt in bytes_to_test)) and all((bt != 11 for bt in bytes_to_test)) and all((bt < 28 or bt > 31 for bt in bytes_to_test)):
                return True
            else:
                return False
        else:
            return False
    '''def _is_data_and_magic_match(self, magic_record, test_file, sub=False, conflen = 0):
        filedata = test_file.get('bytes')
        offsets =  bh._get_magic_offsets2(magic_record)
        #print(offsets)
        mask = bh._get_mask_byte_list(magic_record)
        pattern = bh._get_magic_byte_list(magic_record)
        #https://specifications.freedesktop.org/shared-mime-info-spec/
        #Little-endian systems should reverse the order of groups of bytes in the value and mask if this is greater than one.
        if 'little' in magic_record.get('type'):
            mask.reverse()
            pattern.reverse()
        #if magic_record.get('mime') == "application/x-arc":
            #print([i for i, x in enumerate(filedata[1:-1]) if filedata[i] == 80 and filedata[i+1]== 111])
            #print('p: ', pattern, ''.join([chr(c) for c in pattern]),len(filedata), filedata[84:84+len(pattern)],offsets)
        limit = len(pattern)
        maskedpattern=[]
        maskeddata=[]
        match = False
        conoff = 0
        if filedata and pattern:
            npfiledata = np.array(filedata[offset[0],offset[1]])
            #print(pattern)
            offsetcandidates = np.where(npfiledata == pattern[0])[0]
            offsets = [o for o in offsetcandidates if o <= offsets[-1] and o >= offsets[0]]
            scanfiledata = filedata[offset:offset + len(pattern)]
            print(list(offsetcandidates))
            if list(offsetcandidates):
                for offset in offsetcandidates:
                    match = False
                    scanfiledata = filedata[offset:offset+len(pattern)]
                    if magic_record.get('type')=='regex':
                        rpattern = pattern
                        #print('REGEX   ', rpattern, ''.join([chr(c) for c in scanfiledata]))
                        if re.match(rpattern, ''.join([chr(c) for c in scanfiledata])):
                            conflen += len(pattern)
                            conoff = offset
                            match = True
                            break
                    else:
                        if mask:
                            for k, m in enumerate(mask):
                                if k<len(pattern) and k<len(scanfiledata):
                                    maskedpattern.append(m & pattern[k])
                                    maskeddata.append(m & scanfiledata[k])
                            if maskedpattern and maskedpattern == maskeddata:
                                conflen += len(pattern)
                                conoff = offset
                                match = True
                                break
                        else:
                            if pattern and pattern == scanfiledata:
                                conflen += len(pattern)
                                conoff = offset
                                match = True
                                break

        if match and magic_record.get('submagic'):
            print('submagic')
            match = False
            for submagic_record in magic_record.get('submagic'):
                submatchlen,soffset = self._is_data_and_magic_match(submagic_record, test_file, sub=True, conflen=conflen)
                if submatchlen > conflen:
                    match = True
                    #print('--------- submatch ----------')
                    conflen = submatchlen+conflen
                    conoff = soffset
                    break
                else:
                    conflen = 0

        return conflen, conoff'''

    def _is_data_and_magic_match2(self, magic_record, test_file, inconflen=0):
        debugmimes = ['application/x-docbook+xml', 'video/mp2t','image/x-kodak-kdc','application/msword','application/x-ole-storage']
        debugmimes =[]
        #print(magic_record.get('mime'))
        if magic_record.get('mime') in debugmimes :
            print('##################',magic_record.get('mime'))
        conflen = 0
        filedata = test_file.get('bytes')
        offsets = bh._get_magic_offsets(magic_record)
        mask = bh._get_mask_byte_list(magic_record)
        pattern = bh._get_magic_byte_list(magic_record)
        # https://specifications.freedesktop.org/shared-mime-info-spec/
        # Little-endian systems should reverse the order of groups of bytes in the value and mask if this is greater than one.
        if 'little' in magic_record.get('type'):
            mask.reverse()
            pattern.reverse()
        maskedpattern = []
        maskeddata = []
        match = False
        conoff = 0
        nooffset = 0
        if filedata and pattern:
            fpos = 0
            doscan = True
            nooffset += 1
            match = False
            if len(filedata) >= (offsets[1] + len(pattern)):
                scanfiledata = filedata[offsets[0]:(offsets[1] + len(pattern))]
            else:
                scanfiledata = filedata
            if magic_record.get('mime') in debugmimes:
                print('pattern: ',pattern)
                print('scanfiledata: ',scanfiledata)
                print('offsets: ', offsets)
            #if normal pattern check if the first byte is in scandata anyway otherwise skip
            if not mask and pattern[0] in scanfiledata:
                try:
                    fpos = scanfiledata.index(pattern[0])
                    scanfiledata = scanfiledata[fpos:]
                except:
                    doscan = False
                    pass
            else:
                doscan = False
            if magic_record.get('mime') in debugmimes :
                print(scanfiledata)

            if doscan:
                conflen = 0
                bytesscanfiledata = bytes(scanfiledata).decode('unicode-escape',errors="backslashreplace")

                rm = None
                if magic_record.get('type') == 'regex':
                    #print('regex: ',pattern)
                    if rm:
                        conflen = len(pattern)
                        conoff = rm.span()[0]
                        match = True
                else:
                    if mask:
                        #print('mask: ',pattern)
                        if (offsets[0] != offsets[1]):
                            print('MASK OFFSET PROBLEM')
                        for k, m in enumerate(mask):
                            if k < len(pattern) and k < len(scanfiledata):
                                maskedpattern.append(m & pattern[k])
                                maskeddata.append(m & scanfiledata[k])
                        if maskedpattern == maskeddata:
                            conflen = len(pattern)
                            conoff = offsets[0]
                            match = True
                            # break
                    else:
                        #print('no mask: ',pattern)
                        if bytes(pattern).decode('unicode-escape',errors="backslashreplace") in bytesscanfiledata:
                            conflen = len(pattern)
                            conoff = offsets[0]
                            match = True
                if not match:
                    conflen = 0
                else:
                    conflen = inconflen + conflen

                if match and magic_record.get('submagic'):
                    if magic_record.get('mime') in debugmimes :
                        print('>',inconflen, conflen)
                    if magic_record.get('submagic') != []:

                        match = False
                        if magic_record.get('mime') in  debugmimes :
                            print(inconflen, conflen)
                        #if conflen > 0:
                        for submagic_record in magic_record.get('submagic'):
                            if magic_record.get('mime') in debugmimes :
                                print(submagic_record)
                                print('###')
                            submatchlen, soffset = self._is_data_and_magic_match2(submagic_record, test_file, inconflen=conflen)
                            if magic_record.get('mime') in debugmimes :
                                print(' sub: ',inconflen, conflen, submatchlen,soffset)
                            if submatchlen > conflen:
                                conflen = submatchlen + conflen
                                conoff = soffset
                                if magic_record.get('mime') in debugmimes :
                                    print(' sub2: ', inconflen, conflen, submatchlen)
                                break
                            else:
                                conflen = 0
            else:
                conflen = 0
        else:
            conflen = 0
        if magic_record.get('mime') in debugmimes :
            print('fin: ',conflen, conoff, magic_record.get('mime'))
        return conflen, conoff

    def _get_mime_by_content(self, test_file=None, parent_mime = None):
        matches = {}
        ini_matches ={}
        matchlength = {}
        maxmatch = 2 #number of candidates, stop checking after two have been identified
        nomatches = 0
        loops = 0
        start_time = time.time()
        if test_file:
            # quick test if text or binary
            if self._looks_like_text_file(test_file):
                ini_matches['text/plain'] = (50, 1, 0, False)
            else:
                ini_matches['application/octet-stream'] = (50, 1, 0, True)
            # now go into details
            #print(self.magic_mime_list)
            for ml in self.magic_mime_list:
                #print(ml.get('mime'))
                loop_time = time.time()
                mlen, moff = self._is_data_and_magic_match2(ml, test_file)
                if mlen > 0:
                    nomatches += 1
                    matchlength[ml['mime']] = mlen
                    is_pack = ml.get('is_package')
                    priority = int(ml.get('priority')) or 50
                    #print('BY CONTENT ',ml['mime'], priority)
                    if ml['mime'] in matches:
                        if matches[ml['mime']][0]< priority:
                            matches[ml['mime']] = (priority,mlen, moff,is_pack)
                    else:
                        matches[ml['mime']] = (priority, mlen,moff,is_pack)
                loops += 1
                #if nomatches >=4:
                #    print('Goood...')
                #    break
                #print('Detect loop time: ', time.time()-loop_time)
            if not matches:
                matches = ini_matches
            else:
                if len(matches)>1:
                    for mk,mv in matches.items():
                        mv=list(mv)
                        #if mv[3]:
                        #    matches[mk] = (int(mv[0]/2),mv[1],mv[2],mv[3])
            #print(matches)
            #self.found_mime_list = matches
            #print('Loops: ',loops, time.time()-start_time)
        return matches
    
    def _get_mime_by_extension(self, test_file):
        ext = test_file.get('ext')
        matches = {}
        if ext:
            if ext in self.magic_ext_dict:
                ext_records = self.magic_ext_dict[ext]
                for ext_rec in ext_records:
                    if ext_rec.get('mime'):
                        matches[ext_rec.get('mime')] = (ext_rec.get('priority'),len(ext),1, ext_rec.get('is_package'))
            #self.found_mime_list = matches
        return matches
    def _get_mimes(self):
        mimes =[]
        for tf in self.test_file.values():
            mimes.append(tf.get('mime'))
        return mimes

    def _detect_mime(self, test_file, parent_mime=None):
        matches = {}
        ext_matches = {}
        con_matches = {}
        mimelist =[]
        maxmatch = None
        tf = test_file
        test_file_name = tf.get('name')
        #print('TEST FILE NAME: ',test_file_name)
        #test_file_list = self.test_file
        #for tf in test_file_list:
        if not self.strict:
            ext_matches = self._get_mime_by_extension(tf)
        if ext_matches:
            matches = ext_matches
        if not ext_matches or len(ext_matches)>1 or self.strict:
            con_matches = self._get_mime_by_content(tf, parent_mime)
        for cmk, cmv in con_matches.items():
            #print(cmv)
            if cmk in matches:
                matches[cmk] = (matches[cmk][0]+ cmv[0],matches[cmk][1]+ cmv[1], cmv[2], cmv[3])
            else:
                matches[cmk] = cmv
        maxmatch = None
        if matches:
            #(matches)
            sortedmatches = dict(sorted(matches.items(), key=lambda x: (x[1][0],x[1][1]),reverse=True))
            maxmatch = list(sortedmatches.keys())[0]
        mimelist.append((maxmatch, matches))
        tf['mime'] = maxmatch
        #self.test_file = test_file_list
        return maxmatch