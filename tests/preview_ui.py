"""Loopback-only UI fixture. Serves the production bundle with invented books; never opens a DB."""
from pathlib import Path
from copy import deepcopy

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
art = '/comics/lantern/cover.png'

@app.get(art)
def sample_cover():
    from fastapi.responses import FileResponse
    return FileResponse(ROOT / 'design_refs' / 'hero_art.png')

series = dict(series_id='lantern', title='灯市夜行', subtitle='一盏走失的花灯，引出长街旧事。',
              description='一盏走失的花灯，引出长街旧事。', tags=['上元', '长安'], era='大唐', cover_image=art,
              in_bookshelf=True, last_read_volume=1, last_read_page=2, last_read_at=1,
              volumes=[dict(series_id='lantern', volume_number=i, title=t, summary='入夜的灯市，仍有一封信待送。',
                            planned_pages=3, completed_pages=3, status='completed', cover_thumb=art)
                       for i, t in enumerate(('上元灯市', '雪夜寻灯'), 1)])

def library():
    titles = ['山河来信', '望江楼', '青瓷记', '海上明月', '桂雨长安', '旧城花影', '雪岭行舟', '春山归客']
    books = [series]
    for i in range(1, 80):
        item = deepcopy(series)
        sid = f'work{i:02}'
        item.update(series_id=sid, title=titles[(i-1) % len(titles)] + (f' · 外传{i//8}' if i > 8 else ''),
                    author=f'作者{i % 6 + 1}', cover_image='', in_bookshelf=False, last_read_at=0, tags=['山水' if i % 2 else '游记'])
        for volume in item['volumes']:
            volume.update(series_id=sid, cover_thumb='')
        books.append(item)
    return books

@app.get('/api/health')
def health(): return {'ok': True, 'local_db_healthy': True, 'redis_mode': 'memory'}

@app.get('/api/auth/me')
def who(): return {'username': '验收读者', 'role': 'reader'}

@app.get('/api/series')
def catalog(): return library()

@app.get('/api/novels')
def novels(): return {'ok': True, 'novels': []}

@app.get('/api/series/lantern/volumes/{volume}')
def pages(volume: int):
    if volume not in (1, 2): return JSONResponse({'detail': '卷目不存在'}, 404)
    return {'volume': series['volumes'][volume-1], 'pages': [dict(series_id='lantern', volume_number=volume,
        page_number=i, title=t, has_image=True, image_rel_path=art, bubbles=[], motion_config={},
        narration=t) for i, t in enumerate(('开市', '相逢', '归途'), 1)]}

@app.post('/api/progress')
def save(body: dict):
    series.update(last_read_volume=body['volume_number'], last_read_page=body['page_number'], last_read_at=2)
    return {'ok': True}

@app.delete('/api/bookshelf/lantern')
def remove():
    series['in_bookshelf'] = False
    return {'ok': True, 'in_bookshelf': False}

@app.post('/api/bookshelf/lantern/toggle')
def toggle():
    series['in_bookshelf'] = not series['in_bookshelf']
    return {'ok': True, 'in_bookshelf': series['in_bookshelf']}

app.mount('/design-refs', StaticFiles(directory=ROOT / 'design_refs'))
app.mount('/', StaticFiles(directory=ROOT / 'frontend' / 'dist', html=True))

if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=18744, access_log=False)
