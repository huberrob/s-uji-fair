from parser_template import file_parser
import pandas as pd

class excel_parser(file_parser):
    def parse_content(self):
        pd.read_excel(io = self.content, sheet_name=None)
        return True

    def get_text(self):
        return True