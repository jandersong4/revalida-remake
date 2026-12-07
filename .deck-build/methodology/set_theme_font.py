from pathlib import Path
from zipfile import ZipFile
import sys

p = Path(sys.argv[1])
tmp = p.with_suffix('.fontfix.pptx')
with ZipFile(p) as src, ZipFile(tmp, 'w') as dst:
    for item in src.infolist():
        data = src.read(item.filename)
        if '/theme/' in item.filename and item.filename.endswith('.xml'):
            data = data.replace(b'typeface="Arial"', b'typeface="Aptos"')
        dst.writestr(item, data)
tmp.replace(p)
