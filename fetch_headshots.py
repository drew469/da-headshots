"""Fetch player headshots into headshots/<slug>.<ext>.

Reads players.txt:  lines like "nfl: Barry Sanders"  (league prefix: nfl, nba, mlb, nhl, wnba, soccer, college-football, mens-college-basketball)
Sources, in order:
  1. ESPN player headshot (clean cutout, transparent PNG) — found via ESPN's public search API
  2. Wikipedia lead image (good for retired legends ESPN doesn't carry)
Skips players already in headshots/. Writes report.md (what was found where / what's missing) and sources.json.
"""
import json, os, re, sys, time, unicodedata, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'headshots')
UA = 'DailyAthleteHeadshotBot/1.0 (github.com/drew469/da-headshots)'
os.makedirs(OUT, exist_ok=True)

ESPN_SPORT = {'nfl': 'football', 'college-football': 'football', 'nba': 'basketball', 'wnba': 'basketball',
              'mens-college-basketball': 'basketball', 'mlb': 'baseball', 'nhl': 'hockey', 'soccer': 'soccer'}
WIKI_HINT = {'nfl': 'American football', 'college-football': 'American football', 'nba': 'basketball', 'wnba': 'basketball',
             'mens-college-basketball': 'basketball', 'mlb': 'baseball', 'nhl': 'ice hockey', 'soccer': 'footballer'}


