import struct
import zipfile
import gzip
import json
from lxml import etree
import os

class magic_import:

    def _get_magic_match_info(self, magics, source):
        magic_list = []
        if len(magics)>0:
            priority = magics[0].getparent().get('priority') or 50
        for mtm in magics:
            if mtm.get('value'):
                matchtype = 'string'
                if mtm.get('type'):
                    matchtype = mtm.get('type')
                magic_list.append({
                    'source':source,
                    'offset': mtm.get('offset'),
                    'type': matchtype,
                    'value': mtm.get('value'),
                    'mask': mtm.get('mask'),
                    'priority': priority,
                    'submagic': self._get_magic_match_info(mtm.findall('{*}match'), source)}
                )
        return magic_list

    def __init__(self, strict=False, magic_file_path=None):
        self.bytelen = 1000000
        self.test_file = {}  # dict (key=filename) of dicts {'name':'','ext':'','bytes':''}
        self.magic_ext_dict = {}
        self.magic_mime_dict = {}
        self.magic_mime_info = {}  # merged dict values taken from magic_mime_dict
        self.strict = strict
        self.mime_group = None
        self.found_mime = []
        self.ignore_mime_prefix = ['x-content', 'inode']
        self.helper_path = os.path.abspath(os.path.dirname(__file__))
        self.magic_path = os.path.join(self.helper_path,'..','magic')

        if not magic_file_path:
            for magic_file in sorted(os.listdir(os.path.join(self.helper_path, 'magic_xml_files')), reverse=True):
                if magic_file.endswith('.xml'):
                    print(magic_file)
                    magic_file_path = os.path.join(self.helper_path, 'magic_xml_files', magic_file)
                    # print('LOADING: ', magic_file_path)
                    if 'tika' in magic_file:
                        self._load_tika_info_db(magic_file_path)
                    else:
                        self._load_shared_mime_info_db(magic_file_path)
                    ## sort mime dict by prio:
                    c_magic_ext_dict = {}
                    for md in self.magic_ext_dict:
                        c_magic_ext_dict[md] = sorted(self.magic_ext_dict[md], key=lambda d: d['priority'],
                                                      reverse=True)
                    self.magic_ext_dict = c_magic_ext_dict
            print('No of mimes loaded: ', len(self.magic_mime_dict))
        else:
            self._load_shared_mime_info_db(magic_file_path)
        # merge and full parent list (parents of parents)
        for mime_key, mime_info_list in self.magic_mime_dict.items():
            self.magic_mime_info[mime_key] = {'ext': {}, 'parent': [], 'alias': [], 'magic':{},'source':[],'comment': None}
            for mime_info_entry in mime_info_list:
                if mime_info_entry.get('ext'):
                    self.magic_mime_info[mime_key]['ext'].update(mime_info_entry.get('ext'))
                if mime_info_entry.get('parent'):
                    self.magic_mime_info[mime_key]['parent'].extend(mime_info_entry.get('parent'))
                    self.magic_mime_info[mime_key]['parent'] = list(set(self.magic_mime_info[mime_key]['parent']))
                if mime_info_entry.get('alias'):
                    self.magic_mime_info[mime_key]['alias'].extend(mime_info_entry.get('alias'))
                    self.magic_mime_info[mime_key]['alias'] = list(set(self.magic_mime_info[mime_key]['alias']))
                if mime_info_entry.get('comment'):
                    self.magic_mime_info[mime_key]['comment'] = mime_info_entry.get('comment')
                if mime_info_entry.get('magic'):
                    self.magic_mime_info[mime_key]['magic'][os.path.basename(mime_info_entry.get(('magic_file')))] = mime_info_entry.get('magic')
        #clean and prioitize
        self._set_magic_mime_info_parents()
        #TODO IMPROVE??
        # prioritize TIKA against shared_mime_info
        for in_mime_key, in_mime_dict in self.magic_mime_info.items():
            if 'tika_magic.xml' in in_mime_dict.get('magic').keys() and 'shared_mime_info.xml' in in_mime_dict.get('magic').keys():
                fmi = 0
                for f_magic in self.magic_mime_info[in_mime_key]['magic']['shared_mime_info.xml']:
                    self.magic_mime_info[in_mime_key]['magic']['shared_mime_info.xml'][fmi]['priority'] = int(int(f_magic['priority'])*0.75)
                    fmi+=1
        print('No of mimes loaded: ', len(self.magic_mime_info))


    def _parent_path_generator(self, child_mime):
        if self.magic_mime_info.get(child_mime):
            if self.magic_mime_info[child_mime].get('parent'):
                yield self.magic_mime_info[child_mime].get('parent')[0]
                yield from self._parent_path_generator(self.magic_mime_info[child_mime].get('parent')[0])
            else:
                return

    def _set_magic_mime_info_parents(self):
        cache_mime_info_dict = self.magic_mime_info
        for cache_mime, cache_mime_info in cache_mime_info_dict.items():
            self.magic_mime_info[cache_mime]['parent'] = list(self._parent_path_generator(cache_mime))

    def _set_xml_root_magic(self, mimetype, name, mt):

        root_magic = []
        for rootxml in mt.findall('{*}root-XML'):
            if rootxml.get('localName'):
                #xmlmagic_list.append(r'[<:]'+rootxml.get('localName')+'[\s>]')
                root_magic.append({
                    'offset': '0:1024',
                    'type': 'regex',
                    'name': name,
                    'value': r'[<:]'+rootxml.get('localName')+'[\s>]',
                    'mask': None,
                    'mime': mimetype,
                    'priority': 60,
                    'is_package': False,
                    'submagic': None})
                #xmlmagic_list.append('<' + rootxml.get('localName'))
            if rootxml.get('namespaceURI'):
                root_magic.append({
                    'offset': '0:1024',
                    'type': 'string',
                    'name': name,
                    'value': '"'+ rootxml.get('namespaceURI') + '"',
                    'mask': None,
                    'mime': mimetype,
                    'priority': 60,
                    'is_package': False,
                    'submagic': None})
        return root_magic

    def _load_shared_mime_info_db(self, magic_file_path):
        # try:
        if 1 == 1:
            fmtree = etree.parse(magic_file_path)
            for mt in fmtree.findall('{*}mime-type'):
                mimetypes = []
                mimetype = mt.get('type')
                if mimetype.split('/')[0] not in self.ignore_mime_prefix:
                    mimetypes.append(mimetype)
                    mime_alias = []
                    aliases = mt.findall('{*}alias')
                    if aliases:
                        for alias in aliases:
                            mimetypes.append(alias.get('type'))
                            mime_alias.append(alias.get('type'))
                    ex_acr = mt.find('{*}expanded-acronym')
                    name = ''
                    if ex_acr is not None:
                        name = ex_acr.text
                    else:
                        com = mt.find('{*}comment')
                        if com is not None:
                            name = com.text
                    parent_mimes = mt.findall('{*}sub-class-of')

                    generic_icon = mt.find('{*}generic-icon')
                    is_package = False
                    if generic_icon is not None:
                        if generic_icon.get('name') == 'package-x-generic':
                            is_package = True
                    parent_mime_list = []
                    for parent_mime in parent_mimes:
                        if parent_mime.get('type'):
                            parent_mime_list.append(parent_mime.get('type'))
                    if len(parent_mime_list) > 1 and 'application/x-executable' not in parent_mime_list and 'image/x-dcraw' not in parent_mime_list:
                        print('MORE PARNETS: ', mimetype, len(parent_mimes))
                    mime_ext = {}
                    file_ext_patterns = mt.findall('{*}glob')
                    expmimes = []
                    for allmt in mimetypes:
                        if '/x-' in allmt:
                            expmime = str(allmt).replace('/x-', '/')
                            expmimes.append(expmime)
                    mimetypes.extend(expmimes)
                    mimetypes = list(set(mimetypes))
                    for file_ext_pattern in file_ext_patterns:
                        # file_ext_dict[file_ext_pattern.get('pattern')] = file_ext_pattern.get('weight')
                        prio = file_ext_pattern.get('weight') or 50
                        if mimetype == 'application/octet-stream':
                            prio = 40
                        file_ext = file_ext_pattern.get('pattern').replace('*.', '')
                        mime_ext[file_ext] = prio
                        #mime_ext.append(file_ext)

                    magic_info = self._set_xml_root_magic(mimetype, name, mt)
                    if 'my' in magic_file_path:
                        print(name, magic_info)
                    for magics in mt.findall('{*}magic'):
                        magic_info.extend(self._get_magic_match_info(magics,  os.path.basename(magic_file_path)))

                    mime_entry = {
                        'ext': mime_ext,
                        'alias': mime_alias,
                        'parent': parent_mime_list,
                        'magic_file': magic_file_path.split('\\')[-1],
                        'comment': name,
                        'magic': magic_info
                    }
                    if not self.magic_mime_dict.get(mimetype):
                        self.magic_mime_dict[mimetype] = [mime_entry]
                    else:
                        self.magic_mime_dict[mimetype].append(mime_entry)

            # except Exception as e:
            #    print(e)
        return True

    def _load_tika_info_db(self, tika_file_path):
        fmtree = etree.parse(tika_file_path)
        for mt in fmtree.findall('{*}mime-type'):
            mimetypes = []
            mimetype = mt.get('type')
            if mimetype.split('/')[0] not in self.ignore_mime_prefix:
                mimetypes.append(mimetype)
                aliases = mt.findall('{*}alias')
                mime_alias = []
                if aliases:
                    for alias in aliases:
                        mimetypes.append(alias.get('type'))
                        mime_alias.append(alias.get('type'))
                generic_icon = mt.find('{*}generic-icon')
                is_package = False
                if generic_icon is not None:
                    if generic_icon.get('name') == 'package-x-generic':
                        is_package = True
                parent_mimes = mt.findall('{*}sub-class-of')
                if len(parent_mimes) > 1:
                    print('MORE PARNETS: ', mimetype, len(parent_mimes))
                parent_mime_list = []
                for parent_mime in parent_mimes:
                    if parent_mime.get('type'):
                        parent_mime_list.append(parent_mime.get('type'))
                mime_ext = {}
                file_ext_patterns = mt.findall('{*}glob')
                name = ''
                com = mt.find('{*}_comment')
                if com is not None:
                    name = com.text
                # if not file_ext_patterns:
                #    print('GLOB MISSING: ', mimetype)
                expmimes = []
                for allmt in mimetypes:
                    if '/x-' in allmt:
                        expmime = str(allmt).replace('/x-', '/')
                        expmimes.append(expmime)
                mimetypes.extend(expmimes)
                mimetypes = list(set(mimetypes))
                for file_ext_pattern in file_ext_patterns:
                    # file_ext_dict[file_ext_pattern.get('pattern')] = file_ext_pattern.get('weight')
                    weight = file_ext_pattern.get('weight')
                    if not weight:
                        weight = 50
                    if mimetype == 'application/octet-stream':
                        weight = 40
                    ext_entry = {
                        'mime': mimetype,
                        'all_mimes': mimetypes,
                        'priority': int(weight),
                        'parent': parent_mime_list,
                        'is_package': is_package
                    }
                    file_ext = file_ext_pattern.get('pattern').replace('*.', '')
                    mime_ext[file_ext] = weight
                    #mime_ext.append(file_ext)
                    # print(file_ext,ext_entry)
                    if not self.magic_ext_dict.get(file_ext):
                        self.magic_ext_dict[file_ext] = [ext_entry]
                    else:
                        self.magic_ext_dict[file_ext].append(ext_entry)
                # set magic
                magic_info = self._set_xml_root_magic(mimetype, name, mt)
                for magics in mt.findall('{*}magic'):
                    magic_info.extend(self._get_magic_match_info(magics, os.path.basename(tika_file_path)))
                mime_entry = {
                    'ext': mime_ext,
                    'alias': mime_alias,
                    'parent': parent_mime_list,
                    'magic_file': tika_file_path.split('\\')[-1],
                    'comment': name,
                    'magic': magic_info
                }
                if not self.magic_mime_dict.get(mimetype):
                    self.magic_mime_dict[mimetype] = [mime_entry]
                else:
                    self.magic_mime_dict[mimetype].append(mime_entry)
        return True

    def save(self):
        try:
            magic_mime_info_path = os.path.join(self.magic_path, 'magic_mime_info.json')
            with open(magic_mime_info_path, 'w+') as mof:
                json.dump(self.magic_mime_info,mof)
            print('############### saved')
        except Exception as e:
            self.container_info = {}
            print(e)