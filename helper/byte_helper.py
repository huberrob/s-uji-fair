import re

def _get_encoding(value):
    print('-----------------')
    try:
        value = value.encode()
        print('Deafult', value.decode('unicode_escape'))
    except:
        try:
            value = value.encode('utf-8')
            print('UTF-8', value.decode('unicode_escape'))
        except:
            try:
                value = value.encode('utf-16')
                print('UTF-16', value.decode('unicode_escape'))
            except:
                print('No encoding found', value)
                pass
    print('----+++++---------')


def _is_big(value):
    ret = False
    if str(value).startswith('0x'):
        l = len(str(value))-2
        if l % 4 == 0:
            ret = True
    return ret

def _get_big_generic(value):
    ret =[]
    value = value.replace('0x', '')
    ret = list(bytearray.fromhex(value))
    return ret

def _clean_bytes( value):
    value = re.sub(r'\\\\\0*(?=\\|\s|$)', r'\\x00', value)
    value = re.sub(r'\\x([a-z])(?=\\|\s|$)', r'\\\1', value)
    #value = value.replace(r'\x00','')
    return value


def _get_cbyte_ord(value):
    if len(value) <= 4 and '0x' in value:
        return [int(value, 0)]
    else:
        return []


def _get_cbig32_ord( value):
    ret = []
    if value.isnumeric():
        if int(value) <= 255:
            ret = [0,0,0,int(value)]
        else:
            value = str(hex(int(value)))
    if len(value) == 10 and '0x' in value:
        value = value.replace('0x', '')
        ret = list(bytearray.fromhex(value))
    #print(value, ret)
    return ret


def _get_cbig16_ord( value):
    ret = []
    if value.isnumeric():
        if int(value) <= 255:
            ret = [0,0,0,int(value)]
        else:
            value = str(hex(int(value)))
    if len(value) == 6 and '0x' in value:
        value = value.replace('0x', '')
        ret = list(bytearray.fromhex(value))
    return ret


def _get_clittle32_ord(value):
    ret = []
    big = _get_cbig32_ord(value)
    if len(big) > 0:
        big.reverse()
        ret = big
    return ret


def _get_clittle16_ord(value):
    ret = []
    big = _get_cbig16_ord(value)
    if len(big) > 0:
        big.reverse()
        ret = big
    return ret


def _get_magic_byte_list(magic_record):
    pattern = []
    if magic_record.get('value'):
        value = magic_record.get('value')
        #_get_encoding(value)
        if _is_big(value):
            magic_record['type'] = 'big'
        if magic_record.get('type') == 'big':
            pattern = _get_big_generic(value)
        elif magic_record.get('type') == 'string':
            value = value.replace(r'\ ', r'\\ ')
            value = _clean_bytes(value)
            value = value.encode().decode('unicode_escape')
            pattern = [ord(c) for c in value]
            #print('string: ', pattern)
        elif magic_record.get('type') == 'byte':
            pattern = _get_cbyte_ord(value)
        elif magic_record.get('type') in ['big32', 'host32']:
            pattern = _get_cbig32_ord(value)
        elif magic_record.get('type') in ['big16', 'host16']:
            pattern = _get_cbig16_ord(value)
        elif magic_record.get('type') == 'little32':
            pattern = _get_clittle32_ord(value)
        elif magic_record.get('type') == 'little16':
            pattern = _get_clittle16_ord(value)
        elif magic_record.get('type') == 'regex':
            pattern = value.encode().decode('unicode_escape')
        #print(pattern)
    return pattern


def _get_mask_byte_list(magic_record):
    mask = magic_record.get('mask')
    if mask:
        return list(bytes.fromhex(mask.replace('0x', '')))
    else:
        return []


def _get_magic_offsets(magic_record, parentoffset=0):
    parentoffset = 0
    offsets = [0,0]
    try:
        if magic_record.get('offset'):
            if ':' in magic_record.get('offset'):
                offset_range = magic_record.get('offset').split(':')
                # print(offset_range[0],offset_range[1])
                #offsets = list(range(int(offset_range[0]) + parentoffset, int(offset_range[1]) + parentoffset))
                offsets = [int(offset_range[0]),int(offset_range[1])]
            else:
                offsets = [int(magic_record.get('offset')), int(magic_record.get('offset'))]
                #offsets = [int(magic_record.get('offset'))]
    except Exception as e:
        print('_get_magic_offest error: ', e,  magic_record)
    return offsets
def _get_magic_offsets2(magic_record, parentoffset=0):
    parentoffset = 0
    offsets = [0]
    try:
        if magic_record.get('offset'):
            if ':' in magic_record.get('offset'):
                offset_range = magic_record.get('offset').split(':')
                # print(offset_range[0],offset_range[1])
                offsets = list(range(int(offset_range[0]) + parentoffset, int(offset_range[1]) + parentoffset))
                #offsets = [int(offset_range[0]),int(offset_range[1])]
            else:
                #offsets = [0, int(magic_record.get('offset'))]
                offsets = [int(magic_record.get('offset'))]
    except Exception as e:
        print('_get_magic_offest error: ', e,  magic_record)
    return offsets