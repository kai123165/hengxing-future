"""Fetch the selected editorial Qingdao photo and preserve its credit."""
from pathlib import Path
import json
from urllib.request import Request, urlopen

root = Path(__file__).resolve().parents[1] / 'public/images/destinations'
url = 'https://images.unsplash.com/photo-1732833416197-b3d8dcfbe058?auto=format&fit=max&fm=jpg&q=85&w=1400'
target = root / 'qingdao-rooftops.jpg'
if not target.exists():
    request = Request(url, headers={'User-Agent': 'HengxingFuture/1.0'})
    with urlopen(request, timeout=40) as response:
        photo = response.read()
        if not photo.startswith(b'\xff\xd8'):
            raise ValueError('Expected a JPEG photograph')
        target.write_bytes(photo)
credit = {'id':'qingdao-rooftops','description':'青岛红瓦老城与海岸','path':'/images/destinations/qingdao-rooftops.jpg',
          'author':'Hat Trick','license':'Unsplash License','licenseUrl':'https://unsplash.com/license',
          'source':'https://unsplash.com/photos/an-aerial-view-of-a-city-with-red-roofs-obeOYXrKv7w',
          'download':url,'changes':'Displayed with CSS object-fit and a gradient overlay.','bytes':target.stat().st_size}
credits_path = root / 'credits.json'
records = json.loads(credits_path.read_text(encoding='utf-8'))
records = [c for c in records if c['id'] != credit['id']] + [credit]
credits_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
print(credit['id'], credit['bytes'], credit['license'])