def slug(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def norm(s):
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    s = re.sub(r'\b(jr|sr|ii|iii|iv)\.?$', '', s.lower().strip())
    return re.sub(r'[^a-z0-9]', '', s)


def get(url, as_json=False, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
                return json.loads(data) if as_json else (data, r.headers.get('Content-Type', ''))
        except urllib.error.HTTPError as e:
            if e.code in (404, 400):
                return None
            time.sleep(1 + i)
        except Exception:
            time.sleep(1 + i)
    return None


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def espn_candidates(name, league):
    """Return ESPN athlete ids whose name matches, trying a few public search endpoints."""
    q = urllib.parse.quote(name)
    urls = [
        f'https://site.web.api.espn.com/apis/common/v3/search?query={q}&type=player&limit=10',
        f'https://site.web.api.espn.com/apis/search/v2?query={q}&limit=10&type=player',
        f'https://site.api.espn.com/apis/search/v2?query={q}&limit=10',
    ]
    ids = []
    for u in urls:
        data = get(u, as_json=True)
        if not data:
            continue
        for d in walk(data):
            nm = d.get('displayName') or d.get('name') or d.get('fullName') or ''
            if norm(nm) != norm(name):
                continue
            blob = json.dumps(d).lower()
            aid = d.get('id') or d.get('uid', '').split('~a:')[-1]
            m = re.search(r'/(?:players|player)/(?:_/id/)?(\d+)', blob) if not str(aid).isdigit() else None
            if m: aid = m.group(1)
            if not str(aid).isdigit():
                continue
            # prefer matches that mention the league/sport
            score = (league in blob) * 2 + (ESPN_SPORT.get(league, '') in blob)
            ids.append((score, str(aid)))
        if ids:
            break
    ids.sort(key=lambda x: -x[0])
    seen, out = set(), []
    for _, a in ids:
        if a not in seen:
            seen.add(a); out.append(a)
    return out[:3]


CORE = {'nfl': 'football/leagues/nfl', 'nba': 'basketball/leagues/nba', 'wnba': 'basketball/leagues/wnba', 'mlb': 'baseball/leagues/mlb',
        'nhl': 'hockey/leagues/nhl', 'college-football': 'football/leagues/college-football',
        'mens-college-basketball': 'basketball/leagues/mens-college-basketball'}

def espn_name(aid, league):
    """Look up who an ESPN athlete id actually is. Returns displayName or None if it can't be checked."""
    if league not in CORE:
        return None
    d = get(f'https://sports.core.api.espn.com/v2/sports/{CORE[league]}/athletes/{aid}', as_json=True)
    return (d or {}).get('displayName')


def try_espn(name, league):
    cands = espn_candidates(name, league)
    DEBUG.append(f'{name}: espn candidates={cands}')
    for aid in cands:
        who = espn_name(aid, league)
        DEBUG.append(f'{name}: espn id {aid} is {who}')
        if who and norm(who) != norm(name):
            continue
        url = f'https://a.espncdn.com/i/headshots/{league}/players/full/{aid}.png'
        r = get(url)
        if r and len(r[0]) > 5000:
            return r[0], 'png', url
    return None


DEBUG = []

POSITIONS = {'nfl': ['running back', 'wide receiver', 'quarterback', 'linebacker', 'defensive end', 'cornerback', 'tight end', 'safety', 'offensive tackle'],
             'nba': ['basketball, born'], 'mlb': ['baseball', 'pitcher', 'outfielder', 'infielder']}

def try_wiki_rest(name, league, title_override=None):
    hint = WIKI_HINT.get(league, '')
    titles = [title_override] if title_override else ([f'{name} ({hint})'] if hint else []) + [name] + [f'{name} ({p})' for p in POSITIONS.get(league.split('-')[0], [])]
    for title in titles:
        data = get('https://en.wikipedia.org/api/rest_v1/page/summary/' + urllib.parse.quote(title.replace(' ', '_')), as_json=True)
        DEBUG.append(f'{name}: rest[{title}] -> {"none" if not data else data.get("type")}, img={bool(data and (data.get("originalimage") or data.get("thumbnail")))}')
        if not data or data.get('type') == 'disambiguation':
            continue
        img = (data.get('thumbnail') or data.get('originalimage') or {}).get('source')
        if not img:
            continue
        img = re.sub(r'/(\d+)px-', '/800px-', img)
        r = get(img) or get((data.get('originalimage') or {}).get('source', ''))
        if r and len(r[0]) > 3000:
            return r[0], ('png' if img.lower().endswith('.png') else 'jpg'), data.get('content_urls', {}).get('desktop', {}).get('page', img)
    return None


def try_wikidata(name, league):
    q = urllib.parse.quote(name)
    data = get(f'https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en&type=item&limit=7&search={q}', as_json=True)
    hint = WIKI_HINT.get(league, '').split()[-1] if league in WIKI_HINT else ''
    ents = (data or {}).get('search', [])
    ents.sort(key=lambda e: -(hint.lower() in (e.get('description') or '').lower()))
    DEBUG.append(f'{name}: wikidata {len(ents)} hits, top desc={ents[0].get("description") if ents else None}')
    for e in ents[:3]:
        if hint and hint.lower() not in (e.get('description') or '').lower():
            continue
        ent = get(f'https://www.wikidata.org/wiki/Special:EntityData/{e["id"]}.json', as_json=True)
        try:
            fname = ent['entities'][e['id']]['claims']['P18'][0]['mainsnak']['datavalue']['value']
        except Exception:
            continue
        base = 'https://commons.wikimedia.org/wiki/Special:FilePath/' + urllib.parse.quote(fname.replace(' ', '_'))
        r = None
        for suffix in ('?width=2400', '?width=1600', '?width=900', ''):
            r = get(base + suffix)
            if r and len(r[0]) > 3000: break
        if r and len(r[0]) > 3000:
            return r[0], ('png' if fname.lower().endswith('.png') else 'jpg'), 'https://commons.wikimedia.org/wiki/File:' + urllib.parse.quote(fname.replace(' ', '_'))
    return None


def try_commons(name, query):
    """Specific Wikimedia Commons photo: 'File:Exact name.jpg' or a search query (first photo hit wins; top hits logged)."""
    if query.startswith('File:'):
        files = [query]
    else:
        data = get('https://commons.wikimedia.org/w/api.php?action=query&format=json&list=search&srnamespace=6&srlimit=12&srsearch='
                   + urllib.parse.quote(query), as_json=True)
        files = [h['title'] for h in (data or {}).get('query', {}).get('search', [])
                 if re.search(r'\.(jpe?g|png)$', h['title'], re.I)]
        DEBUG.append(f'{name}: commons search [{query}] -> ' + ' | '.join(files[:6]))
    for f in files[:3]:
        fn = f.split(':', 1)[1]
        base = 'https://commons.wikimedia.org/wiki/Special:FilePath/' + urllib.parse.quote(fn.replace(' ', '_'))
        r = None
        for suffix in ('?width=2400', '?width=1600', '?width=1000', ''):  # big thumb first; fall back when the original is smaller
            r = get(base + suffix)
            if r and len(r[0]) > 3000: break
        if r and len(r[0]) > 3000:
            return r[0], ('png' if fn.lower().endswith('.png') else 'jpg'), 'https://commons.wikimedia.org/wiki/' + urllib.parse.quote(f.replace(' ', '_'))
    return None


BAD_TITLE = re.compile(r'logo|signature|autograph|card|statue|wax|poster|bobblehead|\.svg|signing|portrait|headshot|illustration|\bart\b| and | & | with |\bwife\b|\bson\b|\bfamily\b|congress|white house|interview|press conference', re.I)


def try_action(name, spec):
    """In-game / action photo from Wikimedia Commons for a player. spec = 'Full Name' or 'Full Name#2' (pick the 3rd best).
    Looks in the player's Commons category first, then a plain search; keeps single-player JPEGs whose title has the last name,
    newest year in the title first. Never Getty (Commons is free-licence only)."""
    idx = 0
    if '#' in spec:
        spec, i = spec.rsplit('#', 1); idx = int(i)
    last = norm(spec.split()[-1] if spec.split()[-1].lower() not in ('jr.', 'jr', 'ii', 'iii', 'iv') else spec.split()[-2])
    titles = []
    cat = get('https://commons.wikimedia.org/w/api.php?action=query&format=json&list=categorymembers&cmtype=file&cmlimit=120&cmtitle='
              + urllib.parse.quote('Category:' + spec), as_json=True)
    titles += [m['title'] for m in (cat or {}).get('query', {}).get('categorymembers', [])]
    if len(titles) < 6:
        sr = get('https://commons.wikimedia.org/w/api.php?action=query&format=json&list=search&srnamespace=6&srlimit=40&srsearch='
                 + urllib.parse.quote(spec), as_json=True)
        titles += [h['title'] for h in (sr or {}).get('query', {}).get('search', [])]
    seen, keep = set(), []
    for t in titles:
        if t in seen or not re.search(r'\.jpe?g$', t, re.I) or BAD_TITLE.search(t) or last not in norm(t):
            continue
        seen.add(t); keep.append(t)
    keep.sort(key=lambda t: -int((re.findall(r'(20[12]\d)', t) or ['0'])[-1]))
    DEBUG.append(f'{name}: action candidates [{spec}] -> ' + ' | '.join(keep[:5]))
    if idx >= len(keep):
        return None
    f = keep[idx]; fn = f.split(':', 1)[1]
    base = 'https://commons.wikimedia.org/wiki/Special:FilePath/' + urllib.parse.quote(fn.replace(' ', '_'))
    r = None
    for suffix in ('?width=2000', '?width=1400', '?width=1000', ''):
        r = get(base + suffix)
        if r and len(r[0]) > 3000: break
    if r and len(r[0]) > 3000:
        return r[0], 'jpg', 'https://commons.wikimedia.org/wiki/' + urllib.parse.quote(f.replace(' ', '_'))
    return None


def try_wiki(name, league, title_override=None):
    if title_override:
        return try_wiki_rest(name, league, title_override)
    res = try_wiki_rest(name, league) or try_wikidata(name, league)
    if res:
        return res
    hint = WIKI_HINT.get(league, '')
    titles = [f'{name} ({hint})', name] if hint else [name]
    for title in titles:
        api = ('https://en.wikipedia.org/w/api.php?action=query&format=json&redirects=1&prop=pageimages|categories'
               '&piprop=thumbnail&pithumbsize=800&cllimit=50&titles=' + urllib.parse.quote(title))
        data = get(api, as_json=True)
        if not data:
            continue
        for page in data.get('query', {}).get('pages', {}).values():
            if 'missing' in page or 'thumbnail' not in page:
                continue
            cats = ' '.join(c.get('title', '') for c in page.get('categories', [])).lower()
            if 'disambiguation' in cats:
                continue
            src = page['thumbnail']['source']
            r = get(src)
            if r and len(r[0]) > 3000:
                ext = 'png' if src.lower().endswith('.png') else 'jpg'
                return r[0], ext, 'https://en.wikipedia.org/wiki/' + urllib.parse.quote(page['title'].replace(' ', '_'))
    return None


def main():
    src_path = os.path.join(ROOT, 'sources.json')
    sources = json.load(open(src_path)) if os.path.exists(src_path) else {}
    existing = {os.path.splitext(f)[0] for f in os.listdir(OUT)}
    lines = [l.strip() for l in open(os.path.join(ROOT, 'players.txt')) if l.strip() and not l.startswith('#')]
    found, missing, skipped = [], [], []
    os.makedirs(os.path.join(ROOT, 'logos'), exist_ok=True)
    for line in lines:
        if line.startswith('logo:'):   # "logo: nfl ne"  -> logos/nfl-ne.png (ESPN team logo, transparent PNG)
            lg, ab = line.split(':', 1)[1].split()
            dst = os.path.join(ROOT, 'logos', f'{lg}-{ab.lower()}.png')
            if os.path.exists(dst): skipped.append(line); continue
            r = get(f'https://a.espncdn.com/i/teamlogos/{lg}/500/{ab.lower()}.png')
            if r and len(r[0]) > 2000:
                open(dst, 'wb').write(r[0]); found.append(f'logo {lg} {ab}'); print('OK logo', ab)
            else:
                missing.append(f'logo {lg} {ab}')
            continue
        league, name = [x.strip() for x in line.split(':', 1)]
        override = None
        if '|' in name:  # optional exact Wikipedia title: "nfl: Larry Johnson | Larry Johnson (running back)"
            name, override = [x.strip() for x in name.split('|', 1)]
        s = slug(name)
        if s in existing:
            skipped.append(name); continue
        res = None
        if override and override.startswith('url:'):  # "nfl: Antonio Brown HQ | url:https://example.com/photo.jpg" (never Getty)
            u = override.split(':', 1)[1].strip()
            if 'getty' in u.lower():
                missing.append(f'{name} (Getty URL refused)'); print('REFUSED getty', name); continue
            r = get(u)
            if not r or len(r[0]) < 5000:
                missing.append(f'{name} ({league})'); print('MISSING', name); continue
            ext = 'png' if r[0][:4] == b'\x89PNG' else 'webp' if r[0][8:12] == b'WEBP' else 'jpg'
            open(os.path.join(OUT, f'{s}.{ext}'), 'wb').write(r[0])
            sources[s] = {'name': name, 'league': league, 'source': 'URL', 'url': u}
            found.append(f'{name} — URL'); print('OK', name, 'URL'); continue
        if override and override.startswith('action:'):  # "nba: Luka Doncic Action | action:Luka Doncic"  (or "...#1" for the next-best photo)
            res = try_action(name, override.split(':', 1)[1].strip()); origin = 'Commons'
            if not res:
                missing.append(f'{name} ({league})'); print('MISSING', name); continue
            data, ext, url = res
            open(os.path.join(OUT, f'{s}.{ext}'), 'wb').write(data)
            sources[s] = {'name': name, 'league': league, 'source': origin, 'url': url}
            found.append(f'{name} — {origin}'); print('OK', name, origin); continue
        if override and override.startswith('commons:'):  # "nba: LeBron James Rookie | commons:LeBron James Cavaliers 2004"
            res = try_commons(name, override.split(':', 1)[1].strip()); origin = 'Commons'
            if not res:
                missing.append(f'{name} ({league})'); print('MISSING', name); continue
            data, ext, url = res
            open(os.path.join(OUT, f'{s}.{ext}'), 'wb').write(data)
            sources[s] = {'name': name, 'league': league, 'source': origin, 'url': url}
            found.append(f'{name} — {origin}'); print('OK', name, origin); continue
        if override and override.startswith('espn:'):  # "nfl: Kyle Pitts | espn:4360248"
            aid = override.split(':', 1)[1]; override = None
            who = espn_name(aid, league)
            DEBUG.append(f'{name}: espn override id {aid} is {who}')
            if who and norm(who) != norm(name):
                aid = None
            url = f'https://a.espncdn.com/i/headshots/{league}/players/full/{aid}.png'
            r = get(url) if aid else None
            if r and len(r[0]) > 5000:
                res = (r[0], 'png', url)
        if not res and not override:
            res = try_espn(name, league)
        origin = 'ESPN'
        if not res:
            res = try_wiki(name, league, override); origin = 'Wikipedia'
        if not res:
            missing.append(f'{name} ({league})'); print('MISSING', name); continue
        data, ext, url = res
        open(os.path.join(OUT, f'{s}.{ext}'), 'wb').write(data)
        sources[s] = {'name': name, 'league': league, 'source': origin, 'url': url}
        found.append(f'{name} — {origin}'); print('OK', name, origin)
        time.sleep(0.3)
    json.dump(sources, open(src_path, 'w'), indent=1, sort_keys=True)
    with open(os.path.join(ROOT, 'report.md'), 'w') as f:
        f.write(f'# Last run\n\nFetched {len(found)} · already had {len(skipped)} · missing {len(missing)}\n\n')
        f.write('## Missing (add manually to headshots/<slug>.jpg)\n' + ''.join(f'- {m}\n' for m in missing) + '\n')
        f.write('## Fetched\n' + ''.join(f'- {x}\n' for x in found))
        miss_names = [m.rsplit(' (', 1)[0] for m in missing]
        dbg = [d for d in DEBUG if d.split(':', 1)[0] in miss_names or 'override' in d or 'commons search' in d]
        if dbg:
            f.write('\n## Debug (missing only)\n' + ''.join(f'- {d}\n' for d in dbg))
    print(f'fetched={len(found)} skipped={len(skipped)} missing={len(missing)}')


if __name__ == '__main__':
    main()
