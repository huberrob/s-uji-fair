import io
import os
import struct
import zipfile


class extractor:
    def __init__(self, type='zip', file_obj=None):
        self.type = type
        self.file_object = file_obj
        self.compression_handler = None
        self.compressed_files = {} #dict with file name as key and ioBytes content as value
        self.compressed_bytes = io.BytesIO()

    def unzip(self):
        if self.file_object:
            if self.type == 'zip':
                try:
                    with zipfile.ZipFile(self.file_object) as zipf:
                        for file_name in zipf.namelist():
                            file_content = zipf.read(file_name)
                            self.compressed_files[file_name] = io.BytesIO(file_content)
                except Exception as e:
                    print('Try to fix zip file: ', e)
                    flen = self.file_object.getbuffer().nbytes
                    self.file_object.seek(0)
                    lp = 0
                    while True:
                        lp += 1
                        try:
                            # Read and parse a file header (copied from zipfile)
                            fheader = self.file_object.read(zipfile.sizeFileHeader)
                            fheader = struct.unpack(zipfile.structFileHeader, fheader)
                            file_name = self.file_object.read(fheader[zipfile._FH_FILENAME_LENGTH])
                            if fheader[zipfile._FH_EXTRA_FIELD_LENGTH]:
                                self.file_object.read(fheader[zipfile._FH_EXTRA_FIELD_LENGTH])
                            zi = zipfile.ZipInfo()
                            zi.filename = file_name
                            zi.compress_size = fheader[zipfile._FH_COMPRESSED_SIZE]
                            if zi.compress_size > flen - self.file_object.tell():
                                zi.compress_size = flen - self.file_object.tell() - len(file_name)
                            zi.compress_type = fheader[zipfile._FH_COMPRESSION_METHOD]
                            zi.flag_bits = fheader[zipfile._FH_GENERAL_PURPOSE_FLAG_BITS]
                            zi.file_size = fheader[zipfile._FH_UNCOMPRESSED_SIZE]
                            if flen < zi.compress_size:
                                zi.compress_size = flen
                            zef = zipfile.ZipExtFile(fileobj=self.file_object, mode='rb', zipinfo=zi)
                            if zi.file_size > 0:
                                file_content = zef.read()
                                if file_content:
                                    if file_name.endswith(b'/'):
                                        os.mkdir(file_name)
                                    else:
                                        with open(file_name, 'wb') as f:
                                            f.write(file_content)
                                    #self.compressed_files[file_name] = file_content
                        except Exception as e:
                            print('Fix Zip error', e)
                            break

