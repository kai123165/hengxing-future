"""Download explicitly selected Commons photos with source/license records."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / 'public' / 'images' / 'destinations'
PHOTOS = [
    ('qingdao', '青岛栈桥与小青岛', 'Zhanqiao pier with Little Qingdao Isle.jpg', 'K.Y.K.Z.K.', '4.0'),
    ('xian', '西安城墙东南角', 'Xian City Wall.jpg', 'Kevinsmithnyc', '3.0'),
    ('jiuzhaigou', '九寨沟五花海', '1 jiuzhaigou valley wu hua hai 2011b.jpg', 'Chensiyuan', '4.0'),
    ('tianjin', '天津之眼与海河', 'View of the Tianjin Eye 20160824.jpg', 'そらみみ', '4.0'),
    ('xian-bell', '西安钟楼夜景', "Xi'an Bell Tower at night.jpg", 'TarnishedPath', '4.0'),
    ('tianjin-river', '天津海河市区夜景', 'Tianjin Haihe river downtown.jpg', 'Niklas Dougherty', '4.0'),
]

def download(photo):
    key, description, filename, author, version = photo
    normalized = filename.replace(' ', '_')
    digest = hashlib.md5(normalized.encode()).hexdigest()
    width = 960 if key.startswith('tianjin') else 1280
    url = f'https://thumb.wikimedia.org/wikipedia/commons/thumb/{digest[0]}/{digest[:2]}/{urllib.parse.quote(normalized)}/{width}px-{urllib.parse.quote(normalized)}'
    target = ROOT / f'{key}.jpg'
    if not target.exists():
        req = urllib.request.Request(url, headers={'User-Agent': 'HengxingFutureDesignPreview/1.0 (local travel project; photo attribution included)'})
        with urllib.request.urlopen(req, timeout=45) as response:
            data = response.read()
            if not data.startswith(b'\xff\xd8'):
                raise ValueError(f'{key}: response was not JPEG')
            target.write_bytes(data)
    return {'id': key, 'description': description, 'path': f'/images/destinations/{key}.jpg',
            'author': author, 'license': f'CC BY-SA {version}',
            'licenseUrl': f'https://creativecommons.org/licenses/by-sa/{version}/',
            'source': 'https://commons.wikimedia.org/wiki/File:' + urllib.parse.quote(filename.replace(' ', '_')),
            'download': url, 'changes': 'Wikimedia thumbnail; displayed using CSS object-fit and an overlay.',
            'bytes': target.stat().st_size}

if __name__ == '__main__':
    ROOT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(download, PHOTOS))
    credits_path = ROOT / 'credits.json'
    existing = json.loads(credits_path.read_text(encoding='utf-8')) if credits_path.exists() else []
    updated_ids = {record['id'] for record in records}
    records = [record for record in existing if record['id'] not in updated_ids] + records
    credits_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
    for record in records:
        print(record['id'], record['bytes'], record['license'])
