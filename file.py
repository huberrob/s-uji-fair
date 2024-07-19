import os
import io
import zipfile
import regex as re


class file_magic:
    def __init__(self, file=None, bytelen=-1):
        self.file_content = None
        if isinstance(file, str):
            with open(file, 'rb') as mf:
                self.file_content = mf.read(bytelen)
        elif isinstance(file, io.BytesIO):
            self.file_content = file.read(bytelen)


    def get_text_content(self, byte_list, ext=None):
        byteio = io.BytesIO(bytearray(byte_list))
        byteio.seek(0)
        newstr=''
        if 'xlsx' in ext:
            with zipfile.ZipFile(byteio) as zipf:
                newstr = str(zipf.read('xl/sharedStrings.xml'))
        else:
            bytes_to_test = byte_list
            #newstr = ''.join(chr(bt) if bt in range(65, 92) or bt in range(97, 123) else ' ' for bt in bytes_to_test)
            newstr = ''.join(chr(bt) if bt > 8  and (bt < 14 or bt > 26) and bt != 11 and (bt < 28 or bt > 31) else ' ' for bt in bytes_to_test)
            newstr = re.sub(r'\s+.{,3}(?=\s+)',r' ', newstr)
        newstr = re.sub(r'\s+', ' ', newstr)
        return newstr


